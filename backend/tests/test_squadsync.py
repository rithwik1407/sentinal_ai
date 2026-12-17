"""The SquadSync target against a fake SquadSync world (API, ops, web app, Render and Vercel APIs)
served through httpx.MockTransport. No real network calls."""

from __future__ import annotations

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.state import Phase
from app.config import Settings
from app.container import build_container
from app.main import create_app
from app.simulator.clock import VirtualClock
from tests.conftest import fast_config

API = "https://squadsync-api.example.onrender.com"
WEB = "https://squadsync.example.vercel.app"


class World:
    """A tiny SquadSync deployment whose failures the tests switch on and off."""

    def __init__(self) -> None:
        self.api_up = True
        self.db = "up"
        self.asleep_once = False
        self.problems: list[dict] = []
        self.site_ok = True
        self.proxy_ok = True
        self.deploys = [
            {"id": "dep-3", "status": "live", "commit": {"id": "ccc3333", "message": "Add chat"},
             "createdAt": "2026-12-17T09:00:00Z", "finishedAt": "2026-12-17T09:04:00Z"},
            {"id": "dep-2", "status": "deactivated", "commit": {"id": "bbb2222", "message": "Fix alerts"},
             "createdAt": "2026-12-16T09:00:00Z", "finishedAt": "2026-12-16T09:04:00Z"},
        ]
        self.vercel = [
            {"uid": "dpl_2", "state": "READY", "created": 1_766_000_000_000, "meta": {"githubCommitSha": "fff2", "githubCommitMessage": "UI"}},
            {"uid": "dpl_1", "state": "READY", "created": 1_765_000_000_000, "meta": {"githubCommitSha": "eee1", "githubCommitMessage": "old"}},
        ]
        self.logs: list[dict] = []
        self.calls: list[str] = []
        self.fix_on: dict[str, callable] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        path = request.url.path
        self.calls.append(f"{request.method} {request.url.host}{path}")
        if request.url.host.endswith("onrender.com"):
            if path in ("/api/health", "/api/ping") and self.asleep_once:
                self.asleep_once = False
                raise httpx.ReadTimeout("asleep", request=request)
            if not self.api_up:
                raise httpx.ConnectError("connection refused", request=request)
            if path == "/api/health":
                return httpx.Response(200, json={"ok": True, "db": self.db})
            if path == "/api/ping":
                return httpx.Response(200, text="pong")
            if path.startswith("/api/ops"):
                if request.headers.get("x-ops-key") != "ops-secret":
                    return httpx.Response(401, json={"error": "Wrong key"})
                if path == "/api/ops/health":
                    return httpx.Response(200, json={"healthy": not self.problems, "problems": self.problems,
                                                     "queue": {"waiting": 0, "delayed": 2, "failed": 0},
                                                     "redis": {"ok": True, "latencyMs": 4}, "errors": {"recent": []}})
                if path == "/api/ops/telegram-webhook":
                    self.problems = [p for p in self.problems if not p["code"].startswith("telegram")]
                    return httpx.Response(200, json={"ok": True, "webhookSet": True})
                if path == "/api/ops/retry-failed":
                    self.problems = [p for p in self.problems if p["code"] != "alerts_failing"]
                    return httpx.Response(200, json={"ok": True, "retried": 2})
        if request.url.host.endswith("vercel.app"):
            if path == "/":
                return httpx.Response(200 if self.site_ok else 500, text='<div id="root"></div>' if self.site_ok else "error")
            if path == "/api/ping":
                return httpx.Response(200, text="pong") if self.proxy_ok else httpx.Response(502, text="bad gateway")
        if request.url.host == "api.render.com":
            assert request.headers["authorization"] == "Bearer rnd_test"
            if path == "/v1/services/srv-test":
                return httpx.Response(200, json={"id": "srv-test", "name": "squadsync-api", "ownerId": "tea-1",
                                                 "suspended": "not_suspended",
                                                 "serviceDetails": {"plan": "free", "region": "singapore"}})
            if path == "/v1/services/srv-test/deploys" and request.method == "GET":
                return httpx.Response(200, json=[{"deploy": d, "cursor": d["id"]} for d in self.deploys])
            if path == "/v1/logs":
                return httpx.Response(200, json={"hasMore": False, "logs": self.logs})
            if path.startswith("/v1/metrics/"):
                return httpx.Response(200, json=[{"values": [{"timestamp": "x", "value": 200 * 1024 * 1024}]}])
            if path == "/v1/services/srv-test/restart":
                self._apply("restart")
                return httpx.Response(200)
            if path == "/v1/services/srv-test/rollback":
                body = json.loads(request.content)
                assert body == {"deployId": "dep-2"}
                self._apply("rollback")
                return httpx.Response(201, json={"id": "dep-4"})
            if path == "/v1/services/srv-test/deploys":
                return httpx.Response(201, json={"id": "dep-5"})
        if request.url.host == "api.vercel.com":
            if path == "/v6/deployments":
                return httpx.Response(200, json={"deployments": self.vercel})
            if "/rollback/" in path:
                assert path.endswith("/dpl_1")
                self._apply("vercel_rollback")
                return httpx.Response(201)
        return httpx.Response(404, text=f"no route {url}")

    def _apply(self, action: str) -> None:
        fn = self.fix_on.get(action)
        if fn:
            fn()


