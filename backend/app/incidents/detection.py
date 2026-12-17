"""Alert detection: turns threshold breaches in service health into incidents."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.simulator.environment import SERVICES

log = logging.getLogger("sentinel.detection")

ERROR_RATE_ALERT_PCT = 5.0
P95_ALERT_MS = 1000.0
CPU_ALERT_PCT = 90.0
MEMORY_ALERT_PCT = 90.0


@dataclass
class Alert:
    service: str
    title: str
    description: str
    severity: str
    signals: dict[str, Any]


def evaluate(simulator) -> list[Alert]:
    alerts: list[Alert] = []
    for svc in SERVICES:
        h = simulator.service_health(svc)
        if h["status"] == "restarting":
            continue
        cpu = simulator.cpu_usage(svc)["cpu_pct_current"]
        mem = simulator.memory_usage(svc)["memory_pct_current"]
        reasons = []
        if h["error_rate_pct"] >= ERROR_RATE_ALERT_PCT:
            reasons.append(f"5xx rate {h['error_rate_pct']}% (threshold {ERROR_RATE_ALERT_PCT}%)")
        if h["p95_latency_ms"] >= P95_ALERT_MS:
            reasons.append(f"p95 latency {h['p95_latency_ms']:.0f}ms (threshold {P95_ALERT_MS:.0f}ms)")
        if cpu >= CPU_ALERT_PCT:
            reasons.append(f"CPU {cpu}% (threshold {CPU_ALERT_PCT}%)")
        if mem >= MEMORY_ALERT_PCT:
            reasons.append(f"memory {mem}% (threshold {MEMORY_ALERT_PCT}%)")
        if not reasons:
            continue
        sev = "SEV-1" if h["error_rate_pct"] >= 20 or h["p95_latency_ms"] >= 2000 else "SEV-2"
        headline = reasons[0].split(" (")[0]
        alerts.append(Alert(svc, f"{svc}: {headline}", "Alert fired: " + "; ".join(reasons) + ".", sev,
                            {"error_rate_pct": h["error_rate_pct"], "p95_latency_ms": h["p95_latency_ms"],
                             "cpu_pct": cpu, "memory_pct": mem}))
    return alerts


class AlertMonitor:
    """Polls the watched system and opens an incident per service when an alert fires (deduplicated
    against open incidents for the same service).

    `source` is either a function returning alerts (a target's `evaluate`) or a simulator."""

    def __init__(self, source, open_incident: Callable[[Alert], None], has_open: Callable[[str], bool],
                 enabled: Callable[[], bool], interval: float = 5.0,
                 should_open: Callable[[Alert], bool] | None = None) -> None:
        self.evaluate = source if callable(source) else (lambda: evaluate(source))
        self.open_incident = open_incident
        self.has_open = has_open
        self.enabled = enabled
        self.interval = interval
        self.should_open = should_open or (lambda _a: True)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check_once(self) -> list[Alert]:
        opened = []
        for alert in self.evaluate():
            if not self.has_open(alert.service) and self.should_open(alert):
                self.open_incident(alert)
                opened.append(alert)
        return opened

    def start(self) -> None:
        if self._thread:
            return
        self._thread = threading.Thread(target=self._loop, name="alert-monitor", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            if not self.enabled():
                continue
            try:
                self.check_once()
            except Exception:
                log.exception("alert check failed")

    def stop(self) -> None:
        self._stop.set()
