"""The agent runtime: a state machine that drives one incident from alert to verified outcome.

    QUEUED -> PLANNING -> INVESTIGATING <-> (tool calls) -> DIAGNOSING
           -> AWAITING_APPROVAL --(human)--> REMEDIATING -> VERIFYING -> RESOLVED
                                                                 \\-> INVESTIGATING (next round) / FAILED
           -> ESCALATED (no safe fix, rejected, or budget exhausted)

The planner proposes; the runtime decides what is allowed and the executor runs it. State is
persisted after every step, so the run can pause for approval and resume in another process.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from app.agent.config import RuntimeConfig
from app.agent.executor import ExecutionResult, ToolExecutor
from app.agent.memory import summarize
from app.agent.planner import Decision, Planner, RuleBasedPlanner
from app.agent.report import build_report
from app.agent.state import Finding, IncidentState, Phase, PlanStep, ToolCallRecord
from app.agent.verification import run_checks
from app.approvals.service import ApprovalService
from app.incidents.repository import IncidentRepository
from app.llm.base import LLMError
from app.observability.metrics import AgentMetrics
from app.observability.tracing import span
from app.simulator.clock import Clock
from app.tools.registry import ToolCategory, ToolContext, ToolRegistry

log = logging.getLogger("sentinel.runtime")

INVESTIGATE = {ToolCategory.INVESTIGATION}
REMEDIATE = {ToolCategory.REMEDIATION}
REPORT = {ToolCategory.REPORTING}


class AgentRuntime:
    def __init__(self, *, registry: ToolRegistry, executor: ToolExecutor, repo: IncidentRepository,
                 approvals: ApprovalService, simulator: Any, clock: Clock,
                 config: Callable[[], RuntimeConfig], planner_factory: Callable[[RuntimeConfig], Planner],
                 metrics: AgentMetrics | None = None, auto_approve_actor: str | None = None,
                 seconds_per_tool_call: float = 0.0, target: Any = None) -> None:
        self.registry = registry
        self.executor = executor
        self.repo = repo
        self.approvals = approvals
        self.simulator = simulator
        self.clock = clock
        self.config = config
        self.planner_factory = planner_factory
        self.metrics = metrics or AgentMetrics.noop()
        self.auto_approve_actor = auto_approve_actor
        self.seconds_per_tool_call = seconds_per_tool_call
        self.target = target
        self._sim_fallback = RuleBasedPlanner()

    @property
    def fallback(self) -> Planner:
        """The offline playbook for the current target (used without a model and when the model fails)."""
        return self.target.playbook() if self.target is not None else self._sim_fallback

    # ================================================================ entry points
    def start(self, incident_id: str) -> IncidentState:
        state = self.repo.load_state(incident_id)
        if state.phase != Phase.QUEUED:
            log.info("incident %s already started (%s)", incident_id, state.phase.value)
            return state
        cfg = self.config()
        planner = self.planner_factory(cfg)
        state.provider = planner.name if not planner.model else f"{planner.name}:{planner.model}"
        state.started_at = self.clock.now()
        with span("agent.start", incident_id=incident_id):
            self._phase(state, Phase.PLANNING, "Building investigation plan")
            state.plan = self._plan(state, planner, cfg)
            self._event(state, "plan_created", f"Plan with {len(state.plan)} steps", {"plan": state.plan})
            decision = self._investigate(state, planner, cfg)
            self._diagnose(state, decision, cfg)
        return state

    def resume(self, incident_id: str) -> IncidentState:
        """Continue after an approval decision. Safe to call more than once."""
        state = self.repo.load_state(incident_id)
        if state.phase != Phase.AWAITING_APPROVAL or not state.pending_approval_id:
            return state
        approval = self.repo.get_approval(state.pending_approval_id)
        if approval.status == "pending":
            return state
        cfg = self.config()
        state.approval_status = approval.status
        with span("agent.resume", incident_id=incident_id, decision=approval.status):
            if approval.status == "rejected":
                state.attempted_remediations.append({
                    "tool": approval.tool, "args": approval.args, "cause": state.root_cause,
                    "approval_id": approval.id, "outcome": f"rejected by {approval.decided_by}"})
                self._finish(state, Phase.ESCALATED,
                             f"Remediation {approval.tool} was rejected by {approval.decided_by}; escalated to on-call.")
                return state
            self._remediate(state, approval, cfg)
        return state

    # =================================================================== phases
    def _ask_model(self, state: IncidentState, planner: Planner, cfg: RuntimeConfig, what: str, model_fn, fallback_fn):
        """Call the model with fail-fast behaviour. Returns (result, used_model).

        If the call fails, the playbook answers this step. After `llm_max_consecutive_failures` failures the
        model is switched off for the rest of the incident, so a slow or broken API never stalls a run."""
        if getattr(planner, "is_playbook", False) or state.llm_disabled:
            return fallback_fn(), False
        self._event(state, "llm_request", f"Asking {planner.model or planner.name} to {what}",
                    {"model": planner.model, "what": what})
        try:
            result = model_fn()
        except LLMError as exc:
            self.metrics.llm_error()
            if not cfg.llm_fallback_to_rule_based:
                raise
            state.llm_failures += 1
            disable = state.llm_failures >= cfg.llm_max_consecutive_failures
            msg = (f"Model call failed ({what}): {exc}. "
                   + ("Switched this incident to the playbook so it keeps moving." if disable
                      else "The playbook decided this step."))
            self._event(state, "llm_error", msg, {"error": str(exc), "model_disabled": disable})
            if disable:
                state.llm_disabled = True
                state.notes.append(f"The model was unavailable ({exc}); the rule-based playbook finished this incident.")
            self._save(state)
            return fallback_fn(), False
        state.llm_failures = 0
        return result, True

    def _plan(self, state: IncidentState, planner: Planner, cfg: RuntimeConfig) -> list[str]:
        plan, _ = self._ask_model(state, planner, cfg, "write an investigation plan",
                                  lambda: planner.create_plan(state), lambda: self.fallback.create_plan(state))
        return plan

    def _decide(self, planner: Planner, state: IncidentState, tools, round_calls, round_iter, cfg) -> Decision:
        before = state.llm.model_copy()
        decision, used_model = self._ask_model(
            state, planner, cfg, "choose the next step",
            lambda: planner.next_action(state, tools, round_calls, round_iter, cfg.max_iterations),
            lambda: self.fallback.next_action(state, tools, round_calls, round_iter, cfg.max_iterations))
        if used_model and state.llm.calls > before.calls:
            p = state.llm.prompt_tokens - before.prompt_tokens
            c = state.llm.completion_tokens - before.completion_tokens
            self.metrics.llm_call(planner.name, state.llm.last_latency_ms / 1000, p, c)
            self._event(state, "llm_decision", decision.reasoning or decision.kind,
                        {"kind": decision.kind, "tool": decision.tool, "args": decision.args,
                         "prompt_tokens": p, "completion_tokens": c, "latency_ms": state.llm.last_latency_ms})
        return decision

    def _investigate(self, state: IncidentState, planner: Planner, cfg: RuntimeConfig) -> Decision:
        self._phase(state, Phase.INVESTIGATING, "Investigating")
        round_start = len(state.tool_history)
        tools = self.registry.by_category(ToolCategory.INVESTIGATION)
        round_iter = 0
        blocked_in_a_row = 0
        decision: Decision | None = None
        while round_iter < cfg.max_iterations:
            if state.started_at and self.clock.now() - state.started_at > cfg.incident_timeout_seconds:
                state.notes.append("Incident time budget exhausted during investigation.")
                self._event(state, "limit_reached", "Incident timeout reached", {})
                break
            round_iter += 1
            state.iteration += 1
            round_calls = state.tool_history[round_start:]
            decision = self._decide(planner, state, tools, round_calls, round_iter, cfg)
            if decision.kind == "conclude":
                break
            if decision.kind == "invalid":
                self._event(state, "invalid_decision", f"Model returned an unusable step: {decision.reasoning}", {})
                decision = None
                continue
            reason = self._block_reason(decision, round_calls)
            if reason:
                blocked_in_a_row += 1
                state.blocked_calls += 1
                rec = ToolCallRecord(iteration=state.iteration, tool=decision.tool or "?", args=decision.args,
                                     status="blocked", error=reason, reasoning=decision.reasoning)
                state.tool_history.append(rec)
                self.repo.add_tool_call(state.incident_id, rec)
                self.metrics.tool_blocked(decision.tool or "?")
                self._event(state, "tool_blocked", f"Blocked {decision.tool}: {reason}",
                            {"tool": decision.tool, "args": decision.args, "reason": reason})
                self._save(state)
                if blocked_in_a_row >= cfg.max_consecutive_blocked_calls:
                    state.notes.append("Too many blocked calls in a row; forcing a conclusion.")
                    break
                decision = None
                continue
            blocked_in_a_row = 0
            self._run_tool(state, decision.tool, decision.args, INVESTIGATE, reasoning=decision.reasoning)
            decision = None
        else:
            state.notes.append(f"Iteration limit ({cfg.max_iterations}) reached; concluding with current evidence.")
            self._event(state, "limit_reached", f"Max iterations ({cfg.max_iterations}) reached", {})

        if decision is None or decision.kind != "conclude":
            round_calls = state.tool_history[round_start:]
            decision, _ = self._ask_model(state, planner, cfg, "conclude the investigation",
                                          lambda: planner.conclude(state, round_calls),
                                          lambda: self.fallback.conclude(state, round_calls))
            if decision.kind != "conclude":
                decision = self.fallback.conclude(state, round_calls)
        return decision

    def _block_reason(self, d: Decision, round_calls: list[ToolCallRecord]) -> str | None:
        if not d.tool or not self.registry.has(d.tool):
            return f"'{d.tool}' is not a registered tool"
        spec = self.registry.get(d.tool)
        if spec.category != ToolCategory.INVESTIGATION:
            return "only investigation tools may run during investigation; propose remediation in the plan"
        try:
            normalized = spec.input_model.model_validate(d.args).model_dump(mode="json")
        except Exception:
            return None  # let the executor report the validation error
        for c in round_calls:
            if c.tool == d.tool and c.args == normalized and c.status == "success":
                return "repeated identical call (same tool and arguments already succeeded in this round)"
        return None

    def _diagnose(self, state: IncidentState, decision: Decision, cfg: RuntimeConfig) -> None:
        self._phase(state, Phase.DIAGNOSING, "Analyzing evidence")
        state.hypotheses = decision.hypotheses
        state.summary = decision.summary
        state.root_cause = decision.hypotheses[0].cause if decision.hypotheses else "unknown"
        if state.initial_root_cause is None:
            state.initial_root_cause = state.root_cause
        self._event(state, "hypotheses", decision.summary or "Hypotheses ranked",
                    {"hypotheses": [h.model_dump() for h in decision.hypotheses]})

        attempted = {(a["tool"], json.dumps(a["args"], sort_keys=True)) for a in state.attempted_remediations}
        plan: list[PlanStep] = []
        for step in decision.remediation_plan:
            if not self.registry.has(step.tool):
                state.notes.append(f"Ignored unknown remediation tool '{step.tool}'.")
                continue
            spec = self.registry.get(step.tool)
            if spec.category != ToolCategory.REMEDIATION or not spec.enabled:
                state.notes.append(f"Ignored '{step.tool}': not an enabled remediation tool.")
                continue
            try:
                args = spec.input_model.model_validate(step.args).model_dump(mode="json")
            except Exception as exc:
                state.notes.append(f"Ignored '{step.tool}': invalid arguments ({exc}).")
                continue
            if (step.tool, json.dumps(args, sort_keys=True)) in attempted:
                continue
            plan.append(PlanStep(tool=step.tool, args=args, reason=step.reason))
        state.remediation_plan = plan
        if plan:
            self._event(state, "remediation_plan", f"Proposed: {plan[0].tool}({plan[0].args.get('service', '')})",
                        {"plan": [p.model_dump() for p in plan]})
        if decision.escalate or not plan:
            self._finish(state, Phase.ESCALATED, "No safe automatic remediation available; escalated to on-call.")
            return
        self._request_approval(state, plan[0])

    def _request_approval(self, state: IncidentState, step: PlanStep) -> None:
        spec = self.registry.get(step.tool)
        top = state.hypotheses[0] if state.hypotheses else None
        approval = self.approvals.request(
            incident_id=state.incident_id, tool=step.tool, args=step.args, risk=spec.risk.value,
            reason=step.reason, evidence=top.evidence if top else [],
            attempt=state.remediation_attempts + 1)
        state.pending_approval_id = approval.id
        state.approval_status = "pending"
        self._phase(state, Phase.AWAITING_APPROVAL, f"Waiting for approval of {step.tool}")
        self.metrics.approval_requested(spec.risk.value)
        if self.auto_approve_actor:
            self.approvals.decide(approval.id, True, self.auto_approve_actor, "auto-approved by evaluation harness")
            self.resume(state.incident_id)
        elif self.config().auto_approve_low_risk and spec.risk.value == "low":
            self._event(state, "auto_approved", f"{step.tool} is low risk, so it runs without waiting for approval",
                        {"tool": step.tool, "risk": "low"})
            self.approvals.decide(approval.id, True, "sentinel (low risk)", "auto-approved: low-risk fix")
            self.resume(state.incident_id)

    def _remediate(self, state: IncidentState, approval, cfg: RuntimeConfig) -> None:
        self._phase(state, Phase.REMEDIATING, f"Executing {approval.tool}")
        res = self._run_tool(state, approval.tool, approval.args, REMEDIATE, reasoning="approved remediation",
                             approval_id=approval.id, idempotency_key=approval.idempotency_key)
        state.remediation_attempts += 1
        state.pending_approval_id = None
        attempt = {"tool": approval.tool, "args": approval.args, "cause": state.root_cause,
                   "approval_id": approval.id, "approved_by": approval.decided_by,
                   "result": res.result, "idempotent_replay": res.idempotent_replay}
        state.attempted_remediations.append(attempt)
        self.metrics.remediation(approval.tool, res.status)
        if not res.ok:
            attempt["outcome"] = f"execution failed: {res.error}"
            self._event(state, "remediation_failed", f"{approval.tool} failed: {res.error}", {"error": res.error})
            self._after_failed_fix(state, cfg)
            return
        self._event(state, "remediation_executed", f"{approval.tool} executed: {summarize(approval.tool, res.result)}",
                    {"tool": approval.tool, "result": res.result, "idempotent_replay": res.idempotent_replay})

        self._phase(state, Phase.VERIFYING, "Verifying recovery")

        def on_check(check: dict[str, Any]) -> None:
            if "error_rate_pct" in check:
                detail = f"{check.get('status')}, errors {check.get('error_rate_pct')}%, p95 {check.get('p95_latency_ms')}ms"
            else:
                detail = ", ".join(f"{k} {v}" for k, v in check.items() if k not in ("poll", "passed") and v is not None)
            self._event(state, "verification_check",
                        f"Check {check['poll']}: {'pass' if check['passed'] else 'fail'} ({detail})", check)

        result = self._verify(state, approval.tool, cfg, on_check)
        state.verification = result.as_dict()
        self._event(state, "verification_result", ("Recovery verified: " if result.passed else "Not recovered: ")
                    + result.reason, {"passed": result.passed})
        if result.passed:
            attempt["outcome"] = "resolved (verified)"
            self._finish(state, Phase.RESOLVED, None)
        else:
            attempt["outcome"] = f"did not resolve: {result.reason}"
            self._after_failed_fix(state, cfg)

    def _verify(self, state: IncidentState, tool: str, cfg: RuntimeConfig, on_check):
        if self.target is None:
            from app.targets import SimulatorTarget  # local import: targets depend on the agent package
            spec = SimulatorTarget.verification(None, state, tool, cfg)  # type: ignore[arg-type]
        else:
            spec = self.target.verification(state, tool, cfg)

        def check() -> tuple[bool, dict[str, Any]]:
            res = self._run_tool(state, spec.tool, dict(spec.args), INVESTIGATE, reasoning="verification")
            if not (res.ok and res.result):
                return False, {"status": "unknown", "error": res.error}
            return spec.passed(res.result)

        return run_checks(check, sleep=self.clock.sleep, required_consecutive=spec.required,
                          interval_seconds=spec.interval_seconds, settle_seconds=spec.settle_seconds,
                          max_polls=spec.max_polls, criteria=spec.criteria, on_check=on_check)

    def _after_failed_fix(self, state: IncidentState, cfg: RuntimeConfig) -> None:
        if state.remediation_attempts >= cfg.max_remediation_attempts:
            self._finish(state, Phase.FAILED,
                         f"Automatic remediation did not resolve the incident after {state.remediation_attempts} "
                         "attempt(s); escalated to on-call.")
            return
        state.notes.append("Previous remediation did not resolve the incident; re-investigating.")
        self._event(state, "reinvestigating", "Fix did not resolve the incident; starting another investigation round", {})
        planner = self.planner_factory(cfg)
        decision = self._investigate(state, planner, cfg)
        self._diagnose(state, decision, cfg)

    def _finish(self, state: IncidentState, phase: Phase, note: str | None) -> None:
        if note:
            state.notes.append(note)
        state.finished_at = self.clock.now()
        state.phase = phase
        state.current_step = phase.value
        state.execution_status = phase.value
        res = self._run_tool(state, "generate_incident_report", {"incident_id": state.incident_id}, REPORT,
                             reasoning="final report")
        if res.ok:
            state.final_report = res.result
        self._phase(state, phase, phase.value)
        self._event(state, "report_generated", f"Incident {phase.value}. Report generated.",
                    {"status": phase.value, "root_cause": state.root_cause})
        self.metrics.incident_finished(phase.value, (state.finished_at - (state.started_at or state.finished_at)))

    # ================================================================== helpers
    def _context(self, state: IncidentState) -> ToolContext:
        def builder(_incident_id: str) -> dict[str, Any]:
            events = [{"created_at": e.created_at.isoformat(), "type": e.type, "message": e.message}
                      for e in self.repo.events(state.incident_id)]
            return build_report(state, events)
        return ToolContext(incident_id=state.incident_id, simulator=self.simulator,
                           extras={"report_builder": builder})

    def _run_tool(self, state: IncidentState, tool: str | None, args: dict[str, Any], allowed,
                  reasoning: str = "", approval_id: str | None = None,
                  idempotency_key: str | None = None) -> ExecutionResult:
        tool = tool or "?"
        self._event(state, "tool_started", f"Calling {tool}",
                    {"tool": tool, "args": args, "iteration": state.iteration, "reasoning": reasoning})
        with span("tool.execute", tool=tool, incident_id=state.incident_id):
            res = self.executor.execute(tool, args, self._context(state), allowed_categories=allowed,
                                        approval_id=approval_id, idempotency_key=idempotency_key)
        if self.seconds_per_tool_call:
            self.clock.sleep(self.seconds_per_tool_call)
        state.retries += res.retries
        rec = ToolCallRecord(iteration=state.iteration, tool=tool, args=res.args or args, status=res.status,
                             attempts=res.attempts, duration_ms=res.duration_ms, result=res.result, error=res.error,
                             idempotent_replay=res.idempotent_replay, reasoning=reasoning)
        state.tool_history.append(rec)
        self.repo.add_tool_call(state.incident_id, rec)
        summary = summarize(tool, res.result) if res.ok else (res.error or res.status)
        if res.ok and allowed == INVESTIGATE:
            state.findings.append(Finding(tool=tool, args=rec.args, summary=summary))
        payload = {"tool": tool, "args": rec.args, "status": res.status, "attempts": res.attempts,
                   "retries": res.retries, "duration_ms": res.duration_ms, "summary": summary,
                   "error": res.error, "retry_errors": res.retry_errors, "idempotent_replay": res.idempotent_replay}
        if res.ok and tool != "generate_incident_report":
            payload["result"] = res.result
        self._event(state, "tool_completed" if res.ok else "tool_failed",
                    f"{tool}: {summary}" if res.ok else f"{tool} {res.status}: {res.error}", payload)
        self._save(state)
        return res

    def _phase(self, state: IncidentState, phase: Phase, step: str) -> None:
        changed = state.phase != phase
        state.phase = phase
        state.current_step = step
        if changed or phase in (Phase.RESOLVED, Phase.ESCALATED, Phase.FAILED):
            self._event(state, "phase_changed", f"{phase.value.replace('_', ' ').title()}: {step}",
                        {"phase": phase.value, "step": step})
        self._save(state)

    def _event(self, state: IncidentState, type_: str, message: str, data: dict[str, Any]) -> None:
        self.repo.add_event(state.incident_id, type_, message, data)

    def _save(self, state: IncidentState) -> None:
        self.repo.save_state(state)
