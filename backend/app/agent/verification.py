"""Recovery verification. An incident is only marked resolved after the service passes several
consecutive health checks made through the same audited tools the agent uses."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.agent.executor import ExecutionResult

MAX_ERROR_RATE_PCT = 2.0
MAX_P95_MS = 500.0


@dataclass
class VerificationResult:
    passed: bool
    checks: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, "reason": self.reason, "checks": self.checks,
                "criteria": {"status": "healthy", "max_error_rate_pct": MAX_ERROR_RATE_PCT,
                             "max_p95_ms": MAX_P95_MS}}


def verify_recovery(service: str, *, run_tool: Callable[[str, dict[str, Any]], ExecutionResult],
                    sleep: Callable[[float], None], required_consecutive: int = 3,
                    interval_seconds: float = 3.0, settle_seconds: float = 8.0,
                    on_check: Callable[[dict[str, Any]], None] | None = None) -> VerificationResult:
    max_polls = required_consecutive + 6
    sleep(settle_seconds)
    checks: list[dict[str, Any]] = []
    consecutive = 0
    for i in range(1, max_polls + 1):
        res = run_tool("get_service_health", {"service": service})
        if res.ok and res.result:
            r = res.result
            ok = (r["status"] == "healthy" and r["error_rate_pct"] < MAX_ERROR_RATE_PCT
                  and r["p95_latency_ms"] < MAX_P95_MS)
            check = {"poll": i, "passed": ok, "status": r["status"], "error_rate_pct": r["error_rate_pct"],
                     "p95_latency_ms": r["p95_latency_ms"]}
        else:
            ok = False
            check = {"poll": i, "passed": False, "status": "unknown", "error": res.error}
        checks.append(check)
        if on_check:
            on_check(check)
        consecutive = consecutive + 1 if ok else 0
        if consecutive >= required_consecutive:
            return VerificationResult(True, checks, f"{required_consecutive} consecutive healthy checks")
        if i < max_polls:
            sleep(interval_seconds)
    return VerificationResult(False, checks,
                              f"service did not pass {required_consecutive} consecutive healthy checks in {max_polls} polls")
