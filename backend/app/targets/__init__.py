"""Targets: the system Sentinel watches and repairs.

* `simulator`: the built-in simulated microservices (tests, the benchmark and demos).
* `squadsync`: the real SquadSync deployment (Render API + Vercel web app).

A target supplies the tool registry, the offline playbook, alert detection and how recovery is verified.
The agent runtime, approvals, executor, API and dashboard are the same for every target.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.agent.planner import Planner, RuleBasedPlanner
from app.agent.state import IncidentState
from app.agent.verification import MAX_ERROR_RATE_PCT, MAX_P95_MS
from app.config import Settings
from app.incidents.detection import Alert
from app.incidents.detection import evaluate as evaluate_simulator
from app.simulator.environment import SERVICES as SIM_SERVICES
from app.simulator.faults import ROOT_CAUSES
from app.targets.squadsync import causes as sq_causes
from app.targets.squadsync import playbook as sq_playbook
from app.tools import build_registry as build_sim_registry
from app.tools.registry import ToolRegistry


@dataclass
class VerifySpec:
    tool: str
    args: dict[str, Any]
    passed: Callable[[dict[str, Any]], tuple[bool, dict[str, Any]]]
    criteria: dict[str, Any]
    settle_seconds: float
    interval_seconds: float
    required: int
    max_polls: int


@dataclass
class Target:
    name: str
    label: str
    services: list[str]
    root_causes: dict[str, str]
    registry: ToolRegistry
    system_context: str = ""
    extras: dict[str, Any] = field(default_factory=dict)

    def playbook(self) -> Planner:
        raise NotImplementedError

    def evaluate(self) -> list[Alert]:
        return []

    def should_open(self, alert: Alert) -> bool:
        return True

    def verification(self, state: IncidentState, tool: str, cfg) -> VerifySpec:
        raise NotImplementedError

    def status(self) -> dict[str, Any]:
        return {}


class SimulatorTarget(Target):
    def __init__(self, simulator) -> None:
        super().__init__("simulator", "Simulated microservices", list(SIM_SERVICES), dict(ROOT_CAUSES),
                         build_sim_registry())
        self.simulator = simulator

    def playbook(self) -> Planner:
        return RuleBasedPlanner()

    def evaluate(self) -> list[Alert]:
        return evaluate_simulator(self.simulator)

    def verification(self, state: IncidentState, tool: str, cfg) -> VerifySpec:
        def passed(r: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            ok = r["status"] == "healthy" and r["error_rate_pct"] < MAX_ERROR_RATE_PCT and r["p95_latency_ms"] < MAX_P95_MS
            return ok, {"status": r["status"], "error_rate_pct": r["error_rate_pct"], "p95_latency_ms": r["p95_latency_ms"]}
        return VerifySpec("get_service_health", {"service": state.service}, passed,
                          {"status": "healthy", "max_error_rate_pct": MAX_ERROR_RATE_PCT, "max_p95_ms": MAX_P95_MS},
                          cfg.verification_settle_seconds, cfg.verification_interval_seconds,
                          cfg.verification_checks, cfg.verification_checks + 6)


SQUADSYNC_CONTEXT = """System: SquadSync, a BGMI team app (PWA) used by the user's squad.
- squadsync-api: Node/Express API on Render's FREE plan (sleeps after ~15 min idle; a cold start takes 30-60 s).
  It also runs the BullMQ worker that sends match alerts (Telegram, WhatsApp, Firebase push), a catch-up loop and the
  nightly summary. Data: MongoDB Atlas. Queue: Upstash Redis (free plan has a request limit).
