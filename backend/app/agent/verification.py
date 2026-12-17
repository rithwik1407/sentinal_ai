"""Recovery verification. An incident is only marked resolved after the system passes several
consecutive health checks made through the same audited tools the agent uses."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

MAX_ERROR_RATE_PCT = 2.0
MAX_P95_MS = 500.0


@dataclass
class VerificationResult:
    passed: bool
    checks: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""
    criteria: dict[str, Any] = field(default_factory=lambda: {"status": "healthy", "max_error_rate_pct": MAX_ERROR_RATE_PCT,
                                                              "max_p95_ms": MAX_P95_MS})

    def as_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, "reason": self.reason, "checks": self.checks, "criteria": self.criteria}


def run_checks(check: Callable[[], tuple[bool, dict[str, Any]]], *, sleep: Callable[[float], None],
               required_consecutive: int, interval_seconds: float, settle_seconds: float, max_polls: int,
               criteria: dict[str, Any] | None = None,
               on_check: Callable[[dict[str, Any]], None] | None = None) -> VerificationResult:
    """Poll `check` until it passes `required_consecutive` times in a row, or `max_polls` run out."""
    sleep(settle_seconds)
    checks: list[dict[str, Any]] = []
    consecutive = 0
    extra = {"criteria": criteria} if criteria else {}
    for i in range(1, max_polls + 1):
        ok, detail = check()
        entry = {"poll": i, "passed": ok, **detail}
        checks.append(entry)
        if on_check:
            on_check(entry)
        consecutive = consecutive + 1 if ok else 0
        if consecutive >= required_consecutive:
            return VerificationResult(True, checks, f"{required_consecutive} consecutive healthy checks", **extra)
        if i < max_polls:
            sleep(interval_seconds)
    return VerificationResult(False, checks,
                              f"did not pass {required_consecutive} consecutive healthy checks in {max_polls} polls", **extra)


def verify_recovery(service: str, *, run_tool, sleep: Callable[[float], None], required_consecutive: int = 3,
                    interval_seconds: float = 3.0, settle_seconds: float = 8.0,
                    on_check: Callable[[dict[str, Any]], None] | None = None) -> VerificationResult:
    """Simulator verification (kept for callers that check one simulated service)."""
    def check() -> tuple[bool, dict[str, Any]]:
        res = run_tool("get_service_health", {"service": service})
        if not (res.ok and res.result):
            return False, {"status": "unknown", "error": res.error}
        r = res.result
        ok = r["status"] == "healthy" and r["error_rate_pct"] < MAX_ERROR_RATE_PCT and r["p95_latency_ms"] < MAX_P95_MS
        return ok, {"status": r["status"], "error_rate_pct": r["error_rate_pct"], "p95_latency_ms": r["p95_latency_ms"]}
    return run_checks(check, sleep=sleep, required_consecutive=required_consecutive, interval_seconds=interval_seconds,
                      settle_seconds=settle_seconds, max_polls=required_consecutive + 6, on_check=on_check)
