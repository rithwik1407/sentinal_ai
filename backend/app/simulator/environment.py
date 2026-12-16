"""A small, stateful simulation of a production system.

Three API services share one PostgreSQL database and one Redis cache. The simulator advances
in 1-second ticks: every tick it computes metrics for each service from baselines, noise and
any active faults, and writes realistic log lines. Tools read this state; nothing about the
injected fault is exposed to the agent except through its observable effects.
"""

from __future__ import annotations

import math
import random
import re
import threading
import uuid
from collections import Counter, deque
from dataclasses import asdict, dataclass, field
from typing import Any

from app.simulator.clock import Clock, RealClock
from app.simulator.faults import FAULT_CATALOG, ActiveFault, FaultType

DATABASE = "orders-db"
CACHE = "redis-cache"
DB_MAX_CONNECTIONS = 100
HISTORY_SECONDS = 1800
MAX_CATCHUP_TICKS = 600

BASELINES: dict[str, dict[str, Any]] = {
    "orders-api": {"rps": 120, "p95": 110, "cpu": 32, "mem": 46, "db": 18, "version": "2.14.0",
                   "routes": ["GET /api/orders/{id}", "POST /api/orders", "GET /api/orders"]},
    "payments-api": {"rps": 75, "p95": 140, "cpu": 28, "mem": 52, "db": 10, "version": "3.2.1",
                     "routes": ["POST /api/payments", "GET /api/payments/{id}"]},
    "checkout-api": {"rps": 60, "p95": 95, "cpu": 25, "mem": 40, "db": 8, "version": "1.9.4",
                     "routes": ["POST /api/checkout", "GET /api/cart/{id}"]},
}
SERVICES = list(BASELINES)


class TelemetryUnavailableError(Exception):
    """Transient failure reading telemetry. Tools surface it so the executor can retry."""


class SimulatorError(Exception):
    pass


@dataclass
class Sample:
    ts: float
    rps: float
    error_rate: float  # percent
    p95_ms: float
    cpu: float  # percent
    mem: float  # percent of limit
    db_conns: float
    status: str


@dataclass
class LogEntry:
    ts: float
    service: str
    level: str
    message: str


@dataclass
class Deployment:
    id: str
    service: str
    version: str
    previous_version: str | None
    deployed_at: float
    author: str
    change: str
    kind: str = "deploy"  # deploy | rollback


@dataclass
class ServiceRuntime:
    name: str
    version: str
    started_at: float
    restarting_until: float = 0.0
    restarts: int = 0
    history: deque = field(default_factory=lambda: deque(maxlen=HISTORY_SECONDS))


