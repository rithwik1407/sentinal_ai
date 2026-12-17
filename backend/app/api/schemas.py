"""Request and response schemas for the REST API."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.simulator.faults import FaultType

ServiceName = Literal["orders-api", "payments-api", "checkout-api"]
AnyService = Literal["orders-api", "payments-api", "checkout-api", "squadsync-api", "squadsync-web"]


class IncidentCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    service: AnyService
    description: str = Field(default="", max_length=4000)
    severity: Literal["SEV-1", "SEV-2", "SEV-3"] = "SEV-2"
    investigate: bool = Field(default=False, description="Start the agent immediately")


class IncidentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    description: str
    service: str
    severity: str
    source: str
    status: str
    root_cause: str | None
    root_cause_confidence: float | None
    tool_call_count: int
    retry_count: int
    prompt_tokens: int
    completion_tokens: int
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    current_step: str | None = None
    progress: float = 0.0


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    incident_id: str
    tool: str
    args: dict[str, Any]
    risk: str
    reason: str
    evidence: list[str]
    idempotency_key: str
    status: str
    decided_by: str | None
    decision_note: str | None
    requested_at: datetime
    decided_at: datetime | None


class IncidentDetail(IncidentOut):
    state: dict[str, Any]
    report: dict[str, Any] | None
    approvals: list[ApprovalOut] = Field(default_factory=list)
    running: bool = False


class ToolCallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    iteration: int
    tool: str
    args: dict[str, Any]
    status: str
    attempts: int
    duration_ms: float
    result: dict[str, Any] | None
    error: str | None
    idempotent_replay: bool
    created_at: datetime


class ExecutionOut(BaseModel):
    incident_id: str
    phase: str
    current_step: str
    iteration: int
    running: bool
    provider: str
    plan: list[str]
    hypotheses: list[dict[str, Any]]
    remediation_plan: list[dict[str, Any]]
    verification: dict[str, Any] | None
    llm: dict[str, Any]
    retries: int
    blocked_calls: int
    tool_calls: list[ToolCallOut]


class TimelineEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: str
    type: str
    message: str
    data: dict[str, Any]
    created_at: datetime


class DecisionIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class TriggerIn(BaseModel):
    fault_type: FaultType
    service: ServiceName | None = None
    intensity: float = Field(default=1.0, ge=0.1, le=1.0)
    params: dict[str, Any] = Field(default_factory=dict)


class EvaluationIn(BaseModel):
    provider: Literal["auto", "gemini", "rule_based"] | None = None
    scenario_ids: list[str] | None = None


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    llm_provider: Literal["auto", "gemini", "rule_based"] | None = None
    gemini_model: str | None = Field(default=None, max_length=64, pattern=r"^[a-zA-Z0-9.\-]+$")
    llm_fallback_to_rule_based: bool | None = None
    gemini_fallback_models: list[Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9.\-]{3,64}$")]] | None = \
        Field(default=None, max_length=5)
    gemini_thinking_level: Literal["off", "minimal", "low", "medium", "high"] | None = None
    llm_timeout_seconds: float | None = Field(default=None, ge=5, le=120)
    llm_max_consecutive_failures: int | None = Field(default=None, ge=1, le=10)
    max_iterations: int | None = Field(default=None, ge=1, le=50)
    max_tool_retries: int | None = Field(default=None, ge=0, le=5)
    max_remediation_attempts: int | None = Field(default=None, ge=1, le=5)
    max_consecutive_blocked_calls: int | None = Field(default=None, ge=1, le=10)
    verification_checks: int | None = Field(default=None, ge=1, le=10)
    verification_interval_seconds: float | None = Field(default=None, ge=0, le=60)
    verification_settle_seconds: float | None = Field(default=None, ge=0, le=120)
    incident_timeout_seconds: float | None = Field(default=None, ge=30, le=7200)
    auto_detect_incidents: bool | None = None
    auto_investigate: bool | None = None
    auto_approve_low_risk: bool | None = None
    sim_tool_failure_rate: float | None = Field(default=None, ge=0, le=0.5)
    disabled_tools: list[str] | None = None