def settings(**over) -> Settings:
    base = dict(gemini_api_key=None, sentinel_target="squadsync", squadsync_api_url=API, squadsync_web_url=WEB,
                squadsync_ops_key="ops-secret", render_api_key="rnd_test", render_service_id="srv-test",
                vercel_token="vtok", vercel_project_id="prj_test", squadsync_cold_start_timeout_seconds=20)
    base.update(over)
    return Settings(**base)


@pytest.fixture
def world():
    return World()


def make(world: World, tmp_path, **over):
    clock = VirtualClock(start=time.time())
    s = settings(**over)
    c = build_container(s, database_url=f"sqlite:///{tmp_path}/s.db", clock=clock, migrate=True,
                        target="squadsync", transport=httpx.MockTransport(world.handler),
                        runtime_config=fast_config(), persist_config=False)
    return c


def run(c, title: str, service: str = "squadsync-api"):
    row = c.incidents.create(title=title, service=service, description="", severity="SEV-2", source="test",
                             investigate=False)
    c.runtime.start(row.id)
    return c.repo.load_state(row.id)


def approve_and_resume(c, state):
    c.approvals.decide(state.pending_approval_id, True, "tester", None)
    c.runtime.resume(state.incident_id)
    return c.repo.load_state(state.incident_id)


# ----------------------------------------------------------------------- monitor
def test_monitor_quiet_when_everything_is_healthy(world, tmp_path):
    c = make(world, tmp_path)
    assert c.target.monitor.evaluate(force_deep=True) == []
    comps = c.target.status()["components"]
    assert comps["api"]["ok"] and comps["web"]["ok"] and comps["ops"]["ok"] and comps["render"]["ok"]


def test_cold_start_is_not_an_incident(world, tmp_path):
    c = make(world, tmp_path)
    world.asleep_once = True
    assert c.target.monitor.evaluate() == []
    assert c.target.status()["components"]["api"]["cold_start"] is True


def test_monitor_alerts_on_real_failures(world, tmp_path):
    c = make(world, tmp_path)
    world.api_up = False
    alerts = c.target.monitor.evaluate()
    assert [a.title for a in alerts][0] == "SquadSync API is down"
    world.api_up, world.db = True, "down"
    assert "MongoDB disconnected" in c.target.monitor.evaluate()[0].title
    world.db = "up"
    world.problems = [{"code": "worker_stopped", "severity": "critical", "message": "The alert worker inside the API is not running"}]
    alerts = c.target.monitor.evaluate(force_deep=True)
    assert alerts[0].severity == "SEV-1" and "alert worker" in alerts[0].title
    world.problems = []
    world.proxy_ok = False
    assert c.target.monitor.evaluate()[0].title == "SquadSync web app cannot reach the API"


