"""Context management for the model.

The model is stateless between calls: each decision is made from a context rebuilt from the
persisted IncidentState. Recent tool results are included in full (bounded), older ones are
reduced to one-line summaries, so long investigations stay within a fixed budget.
"""

from __future__ import annotations

import json
from typing import Any

from app.agent.state import IncidentState

FULL_RESULTS = 4
MAX_RESULT_CHARS = 2_500
MAX_CONTEXT_CHARS = 16_000


def summarize(tool: str, r: dict[str, Any] | None) -> str:
    """One-line, human-readable summary of a tool result. Used as evidence and in older context."""
    if not r:
        return "no data"
    from app.targets.squadsync.playbook import summarize as squadsync_summary  # local: avoids an import cycle
    special = squadsync_summary(tool, r)
    if special:
        return special
    try:
        if tool == "get_service_health":
            bad = [f"{x['name']} {x['status']} ({x['detail']})" for x in r.get("replicas", []) if x["status"] != "healthy"]
            return (f"{r['service']} is {r['status']}: errors {r['error_rate_pct']}%, p95 {r['p95_latency_ms']}ms, "
                    f"version {r['version']}" + (f"; replicas: {', '.join(bad)}" if bad else ""))
        if tool == "get_error_logs":
            top = r.get("top_error_signatures") or []
            head = f"'{top[0]['signature'][:90]}' ({top[0]['share_pct']}%)" if top else "none"
            warn = r.get("top_warning_signatures") or []
            w = f"; top warning '{warn[0]['signature'][:70]}'" if warn else ""
            return f"{r['error_count']} errors, {r['warning_count']} warnings in {r['since_seconds']}s; top error {head}{w}"
        if tool == "get_application_logs":
            last = r.get("entries", [])[-1]["message"][:90] if r.get("entries") else "-"
            return f"{r['total_matched']} lines ({r.get('by_level')}); latest: {last}"
        if tool == "get_api_metrics":
            e, p = r["error_rate_pct"], r["p95_latency_ms"]
            return (f"error rate {e['start_of_window']}% -> {e['current']}%, p95 {p['start_of_window']}ms -> "
                    f"{p['current']}ms (baseline {p['baseline']}ms), {r['requests_per_second']} rps")
        if tool == "get_cpu_usage":
            return f"cpu {r['cpu_pct_current']}% now (5m avg {r['cpu_pct_avg_5m']}%, max {r['cpu_pct_max_5m']}%)"
        if tool == "get_memory_usage":
            return (f"memory {r['memory_pct_current']}% of {r['limit']}, trend {r['trend_pct_per_minute']}%/min, "
                    f"{r['oom_kills_10m']} OOM kills in 10m")
        if tool == "get_database_status":
            top = max(r["connections_by_service"].items(), key=lambda kv: kv[1])
            return (f"pool {r['connections_in_use']}/{r['max_connections']} in use, {r['clients_waiting']} waiting, "
                    f"{r['pool_timeouts_5m']} pool timeouts in 5m; top consumer {top[0]} ({top[1]})")
        if tool == "inspect_recent_deployments":
            ds = r.get("deployments", [])
            if not ds:
                return f"no deployments in last {r['hours']}h"
            d = ds[0]
            return (f"{r['count']} deployment(s) in {r['hours']}h; latest {d['service']} {d['version']} "
                    f"'{d['change']}' {d['minutes_ago']} min ago")
        if tool == "restart_service":
            return (f"rolling restart of {r['replicas_restarted']} replicas · "
                    f"{r['db_connections_released']} DB connections released")
        if tool == "rollback_deployment":
            return f"rolled back {r['service']} {r['from_version']} -> {r['to_version']}"
        if tool == "clear_application_cache":
            return f"flushed {r['keys_evicted']:,} keys in {r['namespace']}"
        if tool == "generate_incident_report":
            return f"report generated ({r.get('status')})"
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    text = json.dumps(r, default=str)
    return text[:200]


def build_context(state: IncidentState, max_iterations: int, round_iteration: int) -> str:
    lines = [
        f"INCIDENT {state.incident_id}: {state.title}",
        f"Affected service: {state.service}",
        f"Description: {state.description or '-'}",
        f"Iteration budget: {round_iteration}/{max_iterations} used in this investigation round.",
    ]
    if state.plan:
        lines.append("Plan: " + " | ".join(f"{i + 1}. {p}" for i, p in enumerate(state.plan)))
    if state.attempted_remediations:
        lines.append("Previous remediation attempts (did NOT resolve the incident):")
        for a in state.attempted_remediations:
            lines.append(f"- {a['tool']}({json.dumps(a['args'])}) for suspected {a.get('cause')}: {a.get('outcome')}")
    if state.notes:
        lines.append("Notes: " + " ".join(state.notes[-5:]))
    calls = state.tool_history
    if calls:
        lines.append("Tool calls so far (oldest first):")
        for idx, c in enumerate(calls):
            full = idx >= len(calls) - FULL_RESULTS
            head = f"[{idx + 1}] {c.tool}({json.dumps(c.args, sort_keys=True)}) -> {c.status}"
            if c.status != "success":
                lines.append(f"{head}: {c.error}")
            elif full:
                body = json.dumps(c.result, default=str)
                lines.append(f"{head}: {body[:MAX_RESULT_CHARS]}")
            else:
                lines.append(f"{head}: {summarize(c.tool, c.result)}")
    text = "\n".join(lines)
    if len(text) > MAX_CONTEXT_CHARS:
        text = text[:2000] + "\n...[older context trimmed]...\n" + text[-(MAX_CONTEXT_CHARS - 2100):]
    return text