class SimulatedEnvironment:
    def __init__(self, clock: Clock | None = None, seed: int | None = None,
                 tool_failure_rate: float = 0.0, warmup_seconds: int = 120) -> None:
        self.clock = clock or RealClock()
        self.seed = seed
        self.tool_failure_rate = tool_failure_rate
        self._lock = threading.RLock()
        self._warmup = warmup_seconds
        self._init_state()

    # ------------------------------------------------------------------ state
    def _init_state(self) -> None:
        self.rng = random.Random(self.seed)
        now = self.clock.now()
        self.services = {
            name: ServiceRuntime(name, b["version"], started_at=now - 86_400)
            for name, b in BASELINES.items()
        }
        self.faults: list[ActiveFault] = []
        self.resolved_faults: list[dict[str, Any]] = []
        self.logs: deque[LogEntry] = deque(maxlen=20_000)
        self.deployments: list[Deployment] = [
            Deployment(uuid.uuid4().hex[:8], s, b["version"], None, now - 86_400 * 2 - i * 3600,
                       "ci-bot", "routine release")
            for i, (s, b) in enumerate(BASELINES.items())
        ]
        self.cache_keys = 48_210
        self.cache_stale_ratio = 0.0
        self.noise: dict[str, dict[str, Any]] = {}
        self._last_tick = now - self._warmup
        self._advance()

    def reset(self) -> None:
        with self._lock:
            self._init_state()

    # ------------------------------------------------------------- simulation
    def _advance(self) -> None:
        now = self.clock.now()
        ticks = int(now - self._last_tick)
        if ticks <= 0:
            return
        if ticks > MAX_CATCHUP_TICKS:
            self._last_tick = now - MAX_CATCHUP_TICKS
            ticks = MAX_CATCHUP_TICKS
        for _ in range(ticks):
            self._last_tick += 1.0
            self._tick(self._last_tick)

    def _faults_for(self, service: str) -> list[ActiveFault]:
        return [f for f in self.faults if f.service == service]

    def _tick(self, t: float) -> None:
        rng = self.rng
        demand: dict[str, float] = {}
        partial: dict[str, dict[str, float]] = {}
        for name, svc in self.services.items():
            b = BASELINES[name]
            diurnal = 1 + 0.08 * math.sin(t / 900)
            m = {
                "rps": b["rps"] * diurnal * (1 + rng.gauss(0, 0.04)),
                "err": max(0.0, 0.3 + rng.gauss(0, 0.12)),
                "p95": b["p95"] * (1 + rng.gauss(0, 0.06)),
                "cpu": b["cpu"] + rng.gauss(0, 2.0),
                "mem": b["mem"] + rng.gauss(0, 1.0),
                "db": b["db"] * diurnal + rng.gauss(0, 1.5),
            }
            noise = self.noise.get(name, {})
            m["cpu"] += noise.get("cpu", 0.0)
            for f in self._faults_for(name):
                lvl = f.level(t)
                if lvl <= 0:
                    continue
                ft = f.type
                if ft == FaultType.DB_CONNECTION_EXHAUSTION:
                    m["db"] += 95 * lvl
                    m["err"] += 34 * lvl
                    m["p95"] += 2300 * lvl
                    m["cpu"] += 4 * lvl
                elif ft == FaultType.HIGH_CPU:
                    m["cpu"] = max(m["cpu"], 30 + 66 * lvl + rng.gauss(0, 1.5))
                    m["p95"] *= 1 + 3.2 * lvl
                    m["err"] += 3.5 * lvl
                elif ft == FaultType.MEMORY_EXHAUSTION:
                    m["mem"] = min(99.5, m["mem"] + 55 * lvl)
                    if m["mem"] > 95:
                        m["err"] += 14 * lvl
                    m["p95"] += 650 * lvl
                    m["cpu"] += 8 * lvl
                elif ft == FaultType.BAD_DEPLOYMENT:
                    if f.params.get("leak_connections"):
                        # The release leaks connections. A restart only resets the leak, which then refills.
                        leak = min(1.0, (t - max(f.started_at, svc.started_at)) / 12) * f.intensity
                        m["db"] += 95 * leak
                        m["err"] += 30 * leak
                        m["p95"] += 2100 * leak
                    else:
                        m["err"] += 27 * lvl
                        m["p95"] += 90 * lvl
                elif ft == FaultType.CACHE_INCONSISTENCY:
                    m["err"] += 2.2 * lvl
                elif ft == FaultType.INTERMITTENT_ERRORS:
                    if rng.random() < 0.4:
                        m["err"] += (12 + rng.random() * 14) * lvl
                    else:
                        m["err"] += 0.9 * lvl
                elif ft == FaultType.HIGH_LATENCY:
                    m["p95"] += 2600 * lvl
                    m["err"] += 3.0 * lvl
                    m["cpu"] -= 6 * lvl
            demand[name] = max(0.0, m["db"])
            partial[name] = m

        total = sum(demand.values())
        scale = min(1.0, DB_MAX_CONNECTIONS / total) if total else 1.0
        self.db_waiting = max(0.0, total - DB_MAX_CONNECTIONS)
        self.db_in_use = min(float(DB_MAX_CONNECTIONS), total)

        cache_fault = any(f.type == FaultType.CACHE_INCONSISTENCY for f in self.faults)
        if cache_fault:
            lvl = max(f.level(t) for f in self.faults if f.type == FaultType.CACHE_INCONSISTENCY)
            self.cache_stale_ratio = 0.38 * lvl
        else:
            self.cache_stale_ratio = max(0.0, 0.002 + rng.gauss(0, 0.001))

        for name, svc in self.services.items():
            m = partial[name]
            restarting = t < svc.restarting_until
            if restarting:
                m["rps"] *= 0.35
                m["err"] = max(m["err"], 4.0)
            err = min(100.0, max(0.0, m["err"]))
            p95 = max(20.0, m["p95"])
            cpu = min(100.0, max(1.0, m["cpu"]))
            mem = min(100.0, max(5.0, m["mem"]))
            status = "restarting" if restarting else _status(err, p95, cpu, mem)
            svc.history.append(Sample(t, round(m["rps"], 1), round(err, 2), round(p95, 1),
                                      round(cpu, 1), round(mem, 1), round(demand[name] * scale, 1), status))
            self._emit_logs(t, name, err, p95, cpu, mem)

    def _emit_logs(self, t: float, svc: str, err: float, p95: float, cpu: float, mem: float) -> None:
        rng = self.rng
        routes = BASELINES[svc]["routes"]
        version = self.services[svc].version

        def log(level: str, msg: str) -> None:
            self.logs.append(LogEntry(round(t + rng.random() * 0.9, 3), svc, level, msg))

        for _ in range(2):
            route = rng.choice(routes)
            path = route.replace("{id}", str(rng.randint(1000, 99999)))
            method, p = path.split(" ", 1)
            lat = max(8, int(rng.gauss(p95 * 0.55, p95 * 0.12)))
            if rng.random() * 100 < err:
                log("ERROR", f"{method} {p} 500 {lat}ms")
            else:
                log("INFO", f"{method} {p} {201 if method == 'POST' else 200} {lat}ms")

        noise = self.noise.get(svc, {})
        if noise.get("logs") and rng.random() < 0.15:
            log("WARN", "deprecated config key 'http.timeout_ms' used; please migrate to 'http.timeout'")

        for f in self._faults_for(svc):
            lvl = f.level(t)
            if lvl <= 0:
                continue
            r = rng.random()
            ft = f.type
            if ft == FaultType.DB_CONNECTION_EXHAUSTION:
                if r < 0.75 * lvl:
                    log("ERROR", "psycopg_pool.PoolTimeout: couldn't get a connection after 30.00 sec")
                if rng.random() < 0.3 * lvl:
                    log("WARN", f"connection pool saturated: in_use={int(self.db_in_use)}/{DB_MAX_CONNECTIONS} "
                                f"waiting={int(self.db_waiting)}")
            elif ft == FaultType.HIGH_CPU:
                if r < 0.45 * lvl:
                    log("WARN", f"event loop blocked for {int(500 + 600 * lvl * rng.random())}ms (worker saturated)")
                if rng.random() < 0.12 * lvl:
                    log("INFO", "background job report-export still running (cpu-bound), elapsed="
                                f"{int(t - f.started_at)}s")
                if rng.random() < 0.15 * lvl:
                    log("ERROR", "request timeout after 5000ms: POST /api/orders")
            elif ft == FaultType.MEMORY_EXHAUSTION:
                if r < 0.3 * lvl and mem > 80:
                    log("WARN", f"memory usage {int(mem)}% of limit, gc pause {int(200 + 600 * lvl)}ms")
                if mem > 95 and rng.random() < 0.2:
                    log("ERROR", f"OOMKilled: container {svc}-1 exceeded memory limit 2Gi, restarting")
            elif ft == FaultType.BAD_DEPLOYMENT and f.params.get("leak_connections"):
                leak = min(1.0, (t - max(f.started_at, self.services[svc].started_at)) / 12) * f.intensity
                if r < 0.75 * leak:
                    log("ERROR", "psycopg_pool.PoolTimeout: couldn't get a connection after 30.00 sec")
            elif ft == FaultType.BAD_DEPLOYMENT:
                if r < 0.7 * lvl:
                    log("ERROR", "TypeError: unsupported operand type(s) for +: 'NoneType' and 'Decimal' "
                                 f"at pricing/totals.py:88 [release {version}]")
            elif ft == FaultType.CACHE_INCONSISTENCY:
                if r < 0.5 * lvl:
                    log("WARN", f"cache version mismatch for key price:sku-{rng.randint(100, 999)}: "
                                "cached=v41 source=v42")
                if rng.random() < 0.18 * lvl:
                    log("ERROR", "order total checksum mismatch: cached price differs from database")
            elif ft == FaultType.INTERMITTENT_ERRORS:
                if r < 0.35 * lvl:
                    log("ERROR", "upstream connect error or disconnect/reset before headers. "
                                 f"reset reason: connection reset by peer (replica {svc}-2)")
            elif ft == FaultType.HIGH_LATENCY:
                if r < 0.5 * lvl:
                    log("WARN", f"slow upstream call to payments-gateway took {int(1800 + 1400 * lvl * rng.random())}ms")
                if rng.random() < 0.12 * lvl:
                    log("ERROR", "timeout calling payments-gateway after 3000ms")

    # ------------------------------------------------------------- controls
    def trigger(self, fault_type: FaultType | str, service: str | None = None,
                intensity: float = 1.0, params: dict[str, Any] | None = None) -> ActiveFault:
        with self._lock:
            self._advance()
            ft = FaultType(fault_type)
            service = service or FAULT_CATALOG[ft].default_service
            if service not in self.services:
                raise SimulatorError(f"unknown service '{service}'")
            if not 0.1 <= intensity <= 1.0:
                raise SimulatorError("intensity must be between 0.1 and 1.0")
            now = self.clock.now()
            params = dict(params or {})
            if ft == FaultType.BAD_DEPLOYMENT:
                self._deploy(service, "feat(pricing): new discount rules engine", "dev-alex", now)
            if params.get("noise_deploy"):
                target = params.get("noise_deploy_service", service)
                self._deploy(target, "chore: update README and CI config", "dev-sam", now - 240)
            if params.get("noise_cpu"):
                self.noise.setdefault(params.get("noise_cpu_service", service), {})["cpu"] = float(params["noise_cpu"])
            if params.get("noise_logs"):
                self.noise.setdefault(service, {})["logs"] = True
            fault = ActiveFault(uuid.uuid4().hex[:8], ft, service, now, intensity, params)
            self.faults.append(fault)
            return fault

    def _deploy(self, service: str, change: str, author: str, at: float) -> Deployment:
        svc = self.services[service]
        major, minor, patch = (int(x) for x in svc.version.split("."))
        new = f"{major}.{minor}.{patch + 1}"
        d = Deployment(uuid.uuid4().hex[:8], service, new, svc.version, at, author, change)
        self.deployments.append(d)
        svc.version = new
        return d

    def clear_faults(self) -> None:
        with self._lock:
            self.faults.clear()
            self.noise.clear()

    def maybe_fail(self, tool: str) -> None:
        """Simulate flaky telemetry so retries are exercised."""
        with self._lock:
            if self.tool_failure_rate and self.rng.random() < self.tool_failure_rate:
                raise TelemetryUnavailableError(f"telemetry backend unavailable while running {tool}")

    def _require_service(self, service: str) -> ServiceRuntime:
        if service not in self.services:
            raise SimulatorError(f"unknown service '{service}'. Known services: {', '.join(SERVICES)}")
        return self.services[service]

    # --------------------------------------------------------------- reads
    def _window(self, service: str, seconds: float) -> list[Sample]:
        svc = self._require_service(service)
        cutoff = self.clock.now() - seconds
        return [s for s in svc.history if s.ts >= cutoff]

    def service_health(self, service: str) -> dict[str, Any]:
        with self._lock:
            self._advance()
            svc = self._require_service(service)
            recent = self._window(service, 10) or list(svc.history)[-1:]
            err = _avg(recent, "error_rate")
            p95 = _avg(recent, "p95_ms")
            cpu = _avg(recent, "cpu")
            mem = _avg(recent, "mem")
            now = self.clock.now()
            status = "restarting" if now < svc.restarting_until else _status(err, p95, cpu, mem)
            replicas = []
            for i in range(1, 4):
                rstatus, detail = "healthy", "readiness 10/10"
                for f in self._faults_for(service):
                    lvl = f.level(now)
                    if f.type == FaultType.INTERMITTENT_ERRORS and i == 2 and lvl > 0.3:
                        rstatus, detail = "unhealthy", "failing readiness 4/10, connection resets"
                    if f.type == FaultType.MEMORY_EXHAUSTION and i == 1 and mem > 92:
                        rstatus, detail = "degraded", "restarted 3 times in 10m (OOMKilled)"
                if now < svc.restarting_until:
                    rstatus, detail = "restarting", "rolling restart in progress"
                replicas.append({"name": f"{service}-{i}", "status": rstatus, "detail": detail})
            return {
                "service": service, "status": status, "version": svc.version,
                "uptime_seconds": int(now - svc.started_at),
                "error_rate_pct": round(err, 2), "p95_latency_ms": round(p95, 1),
                "replicas": replicas, "dependencies": {"database": DATABASE, "cache": CACHE,
                                                       **({"external": "payments-gateway"} if service == "payments-api" else {})},
            }

    def api_metrics(self, service: str, window_seconds: int = 300) -> dict[str, Any]:
        with self._lock:
            self._advance()
            samples = self._window(service, window_seconds)
            if not samples:
                raise SimulatorError("no samples in window")
            first = samples[: max(1, len(samples) // 4)]
            last = samples[-max(1, len(samples) // 6):]
            return {
                "service": service, "window_seconds": window_seconds, "samples": len(samples),
                "requests_per_second": round(_avg(samples, "rps"), 1),
                "error_rate_pct": {"avg": round(_avg(samples, "error_rate"), 2),
                                   "current": round(_avg(last, "error_rate"), 2),
                                   "start_of_window": round(_avg(first, "error_rate"), 2),
                                   "max": round(max(s.error_rate for s in samples), 2)},
                "p95_latency_ms": {"avg": round(_avg(samples, "p95_ms"), 1),
                                   "current": round(_avg(last, "p95_ms"), 1),
                                   "start_of_window": round(_avg(first, "p95_ms"), 1),
                                   "baseline": BASELINES[service]["p95"]},
                "series": [{"ts": s.ts, "error_rate": s.error_rate, "p95_ms": s.p95_ms, "rps": s.rps}
                           for s in samples[-60:]],
            }

    def cpu_usage(self, service: str) -> dict[str, Any]:
        with self._lock:
            self._advance()
            recent = self._window(service, 30)
            longer = self._window(service, 300)
            return {"service": service, "cpu_pct_current": round(_avg(recent, "cpu"), 1),
                    "cpu_pct_avg_5m": round(_avg(longer, "cpu"), 1),
                    "cpu_pct_max_5m": round(max((s.cpu for s in longer), default=0), 1),
                    "limit_cores": 2, "throttled": _avg(recent, "cpu") > 90}

    def memory_usage(self, service: str) -> dict[str, Any]:
        with self._lock:
            self._advance()
            recent = self._window(service, 30)
            longer = self._window(service, 300)
            slope = 0.0
            if len(longer) > 10:
                slope = (_avg(longer[-10:], "mem") - _avg(longer[:10], "mem")) / max(1, (len(longer) / 60))
            oom = sum(1 for e in self.logs if e.service == service and "OOMKilled" in e.message
                      and e.ts >= self.clock.now() - 600)
            return {"service": service, "memory_pct_current": round(_avg(recent, "mem"), 1),
                    "memory_pct_avg_5m": round(_avg(longer, "mem"), 1),
                    "trend_pct_per_minute": round(slope, 2), "limit": "2Gi", "oom_kills_10m": oom}

    def database_status(self, database: str = DATABASE) -> dict[str, Any]:
        with self._lock:
            self._advance()
            if database != DATABASE:
                raise SimulatorError(f"unknown database '{database}'. Known: {DATABASE}")
            by_service = {name: svc.history[-1].db_conns for name, svc in self.services.items() if svc.history}
            timeouts = sum(1 for e in self.logs if "PoolTimeout" in e.message and e.ts >= self.clock.now() - 300)
            in_use = int(self.db_in_use)
            return {"database": DATABASE, "status": "saturated" if in_use >= DB_MAX_CONNECTIONS * 0.95 else "ok",
                    "max_connections": DB_MAX_CONNECTIONS, "connections_in_use": in_use,
                    "connections_idle": DB_MAX_CONNECTIONS - in_use, "clients_waiting": int(self.db_waiting),
                    "connections_by_service": {k: int(v) for k, v in by_service.items()},
                    "pool_timeouts_5m": timeouts,
                    "avg_query_ms": round(4.2 + (40 if in_use >= 95 else 0) + self.rng.random(), 1),
                    "replication_lag_ms": int(12 + self.rng.random() * 6)}

    def recent_deployments(self, service: str | None = None, hours: float = 24) -> dict[str, Any]:
        with self._lock:
            self._advance()
            now = self.clock.now()
            items = [d for d in self.deployments
                     if (service is None or d.service == service) and d.deployed_at >= now - hours * 3600]
            items.sort(key=lambda d: d.deployed_at, reverse=True)
            return {"service": service, "hours": hours, "count": len(items),
                    "deployments": [{**asdict(d), "minutes_ago": round((now - d.deployed_at) / 60, 1)}
                                    for d in items]}

    def get_logs(self, service: str, level: str | None = None, since_seconds: int = 300,
                 limit: int = 50, contains: str | None = None) -> dict[str, Any]:
        with self._lock:
            self._advance()
            self._require_service(service)
            cutoff = self.clock.now() - since_seconds
            lv = level.upper() if level else None
            matched = [e for e in self.logs if e.service == service and e.ts >= cutoff
                       and (lv is None or e.level == lv) and (contains is None or contains in e.message)]
            levels = Counter(e.level for e in matched)
            return {"service": service, "since_seconds": since_seconds, "total_matched": len(matched),
                    "by_level": dict(levels),
                    "entries": [asdict(e) for e in matched[-limit:]]}

    def error_logs(self, service: str, since_seconds: int = 600, limit: int = 20) -> dict[str, Any]:
        with self._lock:
            data = self.get_logs(service, None, since_seconds, limit=10_000)
            errors = [e for e in data["entries"] if e["level"] in ("ERROR", "WARN")]
            sigs = Counter(_signature(e["message"]) for e in errors if e["level"] == "ERROR")
            warn = Counter(_signature(e["message"]) for e in errors if e["level"] == "WARN")
            total_err = sum(sigs.values())
            return {"service": service, "since_seconds": since_seconds, "error_count": total_err,
                    "warning_count": sum(warn.values()),
                    "top_error_signatures": [{"signature": s, "count": c,
                                              "share_pct": round(100 * c / total_err, 1) if total_err else 0}
                                             for s, c in sigs.most_common(5)],
                    "top_warning_signatures": [{"signature": s, "count": c} for s, c in warn.most_common(3)],
                    "sample": [e for e in errors if e["level"] == "ERROR"][-limit:]}

    # ---------------------------------------------------------- remediation
    def _resolve(self, service: str, tool: str) -> int:
        fixed = [f for f in self.faults if f.service == service and tool in f.info.fixed_by]
        if tool == "clear_application_cache":
            fixed = [f for f in self.faults if tool in f.info.fixed_by]
        for f in fixed:
            self.faults.remove(f)
            self.resolved_faults.append({"fault_id": f.id, "type": f.type.value, "service": f.service,
                                         "resolved_by": tool, "at": self.clock.now()})
        return len(fixed)

    def restart_service(self, service: str) -> dict[str, Any]:
        with self._lock:
            self._advance()
            svc = self._require_service(service)
            now = self.clock.now()
            released = int(svc.history[-1].db_conns) if svc.history else 0
            prev_uptime = int(now - svc.started_at)
            svc.restarting_until = now + 5
            svc.started_at = now
            svc.restarts += 1
            self.noise.pop(service, None)
            self._resolve(service, "restart_service")
            self.logs.append(LogEntry(now, service, "INFO", "rolling restart initiated by sentinel (3 replicas)"))
            return {"service": service, "action": "rolling_restart", "replicas_restarted": 3,
                    "previous_uptime_seconds": prev_uptime, "db_connections_released": released,
                    "estimated_ready_in_seconds": 5}

    def rollback_deployment(self, service: str) -> dict[str, Any]:
        with self._lock:
            self._advance()
            svc = self._require_service(service)
            last = next((d for d in sorted(self.deployments, key=lambda d: d.deployed_at, reverse=True)
                         if d.service == service), None)
            if not last or not last.previous_version:
                raise SimulatorError(f"no previous version to roll back to for {service}")
            now = self.clock.now()
            rb = Deployment(uuid.uuid4().hex[:8], service, last.previous_version, svc.version, now,
                            "sentinel", f"rollback of {last.version}", kind="rollback")
            self.deployments.append(rb)
            from_v = svc.version
            svc.version = last.previous_version
            svc.restarting_until = now + 4
            # A rollback fixes a bad deployment only if the rolled-back release is the faulty one.
            for f in list(self.faults):
                if f.service == service and f.type == FaultType.BAD_DEPLOYMENT:
                    self.faults.remove(f)
                    self.resolved_faults.append({"fault_id": f.id, "type": f.type.value, "service": service,
                                                 "resolved_by": "rollback_deployment", "at": now})
            return {"service": service, "action": "rollback", "from_version": from_v,
                    "to_version": svc.version, "estimated_ready_in_seconds": 4}

    def clear_cache(self, service: str) -> dict[str, Any]:
        with self._lock:
            self._advance()
            self._require_service(service)
            evicted = int(self.cache_keys * 0.31)
            self._resolve(service, "clear_application_cache")
            self.cache_stale_ratio = 0.0
            self.logs.append(LogEntry(self.clock.now(), service, "INFO", f"cache namespace {service}:* flushed"))
            return {"service": service, "cache": CACHE, "namespace": f"{service}:*", "keys_evicted": evicted,
                    "warmup_expected_seconds": 30}

    # -------------------------------------------------------------- snapshot
    def snapshot(self, history_seconds: int = 300) -> dict[str, Any]:
        """State for the simulator dashboard (includes ground truth; never given to the agent)."""
        with self._lock:
            self._advance()
            now = self.clock.now()
            services = {}
            for name in self.services:
                h = self.service_health(name)
                samples = self._window(name, history_seconds)
                services[name] = {**h, "cpu_pct": samples[-1].cpu if samples else 0,
                                  "memory_pct": samples[-1].mem if samples else 0,
                                  "rps": samples[-1].rps if samples else 0,
                                  "series": [asdict(s) for s in samples[::2]]}
            return {"now": now, "services": services,
                    "database": {"connections_in_use": int(self.db_in_use), "max": DB_MAX_CONNECTIONS,
                                 "waiting": int(self.db_waiting)},
                    "cache": {"stale_ratio": round(self.cache_stale_ratio, 3), "keys": self.cache_keys},
                    "active_faults": [{"id": f.id, "type": f.type.value, "label": f.info.label,
                                       "service": f.service, "intensity": f.intensity,
                                       "started_seconds_ago": round(now - f.started_at, 1)} for f in self.faults],
                    "resolved_faults": self.resolved_faults[-10:]}

    def ground_truth(self) -> list[dict[str, Any]]:
        with self._lock:
            return [{"type": f.type.value, "service": f.service, "root_cause": f.info.root_cause}
                    for f in self.faults]


def _avg(samples: list[Sample], attr: str) -> float:
    return sum(getattr(s, attr) for s in samples) / len(samples) if samples else 0.0


def _status(err: float, p95: float, cpu: float, mem: float) -> str:
    if err >= 20 or p95 >= 2000 or mem >= 97:
        return "unhealthy"
    if err >= 2 or p95 >= 500 or cpu >= 85 or mem >= 90:
        return "degraded"
    return "healthy"


_NUM = re.compile(r"\d+")


def _signature(msg: str) -> str:
    return _NUM.sub("N", msg)[:140]
