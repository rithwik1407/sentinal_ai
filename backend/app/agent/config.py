"""Runtime-tunable agent configuration (editable from the Settings page, persisted in the DB)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.config import Settings


class RuntimeConfig(BaseModel):
    llm_provider: Literal["auto", "gemini", "rule_based"] = "auto"
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_models: list[str] = Field(default_factory=lambda: ["gemini-3.5-flash-lite"])
    gemini_thinking_level: Literal["off", "minimal", "low", "medium", "high"] = "low"
    llm_timeout_seconds: float = Field(default=25.0, ge=5, le=120)
    llm_fallback_to_rule_based: bool = True
    llm_max_consecutive_failures: int = Field(default=1, ge=1, le=10)
    max_iterations: int = Field(default=12, ge=1, le=50)
    max_tool_retries: int = Field(default=2, ge=0, le=5)
    max_remediation_attempts: int = Field(default=2, ge=1, le=5)
    max_consecutive_blocked_calls: int = Field(default=3, ge=1, le=10)
    verification_checks: int = Field(default=3, ge=1, le=10)
    verification_interval_seconds: float = Field(default=3.0, ge=0, le=60)
    verification_settle_seconds: float = Field(default=8.0, ge=0, le=120)
    incident_timeout_seconds: float = Field(default=600, ge=30, le=7200)
    auto_detect_incidents: bool = True
    auto_investigate: bool = True
    # Low-risk fixes (waking the API, setting the Telegram webhook again) run without waiting for a person.
    auto_approve_low_risk: bool = True
    sim_tool_failure_rate: float = Field(default=0.05, ge=0, le=0.5)
    disabled_tools: list[str] = Field(default_factory=list)

    @classmethod
    def from_settings(cls, s: Settings) -> RuntimeConfig:
        return cls(llm_provider=s.llm_provider if s.llm_provider in ("auto", "gemini", "rule_based") else "auto",
                   gemini_model=s.gemini_model, llm_fallback_to_rule_based=s.llm_fallback_to_rule_based,
                   gemini_fallback_models=[m.strip() for m in s.gemini_fallback_models.split(",") if m.strip()],
                   gemini_thinking_level=s.gemini_thinking_level if s.gemini_thinking_level in
                   ("off", "minimal", "low", "medium", "high") else "low",
                   llm_timeout_seconds=s.gemini_timeout_seconds,
                   llm_max_consecutive_failures=s.llm_max_consecutive_failures,
                   max_iterations=s.max_iterations, max_tool_retries=s.max_tool_retries,
                   max_remediation_attempts=s.max_remediation_attempts,
                   max_consecutive_blocked_calls=s.max_consecutive_blocked_calls,
                   verification_checks=s.verification_checks,
                   verification_interval_seconds=s.verification_interval_seconds,
                   incident_timeout_seconds=s.incident_timeout_seconds,
                   auto_detect_incidents=s.auto_detect_incidents, auto_investigate=s.auto_investigate,
                   sim_tool_failure_rate=s.sim_tool_failure_rate)


class ConfigStore:
    """Holds the live RuntimeConfig; persists changes through the given callbacks."""

    def __init__(self, initial: RuntimeConfig, persist: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._cfg = initial
        self._persist = persist
        self._lock = threading.Lock()
        self._listeners: list[Callable[[RuntimeConfig], None]] = []

    def get(self) -> RuntimeConfig:
        with self._lock:
            return self._cfg.model_copy(deep=True)

    def on_change(self, fn: Callable[[RuntimeConfig], None]) -> None:
        self._listeners.append(fn)
        fn(self.get())

    def update(self, patch: dict[str, Any]) -> RuntimeConfig:
        with self._lock:
            merged = RuntimeConfig.model_validate({**self._cfg.model_dump(), **patch})
            self._cfg = merged
        if self._persist:
            self._persist(merged.model_dump())
        for fn in self._listeners:
            fn(merged)
        return merged.model_copy(deep=True)
