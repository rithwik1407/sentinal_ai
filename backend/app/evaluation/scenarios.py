"""Benchmark dataset: 20 incident scenarios with known root causes and expected outcomes.

Several scenarios contain red herrings (an unrelated deployment, extra CPU load, noisy warnings)
so that a planner which pattern-matches on a single signal can get them wrong.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Scenario:
    id: str
    name: str
    fault: str
    service: str
    expected_root_cause: str
    expected_outcome: str  # resolved | escalated
    required_tools: frozenset[str]
    intensity: float = 1.0
    params: dict[str, Any] = field(default_factory=dict)
    report: str = ""
    warmup_seconds: int = 60


DB = frozenset({"get_database_status", "get_error_logs"})
CPU = frozenset({"get_cpu_usage"})
MEM = frozenset({"get_memory_usage"})
DEPLOY = frozenset({"inspect_recent_deployments", "get_error_logs"})
CACHE = frozenset({"get_error_logs"})
REPLICA = frozenset({"get_service_health", "get_error_logs"})
LATENCY = frozenset({"get_error_logs"})

SCENARIOS: list[Scenario] = [
    Scenario("S01", "DB pool exhaustion on orders-api", "db_connection_exhaustion", "orders-api",
             "db_connection_exhaustion", "resolved", DB),
    Scenario("S02", "DB pool exhaustion on payments-api", "db_connection_exhaustion", "payments-api",
             "db_connection_exhaustion", "resolved", DB, intensity=0.9),
    Scenario("S03", "DB exhaustion with an unrelated deploy (red herring)", "db_connection_exhaustion", "orders-api",
             "db_connection_exhaustion", "resolved", DB, params={"noise_deploy": True}),
    Scenario("S04", "Release that leaks DB connections (looks like a DB problem)", "bad_deployment", "orders-api",
             "bad_deployment", "resolved", DEPLOY | {"get_database_status"}, params={"leak_connections": True}),
    Scenario("S05", "Runaway CPU job on orders-api", "high_cpu", "orders-api", "high_cpu", "resolved", CPU),
    Scenario("S06", "CPU saturation on checkout-api", "high_cpu", "checkout-api", "high_cpu", "resolved", CPU,
             intensity=0.85),
    Scenario("S07", "CPU saturation with noisy warnings", "high_cpu", "payments-api", "high_cpu", "resolved", CPU,
             params={"noise_logs": True}),
    Scenario("S08", "Memory leak on checkout-api", "memory_exhaustion", "checkout-api", "memory_exhaustion",
             "resolved", MEM),
    Scenario("S09", "Slow memory leak, early stage", "memory_exhaustion", "payments-api", "memory_exhaustion",
             "resolved", MEM, intensity=0.45, report="payments-api latency has been creeping up."),
    Scenario("S10", "Memory leak with a recent harmless deploy (red herring)", "memory_exhaustion", "orders-api",
             "memory_exhaustion", "resolved", MEM, params={"noise_deploy": True}),
    Scenario("S11", "Bad release on orders-api", "bad_deployment", "orders-api", "bad_deployment", "resolved", DEPLOY),
    Scenario("S12", "Bad release on payments-api", "bad_deployment", "payments-api", "bad_deployment", "resolved",
             DEPLOY),
    Scenario("S13", "Bad release on checkout-api with elevated CPU (red herring)", "bad_deployment", "checkout-api",
             "bad_deployment", "resolved", DEPLOY, params={"noise_cpu": 25}),
    Scenario("S14", "Stale cache on checkout-api", "cache_inconsistency", "checkout-api", "cache_inconsistency",
             "resolved", CACHE, report="Customers report wrong order totals at checkout."),
    Scenario("S15", "Stale cache on orders-api with a recent deploy (red herring)", "cache_inconsistency",
             "orders-api", "cache_inconsistency", "resolved", CACHE, params={"noise_deploy": True},
             report="Order totals do not match invoices."),
    Scenario("S16", "Unhealthy replica on orders-api", "intermittent_errors", "orders-api", "unhealthy_replica",
             "resolved", REPLICA),
    Scenario("S17", "Barely failing replica on payments-api", "intermittent_errors", "payments-api",
             "unhealthy_replica", "resolved", REPLICA, intensity=0.3,
             report="A few customers see sporadic payment errors."),
    Scenario("S18", "Slow payments gateway", "high_latency", "payments-api", "downstream_latency", "escalated",
             LATENCY),
    Scenario("S19", "Slow payments gateway with a recent deploy (red herring)", "high_latency", "payments-api",
             "downstream_latency", "escalated", LATENCY, params={"noise_deploy": True}),
    Scenario("S20", "Slow downstream dependency with extra CPU load (red herring)", "high_latency", "payments-api",
             "downstream_latency", "escalated", LATENCY, intensity=0.8, params={"noise_cpu": 30}),
]
