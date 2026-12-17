"""Planners turn an incident into a plan and then decide the next action one step at a time.

* `LLMPlanner` asks a model (Gemini) through structured function calling.
* `RuleBasedPlanner` is a deterministic SRE playbook. It is the offline baseline used when no
  API key is configured, in tests, and as a fallback if the model call fails. It reasons only
  over the tool results it actually retrieved; nothing about the injected fault is visible to it.

Both only *propose*; the runtime and executor decide what actually runs.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from collections import defaultdict
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from app.agent.memory import build_context, summarize
from app.agent.state import Hypothesis, IncidentState, PlanStep
from app.llm.base import LLMError, LLMProvider
from app.simulator.faults import ROOT_CAUSES
from app.tools.registry import ToolCategory, ToolRegistry, ToolSpec

REMEDIATION_FOR_CAUSE: dict[str, str | None] = {
    "db_connection_exhaustion": "restart_service",
    "high_cpu": "restart_service",
    "memory_exhaustion": "restart_service",
    "unhealthy_replica": "restart_service",
    "bad_deployment": "rollback_deployment",
    "cache_inconsistency": "clear_application_cache",
    "downstream_latency": None,
    "unknown": None,
}


class Decision(BaseModel):
    kind: Literal["tool_call", "conclude", "invalid"]
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    reasoning: str = ""
    summary: str | None = None
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    remediation_plan: list[PlanStep] = Field(default_factory=list)
    escalate: bool = False


class Planner(ABC):
    name = "base"
    model: str | None = None

    @abstractmethod
    def create_plan(self, state: IncidentState) -> list[str]: ...

    @abstractmethod
    def next_action(self, state: IncidentState, tools: list[ToolSpec], round_calls: list,
                    round_iteration: int, max_iterations: int) -> Decision: ...

    @abstractmethod
    def conclude(self, state: IncidentState, round_calls: list) -> Decision:
        """Force a conclusion from the evidence gathered so far."""


# --------------------------------------------------------------------------- rule based
class RuleBasedPlanner(Planner):
    name = "rule_based"
    is_playbook = True

    def _checklist(self, state: IncidentState) -> list[tuple[str, str, dict[str, Any]]]:
        s = state.service
        full = [
            ("Inspect API health", "get_service_health", {"service": s}),
            ("Retrieve recent error logs", "get_error_logs", {"service": s}),
            ("Review API metrics", "get_api_metrics", {"service": s, "window_seconds": 300}),
            ("Check database connectivity", "get_database_status", {"database": "orders-db"}),
            ("Analyze CPU usage", "get_cpu_usage", {"service": s}),
            ("Analyze memory usage", "get_memory_usage", {"service": s}),
            ("Inspect recent deployments", "inspect_recent_deployments", {"service": s, "hours": 2}),
            ("Scan application warnings", "get_application_logs",
             {"service": s, "level": "WARN", "since_seconds": 300, "limit": 40}),
        ]
        if state.attempted_remediations:  # re-investigation after a failed fix: short loop
            keep = {"get_service_health", "get_error_logs", "inspect_recent_deployments", "get_application_logs"}
            return [c for c in full if c[1] in keep]
        return full

    def create_plan(self, state: IncidentState) -> list[str]:
        return [c[0] for c in self._checklist(state)] + ["Identify root cause", "Recommend remediation"]

    def next_action(self, state, tools, round_calls, round_iteration, max_iterations) -> Decision:
        available = {t.name for t in tools}
        tried = {(c.tool, json.dumps(c.args, sort_keys=True)) for c in round_calls
                 if c.status not in ("blocked",)}
        for label, tool, args in self._checklist(state):
            if tool not in available:
                continue
            if any(t == tool for t, _ in tried):
                continue
            return Decision(kind="tool_call", tool=tool, args=args, reasoning=f"Playbook step: {label.lower()}.")
        return self.conclude(state, round_calls)

    def conclude(self, state: IncidentState, round_calls: list) -> Decision:
        hyps = diagnose(state, round_calls)
        return _decision_from_hypotheses(state, hyps)


def _latest(calls: list, tool: str) -> dict[str, Any] | None:
    for c in reversed(calls):
        if c.tool == tool and c.status == "success":
            return c.result
    return None


def diagnose(state: IncidentState, round_calls: list) -> list[Hypothesis]:
    """Score candidate root causes from the evidence retrieved in this round (falls back to all calls)."""
    calls = round_calls or state.tool_history
    score: dict[str, float] = defaultdict(float)
    ev: dict[str, list[str]] = defaultdict(list)

    health = _latest(calls, "get_service_health")
    errors = _latest(calls, "get_error_logs")
    metrics = _latest(calls, "get_api_metrics")
    db = _latest(calls, "get_database_status")
    cpu = _latest(calls, "get_cpu_usage")
    mem = _latest(calls, "get_memory_usage")
    deploys = _latest(calls, "inspect_recent_deployments")
    warns = _latest(calls, "get_application_logs")

    text_parts: list[str] = []
    if errors:
        text_parts += [s["signature"] for s in errors.get("top_error_signatures", [])]
        text_parts += [s["signature"] for s in errors.get("top_warning_signatures", [])]
    if warns:
        text_parts += [e["message"] for e in warns.get("entries", [])]
    corpus = "\n".join(text_parts)

    def share(pattern: str) -> float:
        if not errors:
            return 0.0
        return sum(s["share_pct"] for s in errors.get("top_error_signatures", []) if re.search(pattern, s["signature"]))

    if db:
        util = db["connections_in_use"] / max(1, db["max_connections"])
        if util >= 0.95 and db["clients_waiting"] > 0:
            score["db_connection_exhaustion"] += 0.5
            ev["db_connection_exhaustion"].append(summarize("get_database_status", db))
            top = max(db["connections_by_service"].items(), key=lambda kv: kv[1])
            if top[0] == state.service:
                score["db_connection_exhaustion"] += 0.15
                ev["db_connection_exhaustion"].append(f"{state.service} holds {top[1]} connections")
    if "PoolTimeout" in corpus:
        score["db_connection_exhaustion"] += 0.35
        ev["db_connection_exhaustion"].append(f"PoolTimeout errors are {share('PoolTimeout'):.0f}% of errors")

    if cpu and cpu["cpu_pct_current"] >= 85:
        score["high_cpu"] += 0.55
        ev["high_cpu"].append(summarize("get_cpu_usage", cpu))
    if "event loop blocked" in corpus:
        score["high_cpu"] += 0.25
        ev["high_cpu"].append("logs show the event loop blocked (worker saturation)")
    if "report-export" in corpus:
        score["high_cpu"] += 0.1
        ev["high_cpu"].append("CPU-bound job report-export running")

    if mem and (mem["memory_pct_current"] >= 85 or mem["trend_pct_per_minute"] >= 3):
        score["memory_exhaustion"] += 0.4
        ev["memory_exhaustion"].append(summarize("get_memory_usage", mem))
    if (mem and mem["oom_kills_10m"] > 0) or "OOMKilled" in corpus:
        score["memory_exhaustion"] += 0.45
        ev["memory_exhaustion"].append("containers OOM-killed in the last 10 minutes")

    if deploys:
        recent = [d for d in deploys.get("deployments", []) if d["kind"] == "deploy" and d["minutes_ago"] <= 60
                  and d["service"] == state.service]
        if recent:
            d = recent[0]
            score["bad_deployment"] += 0.25
            ev["bad_deployment"].append(f"{d['service']} {d['version']} deployed {d['minutes_ago']} min ago ('{d['change']}')")
            if re.search(rf"release {re.escape(d['version'])}", corpus) or (
                    errors and any(re.search(r"(TypeError|KeyError|AttributeError|ValueError)", s["signature"])
                                   for s in errors.get("top_error_signatures", []))):
                score["bad_deployment"] += 0.6
                ev["bad_deployment"].append(
                    f"new exception after the release: {share('(TypeError|KeyError|AttributeError|ValueError)'):.0f}% of errors")

        if recent and state.attempted_remediations and score["bad_deployment"] < 0.6:
            # A fix that did not hold, plus a release shortly before the incident: suspect the release.
            score["bad_deployment"] += 0.4
            ev["bad_deployment"].append("previous remediation did not hold; the recent release is the remaining change")

    if "cache version mismatch" in corpus or "checksum mismatch" in corpus:
        score["cache_inconsistency"] += 0.7
        ev["cache_inconsistency"].append("cache entries disagree with the database (version/checksum mismatch)")

    if health:
        bad = [r for r in health.get("replicas", []) if r["status"] == "unhealthy"]
        if bad:
            score["unhealthy_replica"] += 0.45
            ev["unhealthy_replica"].append(f"replica {bad[0]['name']} {bad[0]['detail']}")
    if "connection reset by peer" in corpus:
        score["unhealthy_replica"] += 0.45
        ev["unhealthy_replica"].append(f"connection resets are {share('reset by peer'):.0f}% of errors")

    if "payments-gateway" in corpus:
        score["downstream_latency"] += 0.6
        ev["downstream_latency"].append("logs show slow calls and timeouts to payments-gateway")
    if metrics and cpu and metrics["p95_latency_ms"]["current"] > 4 * metrics["p95_latency_ms"]["baseline"] \
            and cpu["cpu_pct_current"] < 70 and not (db and db["clients_waiting"] > 0):
        score["downstream_latency"] += 0.2
        ev["downstream_latency"].append(f"p95 {metrics['p95_latency_ms']['current']}ms with normal CPU and database")

    candidates = {k: v for k, v in score.items() if v >= 0.3}
    if not candidates:
        return [Hypothesis(cause="unknown", description=ROOT_CAUSES["unknown"], confidence=0.2,
                           evidence=["no tool result crossed a diagnostic threshold"])]
    total = sum(candidates.values()) + 0.3
    hyps = [Hypothesis(cause=k, description=ROOT_CAUSES[k], confidence=round(min(0.97, v / total), 2),
                       evidence=ev[k][:4]) for k, v in candidates.items()]
    hyps.sort(key=lambda h: h.confidence, reverse=True)
    return hyps[:3]


def _decision_from_hypotheses(state: IncidentState, hyps: list[Hypothesis]) -> Decision:
    failed = {(a["tool"], a.get("cause")) for a in state.attempted_remediations}
    failed_tools = {a["tool"] for a in state.attempted_remediations}
    plan: list[PlanStep] = []
    for h in hyps:
        tool = REMEDIATION_FOR_CAUSE.get(h.cause)
        if tool is None:
            break  # top remaining cause has no safe automatic fix: escalate rather than guess
        if (tool, h.cause) in failed or tool in failed_tools:
            continue
        plan = [PlanStep(tool=tool, args={"service": state.service},
                         reason=f"Most likely cause: {h.description.lower()} ({h.confidence:.0%}).")]
        break
    top = hyps[0]
    summary = (f"Most likely root cause: {top.description} (confidence {top.confidence:.0%}). "
               + (f"Proposed fix: {plan[0].tool}." if plan else "No safe automatic remediation; escalating to on-call."))
    return Decision(kind="conclude", summary=summary, hypotheses=hyps, remediation_plan=plan,
                    escalate=not plan, reasoning="Evidence scored against the SRE playbook.")


# --------------------------------------------------------------------------- LLM based
SYSTEM_PROMPT = """You are Sentinel, an autonomous Site Reliability Engineering agent investigating a production incident.

