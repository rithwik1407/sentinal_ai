"""Incident use cases shared by the API, the alert monitor and the evaluation harness."""

from __future__ import annotations

from app.agent.state import Phase
from app.agent.worker import AgentWorker
from app.database.models import Incident
from app.incidents.repository import IncidentRepository


class InvalidTransition(Exception):
    pass


class IncidentService:
    def __init__(self, repo: IncidentRepository, worker: AgentWorker) -> None:
        self.repo = repo
        self.worker = worker

    def create(self, *, title: str, service: str, description: str = "", severity: str = "SEV-2",
               source: str = "manual", investigate: bool = False) -> Incident:
        incident = self.repo.create_incident(title=title, service=service, description=description,
                                             severity=severity, source=source)
        self.repo.audit("api" if source == "manual" else "alert-monitor", "incident.created", incident.id,
                        {"service": service, "severity": severity, "source": source})
        if investigate:
            self.investigate(incident.id)
        return incident

    def investigate(self, incident_id: str) -> bool:
        incident = self.repo.get(incident_id)
        if incident.status != Phase.QUEUED.value:
            raise InvalidTransition(f"incident is already {incident.status}")
        return self.worker.submit_start(incident_id) is not None