- squadsync-web: React PWA on Vercel; it proxies /api/* to the Render API.
Prefer the least disruptive fix: wake < re-register webhook < retry failed alerts < restart < rollback.
Wrong or expired credentials, quotas and code bugs cannot be fixed by restarting: escalate with the exact reason."""

SETTLE = {  # seconds to wait after each fix before checking
    "wake_squadsync_api": 2, "reregister_telegram_webhook": 5, "retry_failed_alerts": 20,
    "restart_render_service": 60, "rollback_render_deploy": 150, "redeploy_render_service": 240,
    "rollback_vercel_deployment": 15,
}


class SquadSyncTarget(Target):
    def __init__(self, settings: Settings, transport=None) -> None:
        from app.targets.squadsync.clients import SquadSyncClients
        from app.targets.squadsync.config import SquadSyncConfig
        from app.targets.squadsync.monitor import SquadSyncMonitor
        from app.targets.squadsync.tools import build_registry

        self.cfg = SquadSyncConfig.from_settings(settings)
        self.clients = SquadSyncClients(self.cfg, transport=transport)
        self.monitor = SquadSyncMonitor(self.clients)
        super().__init__("squadsync", "SquadSync (Render + Vercel)", list(sq_causes.SERVICES), dict(sq_causes.CAUSES),
                         build_registry(self.clients), SQUADSYNC_CONTEXT)

    def playbook(self) -> Planner:
        return sq_playbook.SquadSyncPlaybook({t.name for t in self.registry.all() if t.enabled})

    def evaluate(self) -> list[Alert]:
        return self.monitor.evaluate()

    def should_open(self, alert: Alert) -> bool:
        return self.monitor.should_open(alert)

    def verification(self, state: IncidentState, tool: str, cfg) -> VerifySpec:
        web = state.service == sq_causes.WEB
        cause = state.root_cause or ""
        if web and self.registry.has("check_squadsync_web") and self.registry.get("check_squadsync_web").enabled:
            check = "check_squadsync_web"
        elif cause not in ("api_asleep", "api_down", "bad_deploy", "slow_api", "database_down") \
                and self.registry.get("check_squadsync_ops").enabled:
            check = "check_squadsync_ops"
        else:
            check = "check_squadsync_api"

        def passed(r: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            if check == "check_squadsync_api":
                ok = bool(r.get("healthy"))
                return ok, {"status": "healthy" if ok else ("down" if not r.get("reachable") else f"db {r.get('db')}"),
                            "latency_ms": r.get("latency_ms"), "error": r.get("error")}
            if check == "check_squadsync_web":
                return bool(r.get("healthy")), {"status": "healthy" if r.get("healthy") else "failing",
                                                "site": r["site"]["ok"], "api_proxy": r["api_proxy"]["ok"]}
            probs = [p.get("code") for p in r.get("problems", [])]
            return not probs, {"status": "healthy" if not probs else ", ".join(probs)}

        return VerifySpec(check, {}, passed, {"check": check, "healthy": True},
                          SETTLE.get(tool, 20), 20.0, max(2, cfg.verification_checks), max(2, cfg.verification_checks) + 12)

    def status(self) -> dict[str, Any]:
        return {"integrations": self.cfg.integrations(), "check_interval_seconds": self.cfg.check_interval,
                "deep_check_interval_seconds": self.cfg.deep_check_interval, **self.monitor.snapshot}


def resolve_target_name(settings: Settings) -> str:
    want = (settings.sentinel_target or "auto").strip().lower()
    if want == "auto":
        return "squadsync" if settings.squadsync_api_url else "simulator"
    return want if want in ("simulator", "squadsync") else "simulator"


def build_target(settings: Settings, simulator, name: str | None = None, transport=None) -> Target:
    name = name or resolve_target_name(settings)
    if name == "squadsync":
        if not settings.squadsync_api_url:
            raise ValueError("SENTINEL_TARGET=squadsync needs SQUADSYNC_API_URL in backend/.env")
        return SquadSyncTarget(settings, transport=transport)
    return SimulatorTarget(simulator)


ALL_CAUSES: dict[str, str] = {**ROOT_CAUSES, **sq_causes.CAUSES}


def describe_cause(cause: str, fallback: str = "") -> str:
    return ALL_CAUSES.get(cause, fallback or cause)
