"""Persistence for incidents, execution state, tool calls, timeline, approvals, idempotency
records and the audit log. Each method uses its own short transaction, so it is safe to call
from API handlers and background workers concurrently."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.agent.state import IncidentState, Phase, ToolCallRecord
from app.database.models import (
    Approval,
    AuditLog,
    Incident,
    RemediationAction,
    TimelineEvent,
    ToolCall,
)
from app.database.session import session_scope

OPEN_STATUSES = {p.value for p in Phase} - {Phase.RESOLVED.value, Phase.ESCALATED.value, Phase.FAILED.value}


def _now() -> datetime:
    return datetime.now(UTC)


class NotFoundError(KeyError):
    pass


class IncidentRepository:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.sf = session_factory

    # ------------------------------------------------------------ incidents
    def create_incident(self, *, title: str, service: str, description: str = "", severity: str = "SEV-2",
                        source: str = "manual") -> Incident:
        incident_id = "INC-" + uuid.uuid4().hex[:6].upper()
        state = IncidentState(incident_id=incident_id, title=title, description=description, service=service)
        with session_scope(self.sf) as s:
            row = Incident(id=incident_id, title=title, description=description, service=service,
                           severity=severity, source=source, status=Phase.QUEUED.value,
                           state=state.model_dump(mode="json"))
            s.add(row)
            s.add(TimelineEvent(incident_id=incident_id, type="incident_created",
                                message=f"Incident created ({source}): {title}",
                                data={"service": service, "severity": severity, "source": source}))
        return row

    def get(self, incident_id: str) -> Incident:
        with session_scope(self.sf) as s:
            row = s.get(Incident, incident_id)
            if row is None:
                raise NotFoundError(incident_id)
            return row

    def list(self, status: str | None = None, limit: int = 100, offset: int = 0) -> list[Incident]:
        with session_scope(self.sf) as s:
            q = select(Incident).order_by(Incident.created_at.desc()).limit(limit).offset(offset)
            if status == "active":
                q = q.where(Incident.status.in_(OPEN_STATUSES))
            elif status:
                q = q.where(Incident.status == status)
            return list(s.scalars(q))

    def delete_incidents_for_services(self, services: list[str]) -> int:
        """Delete incidents (and their events, tool calls and approvals) for the given services."""
        from app.database.models import Approval, RemediationAction, TimelineEvent, ToolCall
        with session_scope(self.sf) as s:
            ids = list(s.scalars(select(Incident.id).where(Incident.service.in_(services))))
            if not ids:
                return 0
            for model in (ToolCall, TimelineEvent, Approval, RemediationAction):
                s.execute(delete(model).where(model.incident_id.in_(ids)))
            s.execute(delete(Incident).where(Incident.id.in_(ids)))
            return len(ids)

    def has_open_incident(self, service: str) -> bool:
        with session_scope(self.sf) as s:
            q = select(func.count()).select_from(Incident).where(
                Incident.service == service, Incident.status.in_(OPEN_STATUSES))
            return s.scalar(q) > 0

    def load_state(self, incident_id: str) -> IncidentState:
        return IncidentState.model_validate(self.get(incident_id).state)

    def save_state(self, state: IncidentState) -> None:
        with session_scope(self.sf) as s:
            row = s.get(Incident, state.incident_id)
            if row is None:
                raise NotFoundError(state.incident_id)
            row.state = state.model_dump(mode="json")
            row.status = state.phase.value
            if state.hypotheses:
                row.root_cause = state.root_cause or state.hypotheses[0].cause
                row.root_cause_confidence = state.hypotheses[0].confidence
            row.tool_call_count = len([c for c in state.tool_history if c.status not in ("blocked",)])
            row.retry_count = state.retries
            row.prompt_tokens = state.llm.prompt_tokens
            row.completion_tokens = state.llm.completion_tokens
            row.llm_latency_ms = state.llm.latency_ms_total
            if state.final_report is not None:
                row.report = state.final_report
            if state.phase in (Phase.RESOLVED, Phase.ESCALATED, Phase.FAILED) and row.resolved_at is None:
                row.resolved_at = _now()
            row.updated_at = _now()

    def stats(self) -> dict[str, Any]:
        with session_scope(self.sf) as s:
            rows = list(s.scalars(select(Incident)))
        total = len(rows)
        resolved = [r for r in rows if r.status == Phase.RESOLVED.value]
        finished = [r for r in rows if r.status in ("resolved", "escalated", "failed")]
        durations = [(r.resolved_at - r.created_at).total_seconds() for r in resolved
                     if r.resolved_at and r.created_at]
        by_cause: dict[str, int] = {}
        for r in rows:
            if r.root_cause:
                by_cause[r.root_cause] = by_cause.get(r.root_cause, 0) + 1
        return {
            "total": total,
            "active": len([r for r in rows if r.status in OPEN_STATUSES]),
            "resolved": len(resolved),
            "escalated": len([r for r in rows if r.status == "escalated"]),
            "failed": len([r for r in rows if r.status == "failed"]),
            "awaiting_approval": len([r for r in rows if r.status == "awaiting_approval"]),
            "avg_resolution_seconds": round(sum(durations) / len(durations), 1) if durations else None,
            "agent_success_rate": round(len(resolved) / len(finished), 3) if finished else None,
            "total_tool_calls": sum(r.tool_call_count for r in rows),
            "total_tokens": sum(r.prompt_tokens + r.completion_tokens for r in rows),
            "root_causes": by_cause,
        }

    # --------------------------------------------------------- tool calls
    def add_tool_call(self, incident_id: str, rec: ToolCallRecord) -> int:
        with session_scope(self.sf) as s:
            row = ToolCall(incident_id=incident_id, iteration=rec.iteration, tool=rec.tool, args=rec.args,
                           status=rec.status, attempts=rec.attempts, duration_ms=rec.duration_ms,
                           result=rec.result, error=rec.error, idempotent_replay=rec.idempotent_replay)
            s.add(row)
            s.flush()
            return row.id

    def tool_calls(self, incident_id: str) -> list[ToolCall]:
        with session_scope(self.sf) as s:
            return list(s.scalars(select(ToolCall).where(ToolCall.incident_id == incident_id).order_by(ToolCall.id)))

    def tool_stats(self) -> dict[str, dict[str, Any]]:
        with session_scope(self.sf) as s:
            rows = s.execute(select(ToolCall.tool, ToolCall.status, func.count(), func.avg(ToolCall.duration_ms))
                             .group_by(ToolCall.tool, ToolCall.status)).all()
        out: dict[str, dict[str, Any]] = {}
        for tool, status, count, avg in rows:
            d = out.setdefault(tool, {"calls": 0, "success": 0, "failure": 0, "blocked": 0, "avg_duration_ms": 0.0})
            d["calls"] += count
            if status == "success":
                d["success"] += count
                d["avg_duration_ms"] = round(float(avg or 0), 2)
            elif status == "blocked":
                d["blocked"] += count
            else:
                d["failure"] += count
        return out

    # ------------------------------------------------------------- timeline
    def add_event(self, incident_id: str, type_: str, message: str, data: dict[str, Any] | None = None) -> int:
        with session_scope(self.sf) as s:
            row = TimelineEvent(incident_id=incident_id, type=type_, message=message, data=data or {})
            s.add(row)
            s.flush()
            return row.id

    def events(self, incident_id: str, after_id: int = 0, limit: int = 500) -> list[TimelineEvent]:
        with session_scope(self.sf) as s:
            q = (select(TimelineEvent).where(TimelineEvent.incident_id == incident_id, TimelineEvent.id > after_id)
                 .order_by(TimelineEvent.id).limit(limit))
            return list(s.scalars(q))

    def recent_events(self, limit: int = 30) -> list[TimelineEvent]:
        with session_scope(self.sf) as s:
            return list(s.scalars(select(TimelineEvent).order_by(TimelineEvent.id.desc()).limit(limit)))

    # ---------------------------------------------------------- idempotency
    def get_action(self, key: str) -> dict[str, Any] | None:
        with session_scope(self.sf) as s:
            row = s.get(RemediationAction, key)
            return dict(row.result) if row else None

    def save_action(self, key: str, incident_id: str | None, tool: str, args: dict[str, Any],
                    result: dict[str, Any]) -> None:
        try:
            with session_scope(self.sf) as s:
                s.add(RemediationAction(idempotency_key=key, incident_id=incident_id or "", tool=tool,
                                        args=args, result=result))
        except IntegrityError:
            pass  # already recorded by a concurrent execution: first write wins

    # ------------------------------------------------------------ approvals
    def create_approval(self, *, incident_id: str, tool: str, args: dict[str, Any], risk: str, reason: str,
                        evidence: list[str], idempotency_key: str) -> Approval:
        with session_scope(self.sf) as s:
            row = Approval(id="APR-" + uuid.uuid4().hex[:6].upper(), incident_id=incident_id, tool=tool,
                           args=args, risk=risk, reason=reason, evidence=evidence,
                           idempotency_key=idempotency_key, status="pending")
            s.add(row)
            return row

    def get_approval(self, approval_id: str) -> Approval:
        with session_scope(self.sf) as s:
            row = s.get(Approval, approval_id)
            if row is None:
                raise NotFoundError(approval_id)
            return row

    def list_approvals(self, status: str | None = None, limit: int = 200) -> list[Approval]:
        with session_scope(self.sf) as s:
            q = select(Approval).order_by(Approval.requested_at.desc()).limit(limit)
            if status:
                q = q.where(Approval.status == status)
            return list(s.scalars(q))

    def decide_approval(self, approval_id: str, status: str, actor: str, note: str | None) -> Approval:
        """Atomically move a pending approval to approved/rejected. Raises ValueError if not pending."""
        with session_scope(self.sf) as s:
            row = s.get(Approval, approval_id, with_for_update=True)
            if row is None:
                raise NotFoundError(approval_id)
            if row.status != "pending":
                raise ValueError(f"approval {approval_id} is already {row.status}")
            row.status, row.decided_by, row.decision_note, row.decided_at = status, actor, note, _now()
            return row

    # ---------------------------------------------------------------- audit
    def audit(self, actor: str, action: str, target: str = "", details: dict[str, Any] | None = None) -> None:
        with session_scope(self.sf) as s:
            s.add(AuditLog(actor=actor, action=action, target=target, details=details or {}))

    def audit_log(self, limit: int = 200) -> list[AuditLog]:
        with session_scope(self.sf) as s:
            return list(s.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)))
