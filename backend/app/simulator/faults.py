"""Failure scenarios the simulator can inject, and the root-cause taxonomy used by the agent
and the evaluation benchmark."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class FaultType(str, Enum):
    HIGH_LATENCY = "high_latency"
    DB_CONNECTION_EXHAUSTION = "db_connection_exhaustion"
    HIGH_CPU = "high_cpu"
    MEMORY_EXHAUSTION = "memory_exhaustion"
    BAD_DEPLOYMENT = "bad_deployment"
    CACHE_INCONSISTENCY = "cache_inconsistency"
    INTERMITTENT_ERRORS = "intermittent_errors"


@dataclass(frozen=True)
class FaultInfo:
    label: str
    description: str
    default_service: str
    ramp_seconds: float
    # Remediation tools that actually fix this fault in the simulator. Empty = needs a human.
    fixed_by: frozenset[str]
    root_cause: str


FAULT_CATALOG: dict[FaultType, FaultInfo] = {
    FaultType.HIGH_LATENCY: FaultInfo(
        "High API latency",
        "A downstream dependency (payments-gateway) becomes slow; p95 latency climbs.",
        "payments-api", 8, frozenset(), "downstream_latency",
    ),
    FaultType.DB_CONNECTION_EXHAUSTION: FaultInfo(
        "Database connection exhaustion",
        "The service leaks database connections until the pool is exhausted.",
        "orders-api", 10, frozenset({"restart_service"}), "db_connection_exhaustion",
    ),
    FaultType.HIGH_CPU: FaultInfo(
        "High CPU utilization",
        "A runaway CPU-bound background job saturates the workers.",
        "orders-api", 8, frozenset({"restart_service"}), "high_cpu",
    ),
    FaultType.MEMORY_EXHAUSTION: FaultInfo(
        "Memory exhaustion",
        "A memory leak grows until containers are OOM-killed.",
        "checkout-api", 25, frozenset({"restart_service"}), "memory_exhaustion",
    ),
    FaultType.BAD_DEPLOYMENT: FaultInfo(
        "Bad deployment",
        "A new release introduces a bug that makes requests fail.",
        "orders-api", 3, frozenset({"rollback_deployment"}), "bad_deployment",
    ),
    FaultType.CACHE_INCONSISTENCY: FaultInfo(
        "Cache inconsistency",
        "Stale entries in the application cache disagree with the database.",
        "checkout-api", 5, frozenset({"clear_application_cache"}), "cache_inconsistency",
    ),
    FaultType.INTERMITTENT_ERRORS: FaultInfo(
        "Intermittent HTTP 500 errors",
        "One unhealthy replica resets connections, causing bursts of 500s.",
        "orders-api", 2, frozenset({"restart_service"}), "unhealthy_replica",
    ),
}

ROOT_CAUSES: dict[str, str] = {
    "db_connection_exhaustion": "Database connection pool exhausted",
    "high_cpu": "CPU saturation from a runaway workload",
    "memory_exhaustion": "Memory leak leading to OOM kills",
    "bad_deployment": "Regression introduced by a recent deployment",
    "cache_inconsistency": "Stale or inconsistent application cache",
    "unhealthy_replica": "Unhealthy replica causing intermittent errors",
    "downstream_latency": "Slow downstream dependency",
    "unknown": "Root cause could not be determined",
}


@dataclass
class ActiveFault:
    id: str
    type: FaultType
    service: str
    started_at: float
    intensity: float = 1.0
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def info(self) -> FaultInfo:
        return FAULT_CATALOG[self.type]

    def level(self, t: float) -> float:
        """0..intensity ramp from fault start."""
        if t < self.started_at:
            return 0.0
        ramp = max(self.info.ramp_seconds, 0.1)
        return min(1.0, (t - self.started_at) / ramp) * self.intensity
