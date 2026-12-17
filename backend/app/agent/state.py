"""Incident execution state. This object is the single source of truth for an agent run and is
persisted (as JSON) after every step, so a paused run can resume after a restart."""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class Phase(str, Enum):
    QUEUED = "queued"
    PLANNING = "planning"
    INVESTIGATING = "investigating"
    DIAGNOSING = "diagnosing"
    AWAITING_APPROVAL = "awaiting_approval"
    REMEDIATING = "remediating"
    VERIFYING = "verifying"
    RESOLVED = "resolved"
    ESCALATED = "escalated"
    FAILED = "failed"


TERMINAL_PHASES = {Phase.RESOLVED, Phase.ESCALATED, Phase.FAILED}


class ToolCallRecord(BaseModel):
    iteration: int
    tool: str
    args: dict[str, Any]
    status: str  # success | error | invalid_arguments | blocked | timeout | denied
    attempts: int = 1
    duration_ms: float = 0.0
    result: dict[str, Any] | None = None
    error: str | None = None
    idempotent_replay: bool = False
    reasoning: str | None = None


class Finding(BaseModel):
    tool: str
    args: dict[str, Any]
    summary: str


class Hypothesis(BaseModel):
    cause: str
    description: str
    confidence: float = Field(ge=0, le=1)
    evidence: list[str] = Field(default_factory=list)


class PlanStep(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class LLMUsage(BaseModel):
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms_total: float = 0.0
    last_latency_ms: float = 0.0

    def add(self, prompt: int, completion: int, latency_ms: float) -> None:
        self.calls += 1
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.latency_ms_total += latency_ms
        self.last_latency_ms = latency_ms


class IncidentState(BaseModel):
    incident_id: str
    title: str
    description: str = ""
    service: str
    phase: Phase = Phase.QUEUED
    iteration: int = 0
    current_step: str = "queued"
    plan: list[str] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    tool_history: list[ToolCallRecord] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    root_cause: str | None = None
    initial_root_cause: str | None = None
    summary: str | None = None
    remediation_plan: list[PlanStep] = Field(default_factory=list)
    attempted_remediations: list[dict[str, Any]] = Field(default_factory=list)
    remediation_attempts: int = 0
    pending_approval_id: str | None = None
    approval_status: str | None = None
    execution_status: str = "pending"
    verification: dict[str, Any] | None = None
    notes: list[str] = Field(default_factory=list)
    llm: LLMUsage = Field(default_factory=LLMUsage)
    provider: str = "rule_based"
    blocked_calls: int = 0
    llm_failures: int = 0
    llm_disabled: bool = False
    retries: int = 0
    started_at: float | None = None
    finished_at: float | None = None
    final_report: dict[str, Any] | None = None

    @property
    def is_terminal(self) -> bool:
        return self.phase in TERMINAL_PHASES

    def successful_calls(self) -> list[ToolCallRecord]:
        return [c for c in self.tool_history if c.status == "success"]

    def latest_result(self, tool: str, **match: Any) -> dict[str, Any] | None:
        for call in reversed(self.tool_history):
            if call.tool == tool and call.status == "success" and all(call.args.get(k) == v for k, v in match.items()):
                return call.result
        return None