Rules:
- You can only act by calling one of the provided functions. You cannot run shell commands.
- Investigate with the read-only tools, one call at a time. Never repeat an identical call.
- Base every conclusion on tool results. Cite concrete numbers or log signatures as evidence.
- You cannot run remediation yourself. When you have enough evidence (or the budget is nearly used),
  call `conclude_investigation` with ranked hypotheses and a remediation plan using only the remediation
  tools listed in that function's schema. A human will approve any remediation.
- If no listed remediation tool can safely fix the most likely cause (for example an external dependency
  is slow), return an empty remediation_plan and set escalate=true.
- If a previous remediation did not resolve the incident, do not propose the same one again.
- Every function call must include a one-sentence `reason`."""

PLAN_SCHEMA = {"type": "object", "properties": {"steps": {"type": "array", "items": {"type": "string"},
                                                          "minItems": 3, "maxItems": 8}}, "required": ["steps"]}


class _ConcludeArgs(BaseModel):
    summary: str
    hypotheses: list[Hypothesis]
    remediation_plan: list[dict[str, Any]] = Field(default_factory=list)
    escalate: bool = False
    reason: str = ""


class LLMPlanner(Planner):
    name = "llm"

    def __init__(self, provider: LLMProvider, registry: ToolRegistry, root_causes: dict[str, str] | None = None,
                 services: list[str] | None = None, system_context: str = "") -> None:
        self.provider = provider
        self.registry = registry
        self.name = provider.name
        self.model = provider.model
        self.root_causes = root_causes or ROOT_CAUSES
        self.services = services or ["orders-api", "payments-api", "checkout-api"]
        self.system = SYSTEM_PROMPT + ("\n\n" + system_context if system_context else "")

    def _record(self, state: IncidentState, resp) -> None:
        state.llm.add(resp.prompt_tokens, resp.completion_tokens, resp.latency_ms)

    def create_plan(self, state: IncidentState) -> list[str]:
        tools = ", ".join(t.name for t in self.registry.by_category(ToolCategory.INVESTIGATION))
        prompt = (f"{build_context(state, 0, 0)}\n\nAvailable investigation tools: {tools}.\n"
                  "Write a short investigation plan (3-8 imperative steps) for this incident.")
        resp = self.provider.generate(system=self.system, prompt=prompt, response_schema=PLAN_SCHEMA)
        self._record(state, resp)
        try:
            steps = json.loads(resp.text or "{}").get("steps", [])
        except json.JSONDecodeError as exc:
            raise LLMError(f"plan was not valid JSON: {exc}") from exc
        steps = [str(s)[:120] for s in steps if str(s).strip()][:8]
        if not steps:
            raise LLMError("model returned an empty plan")
        return steps

    def _conclude_declaration(self) -> dict[str, Any]:
        remediation = [t.name for t in self.registry.by_category(ToolCategory.REMEDIATION)]
        return {
            "name": "conclude_investigation",
            "description": "Finish the investigation with ranked root-cause hypotheses and a remediation plan.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "One sentence: why you are concluding now."},
                    "summary": {"type": "string", "description": "2-3 sentence incident summary."},
                    "hypotheses": {"type": "array", "items": {"type": "object", "properties": {
                        "cause": {"type": "string", "enum": list(self.root_causes)},
                        "description": {"type": "string"},
                        "confidence": {"type": "number", "description": "0..1"},
                        "evidence": {"type": "array", "items": {"type": "string"},
                                     "description": "Concrete facts from tool results"}},
                        "required": ["cause", "description", "confidence", "evidence"]}},
                    "remediation_plan": {"type": "array", "items": {"type": "object", "properties": {
                        "tool": {"type": "string", "enum": remediation or ["none"]},
                        "service": {"type": "string", "enum": list(self.services)},
                        "reason": {"type": "string"}}, "required": ["tool", "service", "reason"]}},
                    "escalate": {"type": "boolean"},
                },
                "required": ["reason", "summary", "hypotheses", "remediation_plan", "escalate"],
            },
        }

    def _declarations(self, tools: list[ToolSpec]) -> list[dict[str, Any]]:
        decls = self.registry.function_declarations(tools)
        for d in decls:
            params = d["parameters"]
            params.setdefault("properties", {})["reason"] = {
                "type": "string", "description": "One sentence: why you are making this call."}
            params["required"] = sorted(set(params.get("required", [])) | {"reason"})
        return decls + [self._conclude_declaration()]

    def next_action(self, state, tools, round_calls, round_iteration, max_iterations) -> Decision:
        prompt = (build_context(state, max_iterations, round_iteration)
                  + "\n\nDecide the next step: call one investigation tool, or conclude_investigation.")
        resp = self.provider.generate(system=self.system, prompt=prompt, functions=self._declarations(tools))
        self._record(state, resp)
        return self._to_decision(state, resp)

    def conclude(self, state: IncidentState, round_calls: list) -> Decision:
        prompt = (build_context(state, 0, 0) + "\n\nThe investigation budget is exhausted. "
                  "Call conclude_investigation now using the evidence above.")
        resp = self.provider.generate(system=self.system, prompt=prompt,
                                      functions=[self._conclude_declaration()],
                                      allowed_functions=["conclude_investigation"])
        self._record(state, resp)
        return self._to_decision(state, resp)

    def _to_decision(self, state: IncidentState, resp) -> Decision:
        if not resp.function_calls:
            return Decision(kind="invalid", reasoning=(resp.text or "model returned no function call")[:300])
        call = resp.function_calls[0]
        args = dict(call.args)
        reason = str(args.pop("reason", "") or resp.text or "")[:300]
        if call.name != "conclude_investigation":
            return Decision(kind="tool_call", tool=call.name, args=args, reasoning=reason)
        try:
            parsed = _ConcludeArgs.model_validate({**args, "reason": reason})
        except ValidationError as exc:
            return Decision(kind="invalid", reasoning=f"conclude_investigation had invalid arguments: {exc.errors()[0]['msg']}")
        hyps = sorted(parsed.hypotheses, key=lambda h: h.confidence, reverse=True)[:3]
        for h in hyps:
            if h.cause not in self.root_causes:
                h.cause = "unknown"
        plan = [PlanStep(tool=str(s.get("tool")), args={"service": s.get("service", state.service)},
                         reason=str(s.get("reason", ""))) for s in parsed.remediation_plan if s.get("tool") != "none"]
        return Decision(kind="conclude", summary=parsed.summary, hypotheses=hyps, remediation_plan=plan,
                        escalate=parsed.escalate or not plan, reasoning=reason)
