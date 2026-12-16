"""HTTP API tests (FastAPI TestClient against an in-memory container)."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.incidents.detection import AlertMonitor
from app.main import create_app
from tests.conftest import fast_config, wait_for


@pytest.fixture
def client(make_container):
    def factory(settings: Settings | None = None, **kw):
        settings = settings or Settings(gemini_api_key=None, rate_limit_per_minute=1000)
        c = make_container(settings=settings, **kw)
        app = create_app(settings, container=c, start_background=False)
        tc = TestClient(app)
        tc.__enter__()
        tc.container = c
        return tc
    return factory


def incident_until(tc, iid, *statuses, timeout=20):
    ok = wait_for(lambda: tc.get(f"/api/incidents/{iid}").json()["status"] in statuses and
                  not tc.container.worker.is_running(iid), timeout)
    assert ok, tc.get(f"/api/incidents/{iid}").json()["status"]
    return tc.get(f"/api/incidents/{iid}").json()


def test_health_and_openapi(client):
    tc = client()
    assert tc.get("/health").json() == {"status": "ok"}
    paths = tc.get("/openapi.json").json()["paths"]
    for p in ["/api/incidents", "/api/incidents/{incident_id}", "/api/incidents/{incident_id}/investigate",
              "/api/incidents/{incident_id}/execution", "/api/incidents/{incident_id}/timeline", "/api/approvals",
              "/api/approvals/{approval_id}/approve", "/api/approvals/{approval_id}/reject", "/api/tools",
              "/api/metrics", "/api/simulator/trigger", "/api/simulator/reset", "/api/reports/{incident_id}"]:
        assert p in paths


def test_full_incident_flow_over_http(client):
    tc = client()
    r = tc.post("/api/simulator/trigger", json={"fault_type": "db_connection_exhaustion"})
    assert r.status_code == 201 and r.json()["service"] == "orders-api"
    tc.container.clock.advance(40)
    r = tc.post("/api/incidents", json={"title": "orders failing", "service": "orders-api", "severity": "SEV-1"})
    assert r.status_code == 201
    iid = r.json()["id"]
    assert tc.get(f"/api/reports/{iid}").status_code == 404  # not available yet
    assert tc.post(f"/api/incidents/{iid}/investigate").status_code == 202
    detail = incident_until(tc, iid, "awaiting_approval")
    assert detail["root_cause"] == "db_connection_exhaustion"
    assert tc.post(f"/api/incidents/{iid}/investigate").status_code == 409

    pending = tc.get("/api/approvals", params={"status": "pending"}).json()
    assert len(pending) == 1 and pending[0]["tool"] == "restart_service" and pending[0]["risk"] == "high"
    r = tc.post(f"/api/approvals/{pending[0]['id']}/approve", json={"note": "ok"}, headers={"X-Actor": "alice"})
    assert r.status_code == 200 and r.json()["decided_by"] == "alice"
    assert tc.post(f"/api/approvals/{pending[0]['id']}/approve").status_code == 409

    detail = incident_until(tc, iid, "resolved")
    assert detail["resolved_at"] is not None

    ex = tc.get(f"/api/incidents/{iid}/execution").json()
    assert ex["phase"] == "resolved" and ex["verification"]["passed"]
    assert any(t["tool"] == "restart_service" for t in ex["tool_calls"])

    timeline = tc.get(f"/api/incidents/{iid}/timeline").json()
    types = [e["type"] for e in timeline]
    for t in ["incident_created", "plan_created", "tool_completed", "hypotheses", "approval_requested",
              "approval_decided", "remediation_executed", "verification_result", "report_generated"]:
        assert t in types
    after = tc.get(f"/api/incidents/{iid}/timeline", params={"after": timeline[-3]["id"]}).json()
    assert len(after) == 2

    report = tc.get(f"/api/reports/{iid}").json()
    assert report["status"] == "resolved" and report["root_cause"]["cause"] == "db_connection_exhaustion"
    md = tc.get(f"/api/reports/{iid}", params={"format": "markdown"})
    assert md.text.startswith("# Incident report")

    audit = [a["action"] for a in tc.get("/api/audit").json()]
    assert "approval.approved" in audit and "simulator.trigger" in audit


def test_sse_stream_replays_and_ends(client):
    tc = client(auto_approve=True)
    tc.post("/api/simulator/trigger", json={"fault_type": "high_cpu"})
    tc.container.clock.advance(40)
    iid = tc.post("/api/incidents", json={"title": "cpu", "service": "orders-api", "investigate": True}).json()["id"]
    incident_until(tc, iid, "resolved")
    with tc.stream("GET", f"/api/incidents/{iid}/stream") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    assert "event: tool_completed" in body and "event: end" in body
    # Last-Event-ID resumes after the given event
    with tc.stream("GET", f"/api/incidents/{iid}/stream", headers={"Last-Event-ID": "999999"}) as r:
        body2 = "".join(r.iter_text())
    assert "event: tool_completed" not in body2 and "event: end" in body2


def test_reject_flow(client):
    tc = client()
    tc.post("/api/simulator/trigger", json={"fault_type": "memory_exhaustion"})
    tc.container.clock.advance(60)
    iid = tc.post("/api/incidents", json={"title": "mem", "service": "checkout-api", "investigate": True}).json()["id"]
    incident_until(tc, iid, "awaiting_approval")
    apr = tc.get("/api/approvals", params={"status": "pending"}).json()[0]
    assert tc.post(f"/api/approvals/{apr['id']}/reject", json={"note": "peak traffic"}).json()["status"] == "rejected"
    assert incident_until(tc, iid, "escalated")["status"] == "escalated"


def test_validation_and_not_found(client):
    tc = client()
    assert tc.post("/api/incidents", json={"title": "x", "service": "orders-api"}).status_code == 422
    assert tc.post("/api/incidents", json={"title": "valid", "service": "billing"}).status_code == 422
    assert tc.post("/api/simulator/trigger", json={"fault_type": "meteor_strike"}).status_code == 422
    assert tc.post("/api/simulator/trigger", json={"fault_type": "high_cpu", "intensity": 5}).status_code == 422
    assert tc.get("/api/incidents/INC-NOPE").status_code == 404
    assert tc.post("/api/approvals/APR-NOPE/approve").status_code == 404
    assert tc.get("/api/reports/INC-NOPE").status_code == 404
    assert tc.put("/api/settings", json={"max_iterations": 0}).status_code == 422
    assert tc.put("/api/settings", json={"unknown": 1}).status_code == 422
    assert tc.put("/api/settings", json={"disabled_tools": ["nope"]}).status_code == 422


def test_tools_metrics_settings_simulator(client):
    tc = client()
    tools = tc.get("/api/tools").json()
    assert len(tools) == 12 and {"name", "permission", "risk", "stats", "input_schema"} <= set(tools[0])
    m = tc.get("/api/metrics").json()
    assert set(m["services"]) == {"orders-api", "payments-api", "checkout-api"}
    assert m["incidents"]["total"] == 0
    s = tc.put("/api/settings", json={"max_iterations": 7, "disabled_tools": ["get_memory_usage"]}).json()
    assert s["config"]["max_iterations"] == 7
    assert not tc.container.registry.get("get_memory_usage").enabled
    assert tc.get("/api/simulator/state").json()["active_faults"] == []
    tc.post("/api/simulator/trigger", json={"fault_type": "high_cpu"})
    assert len(tc.get("/api/simulator/state").json()["active_faults"]) == 1
    assert tc.post("/api/simulator/reset").json() == {"status": "reset"}
    assert tc.get("/api/simulator/state").json()["active_faults"] == []
    assert len(tc.get("/api/simulator/scenarios").json()) == 7
    assert tc.get("/api/simulator/logs", params={"service": "orders-api"}).json()["entries"]
    assert len(tc.get("/api/scenarios").json()) == 20


def test_api_key_required_when_configured(client):
    tc = client(settings=Settings(gemini_api_key=None, api_key="s3cret", rate_limit_per_minute=1000))
    body = {"title": "valid title", "service": "orders-api"}
    assert tc.post("/api/incidents", json=body).status_code == 401
    assert tc.post("/api/incidents", json=body, headers={"X-API-Key": "wrong"}).status_code == 401
    assert tc.post("/api/incidents", json=body, headers={"X-API-Key": "s3cret"}).status_code == 201
    assert tc.get("/api/incidents").status_code == 200  # reads stay open


def test_rate_limiting(client):
    tc = client(settings=Settings(gemini_api_key=None, rate_limit_per_minute=5))
    codes = [tc.get("/api/tools").status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[5] == 429


def test_alert_monitor_opens_one_incident_per_service(client):
    tc = client(cfg=fast_config(auto_investigate=False))
    c = tc.container
    opened = []

    def open_incident(alert):
        opened.append(alert)
        c.incidents.create(title=alert.title, service=alert.service, description=alert.description, source="alert")

    monitor = AlertMonitor(c.simulator, open_incident, c.repo.has_open_incident, enabled=lambda: True)
    assert monitor.check_once() == []
    c.simulator.trigger("db_connection_exhaustion")
    c.clock.advance(30)
    assert len(monitor.check_once()) == 1
    assert monitor.check_once() == []  # deduplicated while open
    inc = tc.get("/api/incidents").json()[0]
    assert inc["source"] == "alert" and inc["service"] == "orders-api"


def test_evaluation_endpoint(client):
    tc = client()
    r = tc.post("/api/evaluation/run", json={"provider": "rule_based", "scenario_ids": ["S01", "S18"]})
    assert r.status_code == 202
    run_id = r.json()["id"]
    assert wait_for(lambda: tc.get(f"/api/evaluation/runs/{run_id}").json()["status"] == "done", 60)
    run = tc.get(f"/api/evaluation/runs/{run_id}").json()
    assert len(run["results"]) == 2 and run["summary"]["scenarios"] == 2
