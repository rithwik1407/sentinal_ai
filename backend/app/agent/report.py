"""Incident report generation (structured JSON plus Markdown)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.agent.memory import summarize
from app.agent.state import IncidentState


def build_report(state: IncidentState, events: list[dict[str, Any]]) -> dict[str, Any]:
    from app.targets import describe_cause  # local: targets import the agent package
    top = state.hypotheses[0] if state.hypotheses else None
    duration = (state.finished_at - state.started_at) if state.finished_at and state.started_at else None
    evidence = [f"{c.tool}: {summarize(c.tool, c.result)}" for c in state.tool_history
                if c.status == "success" and c.tool not in ("generate_incident_report",)]
    report = {
        "incident_id": state.incident_id,
        "title": state.title,
        "service": state.service,
        "status": state.phase.value,
        "generated_at": datetime.now(UTC).isoformat(),
        "summary": state.summary,
        "root_cause": ({"cause": top.cause, "description": describe_cause(top.cause, top.description),
                        "confidence": top.confidence, "evidence": top.evidence} if top else None),
        "hypotheses": [h.model_dump() for h in state.hypotheses],
        "evidence": evidence[-12:],
        "actions": state.attempted_remediations,
        "verification": state.verification,
        "timeline": [{"at": e["created_at"], "type": e["type"], "message": e["message"]} for e in events
                     if e["type"] not in ("tool_started",)][-40:],
        "metrics": {
            "duration_seconds": round(duration, 1) if duration is not None else None,
            "tool_calls": len([c for c in state.tool_history if c.status != "blocked"]),
            "blocked_calls": state.blocked_calls,
            "retries": state.retries,
            "iterations": state.iteration,
            "llm_calls": state.llm.calls,
            "prompt_tokens": state.llm.prompt_tokens,
            "completion_tokens": state.llm.completion_tokens,
            "llm_latency_ms_total": round(state.llm.latency_ms_total, 1),
            "provider": state.provider,
        },
        "notes": state.notes,
    }
    report["markdown"] = to_markdown(report)
    return report


def to_markdown(r: dict[str, Any]) -> str:
    rc = r.get("root_cause") or {}
    lines = [f"# Incident report {r['incident_id']}", "", f"**{r['title']}**", "",
             f"- Service: `{r['service']}`", f"- Outcome: **{r['status']}**",
             f"- Duration: {r['metrics']['duration_seconds']} s", "", "## Summary", "", r.get("summary") or "-", "",
             "## Root cause", "", f"{rc.get('description', 'unknown')} (confidence {rc.get('confidence', 0):.0%})", ""]
    for e in rc.get("evidence", []):
        lines.append(f"- {e}")
    lines += ["", "## Actions", ""]
    for a in r["actions"] or [{"tool": "none"}]:
        lines.append(f"- {a.get('tool')} {a.get('args', '')} -> {a.get('outcome', '')}")
    v = r.get("verification") or {}
    lines += ["", "## Verification", "", f"{'Passed' if v.get('passed') else 'Not passed'}: {v.get('reason', '-')}",
              "", "## Evidence", ""] + [f"- {e}" for e in r["evidence"]]
    m = r["metrics"]
    lines += ["", "## Execution", "",
              f"{m['tool_calls']} tool calls, {m['blocked_calls']} blocked, {m['retries']} retries, "
              f"{m['llm_calls']} model calls, {m['prompt_tokens'] + m['completion_tokens']} tokens ({m['provider']})."]
    return "\n".join(lines)
