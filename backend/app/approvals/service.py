"""Human approval workflow for sensitive actions.

The executor asks `is_approved(approval_id, tool, args)` before it runs any tool marked
`requires_approval`. Approval records are only created by the runtime and only decided through
the API by a human (or, in the offline benchmark, by the evaluation harness, which is recorded
as its own actor). The model has no path to create or approve one.
"""

from __future__ import annotations

from typing import Any

from app.database.models import Approval
from app.incidents.repository import IncidentRepository


class ApprovalService:
    def __init__(self, repo: IncidentRepository) -> None:
        self.repo = repo

    def request(self, *, incident_id: str, tool: str, args: dict[str, Any], risk: str, reason: str,
                evidence: list[str], attempt: int) -> Approval:
        key = f"{incident_id}:{tool}:{args.get('service', '')}:attempt-{attempt}"
        approval = self.repo.create_approval(incident_id=incident_id, tool=tool, args=args, risk=risk,
                                             reason=reason, evidence=evidence, idempotency_key=key)
        self.repo.add_event(incident_id, "approval_requested",
                            f"Approval required: {tool}({args.get('service', '')}) [{risk} risk]",
                            {"approval_id": approval.id, "tool": tool, "args": args, "risk": risk, "reason": reason})
        self.repo.audit("sentinel-agent", "approval.requested", approval.id,
                        {"incident_id": incident_id, "tool": tool, "args": args, "risk": risk})
        return approval

    def decide(self, approval_id: str, approve: bool, actor: str, note: str | None = None) -> Approval:
        status = "approved" if approve else "rejected"
        approval = self.repo.decide_approval(approval_id, status, actor, note)
        self.repo.add_event(approval.incident_id, "approval_decided",
                            f"{approval.tool} {status} by {actor}" + (f": {note}" if note else ""),
                            {"approval_id": approval.id, "status": status, "actor": actor})
        self.repo.audit(actor, f"approval.{status}", approval.id,
                        {"incident_id": approval.incident_id, "tool": approval.tool, "args": approval.args,
                         "note": note})
        return approval

    def is_approved(self, approval_id: str, tool: str, args: dict[str, Any]) -> bool:
        try:
            a = self.repo.get_approval(approval_id)
        except KeyError:
            return False
        return a.status == "approved" and a.tool == tool and a.args == args