def test_failed_deploy_alerts_once(world, tmp_path):
    c = make(world, tmp_path)
    world.deploys.insert(0, {"id": "dep-9", "status": "build_failed", "commit": {"id": "ddd9", "message": "oops"},
                             "createdAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    first = c.target.monitor.evaluate(force_deep=True)
    assert any("failed (build_failed)" in a.title for a in first)
    assert not any("build_failed" in a.title for a in c.target.monitor.evaluate(force_deep=True))


def test_cooldown_stops_repeat_incidents(world, tmp_path):
    c = make(world, tmp_path)
    world.api_up = False
    alert = c.target.monitor.evaluate()[0]
    assert c.target.should_open(alert) is True
    assert c.target.should_open(alert) is False


# ----------------------------------------------------------------------- agent
def test_missing_telegram_webhook_is_fixed_automatically(world, tmp_path):
    c = make(world, tmp_path)
    world.problems = [{"code": "telegram_webhook_missing", "severity": "warning", "message": "The Telegram bot has no webhook"}]
    st = run(c, "SquadSync: Telegram webhook missing")
    assert st.root_cause == "telegram_webhook"
    assert st.phase == Phase.RESOLVED, st.notes
    assert st.attempted_remediations[0]["tool"] == "reregister_telegram_webhook"
    assert st.attempted_remediations[0]["approved_by"] == "sentinel (low risk)"
    assert "POST squadsync-api.example.onrender.com/api/ops/telegram-webhook" in world.calls


def test_stopped_worker_waits_for_approval_then_restarts(world, tmp_path):
    c = make(world, tmp_path)
    world.problems = [{"code": "worker_stopped", "severity": "critical", "message": "The alert worker inside the API is not running"}]
    world.fix_on["restart"] = lambda: world.problems.clear()
    st = run(c, "worker stopped")
    assert st.phase == Phase.AWAITING_APPROVAL
    assert st.root_cause == "worker_stopped"
    approval = c.repo.get_approval(st.pending_approval_id)
    assert approval.tool == "restart_render_service" and approval.risk == "high"
    st = approve_and_resume(c, st)
    assert st.phase == Phase.RESOLVED
    assert st.verification["passed"] and st.verification["criteria"]["check"] == "check_squadsync_ops"


def test_crash_after_deploy_rolls_back(world, tmp_path):
    c = make(world, tmp_path)
    world.api_up = False
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
    world.deploys[0]["finishedAt"] = now
    world.logs = [{"message": "Error: Cannot find module './routes/chat.js'", "timestamp": now,
                   "labels": [{"name": "level", "value": "error"}]}]
    world.fix_on["rollback"] = lambda: setattr(world, "api_up", True)
    st = run(c, "SquadSync API is down")
    assert st.root_cause == "bad_deploy", st.hypotheses
    assert c.repo.get_approval(st.pending_approval_id).tool == "rollback_render_deploy"
    st = approve_and_resume(c, st)
    assert st.phase == Phase.RESOLVED
    assert st.attempted_remediations[0]["result"]["to_commit"] == "bbb2222"


def test_expired_credentials_are_escalated_with_advice(world, tmp_path):
    c = make(world, tmp_path)
    world.problems = [{"code": "alerts_failing", "severity": "warning", "message": "2 alert job(s) failed in the last hour",
                       "detail": [{"id": "m1", "reason": "Telegram sendMessage: Unauthorized"}]}]
    st = run(c, "alerts failing")
    assert st.root_cause == "alerts_failing_credentials"
    assert st.phase == Phase.ESCALATED
    assert "Renew the token" in st.summary


def test_temporary_alert_failures_are_retried(world, tmp_path):
    c = make(world, tmp_path)
    world.problems = [{"code": "alerts_failing", "severity": "warning", "message": "2 alert job(s) failed",
                       "detail": [{"id": "m1", "reason": "Could not reach api.telegram.org: fetch failed (ECONNRESET)"}]}]
    st = run(c, "alerts failing")
    assert st.root_cause == "alerts_failing_transient"
    st = approve_and_resume(c, st)
    assert st.phase == Phase.RESOLVED


def test_broken_web_release_rolls_back_on_vercel(world, tmp_path):
    c = make(world, tmp_path)
    world.site_ok = False
    world.fix_on["vercel_rollback"] = lambda: setattr(world, "site_ok", True)
    st = run(c, "SquadSync web app is down", service="squadsync-web")
    assert st.root_cause == "frontend_down"
    st = approve_and_resume(c, st)
    assert st.phase == Phase.RESOLVED
    assert st.attempted_remediations[0]["tool"] == "rollback_vercel_deployment"


def test_without_render_key_it_escalates_instead_of_guessing(world, tmp_path):
    c = make(world, tmp_path, render_api_key=None, render_service_id=None)
    assert c.registry.get("restart_render_service").enabled is False
    assert "RENDER_API_KEY" in c.registry.get("restart_render_service").unavailable_reason
    world.problems = [{"code": "worker_stopped", "severity": "critical", "message": "worker stopped"}]
    st = run(c, "worker stopped")
    assert st.phase == Phase.ESCALATED
    assert "not connected" in st.summary


def test_model_sees_squadsync_causes_and_services(world, tmp_path):
    from app.agent.planner import LLMPlanner

    c = make(world, tmp_path)
    planner = LLMPlanner(type("P", (), {"name": "fake", "model": "m"})(), c.registry, c.target.root_causes,
                         c.target.services, c.target.system_context)
    decl = planner._conclude_declaration()["parameters"]["properties"]
    assert "telegram_webhook" in decl["hypotheses"]["items"]["properties"]["cause"]["enum"]
    assert decl["remediation_plan"]["items"]["properties"]["service"]["enum"] == ["squadsync-api", "squadsync-web"]
    assert "Render's FREE plan" in planner.system


def test_api_reports_target_and_hides_secrets(world, tmp_path):
    c = make(world, tmp_path)
    app = create_app(settings(), container=c, start_background=False)
    with TestClient(app) as client:
        t = client.get("/api/target").json()
        assert t["name"] == "squadsync" and t["integrations"]["render"]["connected"] is True
        body = json.dumps(t) + json.dumps(client.get("/api/settings").json())
        for secret in ("ops-secret", "rnd_test", "vtok"):
            assert secret not in body
        assert client.post("/api/simulator/trigger", json={"fault_type": "high_cpu"}).status_code == 409
        r = client.post("/api/incidents", json={"title": "manual check", "service": "orders-api"})
        assert r.status_code == 422
        checked = client.post("/api/target/check").json()
        assert checked["components"]["api"]["ok"] is True


def test_simulated_history_is_removed_once(world, tmp_path):
    from app.main import clear_simulated_history

    c = make(world, tmp_path)
    c.repo.create_incident(title="old demo", service="orders-api")
    c.repo.create_incident(title="real", service="squadsync-api")
    clear_simulated_history(c)
    assert [r.title for r in c.repo.list()] == ["real"]
    c.repo.create_incident(title="later demo", service="orders-api")
    clear_simulated_history(c)  # only the first start clears
    assert len(c.repo.list()) == 2


def test_low_risk_auto_approval_can_be_switched_off(world, tmp_path):
    c = make(world, tmp_path)
    app = create_app(settings(), container=c, start_background=False)
    with TestClient(app) as client:
        r = client.put("/api/settings", json={"auto_approve_low_risk": False})
        assert r.status_code == 200 and r.json()["config"]["auto_approve_low_risk"] is False
    world.problems = [{"code": "telegram_webhook_missing", "severity": "warning", "message": "no webhook"}]
    st = run(c, "webhook missing")
    assert st.phase == Phase.AWAITING_APPROVAL
