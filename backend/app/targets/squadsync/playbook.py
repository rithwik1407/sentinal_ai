"""The SquadSync playbook: a deterministic SRE runbook for SquadSync. It runs when no AI model is set,
when the model is slow or failing, and as the baseline the model is compared with. It reasons only
over tool results it actually retrieved."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

from app.agent.planner import Decision, Planner
from app.agent.state import Hypothesis, IncidentState, PlanStep
from app.targets.squadsync.causes import API, CAUSES, HUMAN_ACTION, REMEDIATION, WEB, WEB_CAUSES

DB_CONFIG = re.compile(r"bad auth|authentication failed|querySrv|ENOTFOUND|whitelist|not authorized|"
                       r"MongoParseError|Invalid scheme|Missing required env var MONGODB_URI", re.IGNORECASE)
REDIS_QUOTA = re.compile(r"max (daily )?requests? limit|max requests limit exceeded|ERR max|limit exceeded", re.IGNORECASE)
CREDENTIALS = re.compile(r"\b401\b|\b403\b|unauthori[sz]ed|forbidden|invalid token|token (has )?expired|"
                         r"Error validating access token|OAuthException|invalid[_ -]grant|credential|"
                         r"Requested entity was not found|registration-token", re.IGNORECASE)
CRASH = re.compile(r"Unhandled|uncaught|FATAL|out of memory|heap|SIGKILL|exited with|Cannot find module|"
                   r"Missing required env var|SyntaxError|TypeError|ReferenceError", re.IGNORECASE)
TRANSIENT_BUILD = re.compile(r"ETIMEDOUT|ECONNRESET|EAI_AGAIN|network|socket hang up|npm ERR! code E5\d\d", re.IGNORECASE)
FAILED_DEPLOY = {"build_failed", "update_failed", "pre_deploy_failed"}


def _latest(calls: list, tool: str) -> dict[str, Any] | None:
    for c in reversed(calls):
        if c.tool == tool and c.status == "success":
            return c.result
    return None


def _log_text(logs: dict[str, Any] | None, ops: dict[str, Any] | None) -> str:
    parts: list[str] = []
    if logs:
        parts += [s["signature"] for s in logs.get("top_signatures", [])]
        parts += [x["message"] for x in logs.get("lines", [])]
    if ops:
        parts += [e.get("message", "") for e in (ops.get("errors") or {}).get("recent", [])]
        for p in ops.get("problems", []):
            parts.append(p.get("message", ""))
            if isinstance(p.get("detail"), list):
                parts += [json.dumps(d) for d in p["detail"]]
    return "\n".join(parts)


class SquadSyncPlaybook(Planner):
    name = "squadsync_playbook"
    is_playbook = True

    def __init__(self, enabled_tools: set[str] | None = None) -> None:
        self.enabled_tools = enabled_tools

    def _checklist(self, state: IncidentState) -> list[tuple[str, str, dict[str, Any]]]:
        steps = [
            ("Check the live API and database", "check_squadsync_api", {}),
            ("Check Redis, the alert queue, worker and Telegram", "check_squadsync_ops", {}),
            ("Check the web app and its /api proxy", "check_squadsync_web", {}),
            ("Check the Render service and recent deploys", "get_render_service", {}),
            ("Read recent error logs on Render", "get_render_logs", {"minutes": 30, "errors_only": True}),
            ("Check recent Vercel deployments", "get_vercel_deployments", {}),
        ]
        if state.service != WEB:
            steps = [s for s in steps if s[1] != "get_vercel_deployments"] + [
                ("Check CPU and memory on Render", "get_render_metrics", {"minutes": 30})]
        if state.attempted_remediations:
            keep = {"check_squadsync_api", "check_squadsync_ops", "check_squadsync_web", "get_render_service", "get_render_logs"}
            steps = [s for s in steps if s[1] in keep]
        return steps

    def create_plan(self, state: IncidentState) -> list[str]:
        return [s[0] for s in self._checklist(state)] + ["Identify root cause", "Recommend a safe fix"]

    def next_action(self, state, tools, round_calls, round_iteration, max_iterations) -> Decision:
        available = {t.name for t in tools}
        done = {c.tool for c in round_calls if c.status != "blocked"}
        for label, tool, args in self._checklist(state):
            if tool in available and tool not in done:
                return Decision(kind="tool_call", tool=tool, args=args, reasoning=f"Playbook step: {label[0].lower() + label[1:]}.")
        return self.conclude(state, round_calls)

    def conclude(self, state: IncidentState, round_calls: list) -> Decision:
        return decide(state, diagnose(state, round_calls), self.enabled_tools)


def diagnose(state: IncidentState, round_calls: list) -> list[Hypothesis]:
    calls = round_calls or state.tool_history
    score: dict[str, float] = defaultdict(float)
    ev: dict[str, list[str]] = defaultdict(list)

    def add(cause: str, points: float, evidence: str) -> None:
        score[cause] += points
        if evidence not in ev[cause]:
            ev[cause].append(evidence)

    api = _latest(calls, "check_squadsync_api")
    ops = _latest(calls, "check_squadsync_ops")
    web = _latest(calls, "check_squadsync_web")
    render = _latest(calls, "get_render_service")
    logs = _latest(calls, "get_render_logs")
    metrics = _latest(calls, "get_render_metrics")
    vercel = _latest(calls, "get_vercel_deployments")
    text = _log_text(logs, ops)

    deploys = (render or {}).get("deploys") or []
    live = next((d for d in deploys if d.get("status") == "live"), None)
    latest = deploys[0] if deploys else None
    recent_live = bool(live and _age(live.get("finished_minutes_ago")) <= 90)

    if render and render.get("suspended"):
        add("render_suspended", 0.95, "Render reports the service as suspended")

    if api:
        if not api.get("reachable") or (api.get("status_code") or 0) >= 500:
            why = api.get("error") or f"HTTP {api.get('status_code')}"
            add("api_down", 0.55, f"/api/health failed: {why}")
            if recent_live:
                add("bad_deploy", 0.5, f"deploy {live['commit']} '{live['message']}' went live {live['finished_minutes_ago']} min ago")
                if CRASH.search(text):
                    add("bad_deploy", 0.35, "crash errors in the logs since that deploy")
            elif CRASH.search(text):
                add("api_down", 0.2, "logs show the process crashing")
            if latest and latest.get("status") == "update_failed":
                add("bad_deploy", 0.35, f"latest deploy {latest['commit']} failed to start (update_failed)")
        elif api.get("cold_start"):
            add("api_asleep", 0.5, f"/api/health answered after {api['latency_ms'] / 1000:.0f}s: the free instance was asleep")
        elif api.get("slow"):
            add("slow_api", 0.4, f"/api/health took {api['latency_ms']}ms while awake")
        if api.get("reachable") and api.get("db") == "down":
            add("database_down", 0.6, "/api/health reports db: down")

    if ops:
        codes = {p.get("code"): p for p in ops.get("problems", [])}
        if "db_down" in codes:
            add("database_down", 0.5, codes["db_down"].get("message", "MongoDB is not connected"))
        if "redis_down" in codes:
            add("redis_down", 0.6, codes["redis_down"].get("message", "Redis is not answering"))
        if "worker_stopped" in codes:
            add("worker_stopped", 0.75, "the alert worker inside the API is not running")
        if "queue_backlog" in codes:
            add("worker_stopped", 0.4, codes["queue_backlog"].get("message", "alert jobs waiting, none running"))
        if "alerts_failing" in codes:
            reasons = " ".join(json.dumps(d) for d in codes["alerts_failing"].get("detail") or [])
            msg = codes["alerts_failing"].get("message", "alert jobs failing")
            if CREDENTIALS.search(reasons):
                add("alerts_failing_credentials", 0.75, f"{msg}; errors point to a rejected credential")
            else:
                add("alerts_failing_transient", 0.6, f"{msg}; errors look temporary")
        for code in ("telegram_webhook_missing", "telegram_webhook_error"):
            if code in codes:
                add("telegram_webhook", 0.7, codes[code].get("message", code))
        if "error_burst" in codes and recent_live:
            add("bad_deploy", 0.25, f"{codes['error_burst'].get('message')} since a deploy {live['finished_minutes_ago']} min ago")

    if score.get("database_down") and DB_CONFIG.search(text):
        add("database_config", score["database_down"] + 0.2, "MongoDB errors point to the connection string, password or Atlas network access")
    if score.get("redis_down") and REDIS_QUOTA.search(text):
        add("redis_quota", score["redis_down"] + 0.2, "Upstash says the request limit is exceeded")

    if latest and latest.get("status") in FAILED_DEPLOY and latest is not live:
        if TRANSIENT_BUILD.search(text):
            add("deploy_failed_transient", 0.55, f"latest deploy {latest['commit']} {latest['status']} with a network error")
        else:
            add("deploy_failed", 0.5, f"latest deploy {latest['commit']} '{latest['message']}' is {latest['status']}")

    if metrics and score.get("slow_api"):
        mem = metrics.get("memory") or {}
        if mem.get("available") and mem.get("current", 0) >= 450:
            add("slow_api", 0.25, f"memory at {mem['current']} MB of the free plan's 512 MB")

    if web:
        site, proxy = web.get("site") or {}, web.get("api_proxy") or {}
        if not site.get("ok"):
            add("frontend_down", 0.6, f"web app failed to load: {site.get('error') or site.get('status_code')}")
        elif not proxy.get("ok") and api and api.get("healthy"):
            add("proxy_broken", 0.7, f"Vercel /api/ping failed ({proxy.get('error') or proxy.get('status_code')}) "
                                     "while the API answers directly")
    if vercel:
        ds = vercel.get("deployments") or []
        if ds and ds[0].get("state") == "ERROR":
            add("web_deploy_failed", 0.5, f"latest Vercel deployment {ds[0]['commit']} '{ds[0]['message']}' is ERROR")
        ready = [d for d in ds if d.get("state") == "READY"]
        if ready and score.get("frontend_down") and _age(ready[0].get("created_minutes_ago")) <= 120:
            add("frontend_down", 0.2, f"deployment {ready[0]['commit']} went live {ready[0]['created_minutes_ago']} min ago")

    candidates = {k: v for k, v in score.items() if v >= 0.3}
    if not candidates:
        healthy = [r for r in (api, ops, web) if r and r.get("healthy")]
        evidence = ["every check passed now; the problem may have cleared on its own"] if healthy else \
                   ["no check result matched a known SquadSync failure"]
        return [Hypothesis(cause="unknown", description=CAUSES["unknown"], confidence=0.2, evidence=evidence)]
    total = sum(candidates.values()) + 0.3
    hyps = [Hypothesis(cause=k, description=CAUSES[k], confidence=round(min(0.97, v / total), 2), evidence=ev[k][:4])
            for k, v in candidates.items()]
    hyps.sort(key=lambda h: h.confidence, reverse=True)
    return hyps[:3]


def decide(state: IncidentState, hyps: list[Hypothesis], enabled_tools: set[str] | None = None) -> Decision:
    tried = {a["tool"] for a in state.attempted_remediations}
    plan: list[PlanStep] = []
    blocked_note = ""
    for h in hyps:
        tool = REMEDIATION.get(h.cause)
        if tool is None:
            break  # the most likely remaining cause needs a person: escalate rather than guess
        if tool in tried:
            continue
        if enabled_tools is not None and tool not in enabled_tools:
            blocked_note = f" Sentinel would use {tool}, but it is not connected (see Settings)."
            break
        service = WEB if h.cause in WEB_CAUSES else API
        plan = [PlanStep(tool=tool, args={"service": service},
                         reason=f"Most likely cause: {h.description[0].lower() + h.description[1:]} ({h.confidence:.0%}).")]
        break
    top = hyps[0]
    if plan:
        summary = f"Most likely root cause: {top.description} (confidence {top.confidence:.0%}). Proposed fix: {plan[0].tool}."
    else:
        advice = HUMAN_ACTION.get(top.cause, "")
        summary = (f"Most likely root cause: {top.description} (confidence {top.confidence:.0%}). "
                   f"No safe automatic fix.{blocked_note} {advice}").strip()
    return Decision(kind="conclude", summary=summary, hypotheses=hyps, remediation_plan=plan, escalate=not plan,
                    reasoning="Evidence scored against the SquadSync playbook.")


def summarize(tool: str, r: dict[str, Any] | None) -> str | None:
    """One-line summaries of SquadSync tool results (used as evidence and in the model's context)."""
    if not r:
        return None
    try:
        if tool == "check_squadsync_api":
            if not r["reachable"]:
                return f"API not reachable: {r.get('error')}"
            state = "healthy" if r["healthy"] else "unhealthy"
            extra = " (was asleep: cold start)" if r.get("cold_start") else (" (slow)" if r.get("slow") else "")
            return f"API {state}: HTTP {r['status_code']} in {r['latency_ms']}ms, database {r.get('db')}{extra}"
        if tool == "check_squadsync_ops":
            probs = r.get("problems") or []
            if not probs:
                q = r.get("queue") or {}
                return f"all parts healthy (Redis {r.get('redis', {}).get('latencyMs')}ms, {q.get('delayed', 0)} alerts scheduled)"
            return "; ".join(p.get("message", p.get("code", "?")) for p in probs[:3])
        if tool == "check_squadsync_web":
            s, p = r["site"], r["api_proxy"]
            return (f"site {'ok' if s['ok'] else 'FAILED (' + str(s.get('error') or s.get('status_code')) + ')'}, "
                    f"/api proxy {'ok' if p['ok'] else 'FAILED (' + str(p.get('error') or p.get('status_code')) + ')'}")
        if tool == "get_render_service":
            ds = r.get("deploys") or []
            d = ds[0] if ds else None
            head = f"latest deploy {d['commit']} {d['status']} {d['created_minutes_ago']} min ago" if d else "no deploys"
            return f"Render {'SUSPENDED' if r.get('suspended') else 'running'} ({r.get('plan')}, {r.get('region')}); {head}"
        if tool == "get_render_logs":
            top = r.get("top_signatures") or []
            if not top:
                return f"no error lines in the last {r['minutes']} min"
            return f"{r['matched']} error lines in {r['minutes']} min; top: '{top[0]['signature'][:90]}' x{top[0]['count']}"
        if tool == "get_render_metrics":
            cpu, mem = r.get("cpu") or {}, r.get("memory") or {}
            parts = []
            if mem.get("available"):
                parts.append(f"memory {mem['current']} MB (max {mem['max']})")
            if cpu.get("available"):
                parts.append(f"cpu {cpu['current']} (max {cpu['max']})")
            return ", ".join(parts) or "metrics unavailable"
        if tool == "get_vercel_deployments":
            ds = r.get("deployments") or []
            if not ds:
                return "no production deployments"
            return f"latest Vercel deployment {ds[0]['commit']} {ds[0]['state']} {ds[0]['created_minutes_ago']} min ago"
        if tool == "wake_squadsync_api":
            return f"API answered after {r['latency_ms']}ms" if r.get("answered") else f"API still not answering: {r.get('error')}"
        if tool == "restart_render_service":
            return "restart requested on Render"
        if tool == "rollback_render_deploy":
            return f"rolled back to deploy {r.get('to_commit')} '{r.get('to_message')}'"
        if tool == "redeploy_render_service":
            return "new deploy started with a clean build cache"
        if tool == "rollback_vercel_deployment":
            return f"web app pointed back to {r.get('to_commit')} '{r.get('to_message')}'"
        if tool == "retry_failed_alerts":
            return f"{r.get('retried', 0)} failed alert job(s) retried"
        if tool == "reregister_telegram_webhook":
            return "Telegram webhook set" if r.get("webhookSet") else "Telegram webhook still missing"
    except (KeyError, TypeError, IndexError):
        return None
    return None


def _age(minutes: float | None) -> float:
    """Age in minutes; unknown counts as very old."""
    return 999.0 if minutes is None else minutes
