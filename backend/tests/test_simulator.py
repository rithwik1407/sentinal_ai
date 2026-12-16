import pytest

from app.incidents.detection import evaluate
from app.simulator.clock import VirtualClock
from app.simulator.environment import SimulatedEnvironment, SimulatorError, TelemetryUnavailableError
from app.simulator.faults import FaultType


def env(seed=5, **kw):
    c = VirtualClock()
    return c, SimulatedEnvironment(c, seed=seed, **kw)


def test_baseline_is_healthy():
    _, s = env()
    for svc in ("orders-api", "payments-api", "checkout-api"):
        assert s.service_health(svc)["status"] == "healthy"
    assert evaluate(s) == []


@pytest.mark.parametrize("fault,service,check", [
    ("db_connection_exhaustion", "orders-api", lambda s: s.database_status()["clients_waiting"] > 0),
    ("high_cpu", "orders-api", lambda s: s.cpu_usage("orders-api")["cpu_pct_current"] > 85),
    ("memory_exhaustion", "checkout-api", lambda s: s.memory_usage("checkout-api")["memory_pct_current"] > 85),
    ("bad_deployment", "orders-api", lambda s: s.service_health("orders-api")["error_rate_pct"] > 10),
    ("high_latency", "payments-api", lambda s: s.service_health("payments-api")["p95_latency_ms"] > 1500),
    ("intermittent_errors", "orders-api",
     lambda s: any(r["status"] == "unhealthy" for r in s.service_health("orders-api")["replicas"])),
    ("cache_inconsistency", "checkout-api",
     lambda s: any("checksum" in x["signature"] for x in s.error_logs("checkout-api")["top_error_signatures"])),
])
def test_faults_change_real_state(fault, service, check):
    c, s = env()
    assert not check(s)
    s.trigger(fault, service)
    c.advance(45)
    assert check(s)


def test_logs_reflect_fault():
    c, s = env()
    s.trigger(FaultType.DB_CONNECTION_EXHAUSTION)
    c.advance(30)
    sigs = [x["signature"] for x in s.error_logs("orders-api")["top_error_signatures"]]
    assert any("PoolTimeout" in x for x in sigs)


def test_correct_remediation_fixes_and_wrong_one_does_not():
    c, s = env()
    s.trigger("bad_deployment", "orders-api")
    c.advance(30)
    s.restart_service("orders-api")
    c.advance(20)
    assert s.service_health("orders-api")["error_rate_pct"] > 5  # restart does not fix a bad release
    s.rollback_deployment("orders-api")
    c.advance(20)
    assert s.service_health("orders-api")["status"] == "healthy"
    assert s.ground_truth() == []


def test_deployment_is_recorded_and_rolled_back():
    c, s = env()
    s.trigger("bad_deployment", "orders-api")
    d = s.recent_deployments("orders-api", 1)["deployments"][0]
    assert d["version"] == "2.14.1" and d["previous_version"] == "2.14.0"
    out = s.rollback_deployment("orders-api")
    assert out["to_version"] == "2.14.0"


def test_reset_restores_environment():
    c, s = env()
    s.trigger("high_cpu")
    c.advance(30)
    s.reset()
    c.advance(15)
    assert s.snapshot()["active_faults"] == [] and s.service_health("orders-api")["status"] == "healthy"


def test_validation_and_flaky_telemetry():
    _, s = env()
    with pytest.raises(SimulatorError):
        s.trigger("high_cpu", "unknown-api")
    with pytest.raises(SimulatorError):
        s.trigger("high_cpu", intensity=3)
    _, flaky = env(tool_failure_rate=1.0)
    with pytest.raises(TelemetryUnavailableError):
        flaky.maybe_fail("get_cpu_usage")


def test_alert_detection_fires_for_degraded_service():
    c, s = env()
    s.trigger("db_connection_exhaustion")
    c.advance(30)
    alerts = evaluate(s)
    assert [a.service for a in alerts] == ["orders-api"]
    assert "5xx" in alerts[0].title or "p95" in alerts[0].title
