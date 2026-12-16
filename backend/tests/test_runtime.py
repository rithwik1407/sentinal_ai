"""Agent runtime: limits, guardrails, approval workflow, verification, persistence."""

import pytest

from app.agent.planner import Decision, Planner, RuleBasedPlanner
from app.agent.state import Hypothesis, Phase, PlanStep
from app.config import Settings
from app.container import build_container
from app.simulator.clock import VirtualClock
from app.simulator.environment import SimulatedEnvironment
from tests.conftest import fast_config, open_incident


class Scripted(Planner):
    """Planner that replays a fixed list of decisions (then concludes with the given plan)."""
    name = "scripted"

    def __init__(self, steps, conclusion):
        self.steps = list(steps)
        self.conclusion = conclusion
        self.concluded = 0

    def create_plan(self, state):
        return ["scripted"]

    def next_action(self, state, tools, round_calls, round_iteration, max_iterations):
        if self.steps:
            return self.steps.pop(0)
        return self.conclusion

    def conclude(self, state, round_calls):
        self.concluded += 1
        return self.conclusion


def conclusion(tool="restart_service", service="orders-api", cause="db_connection_exhaustion"):
    plan = [PlanStep(tool=tool, args={"service": service}, reason="test")] if tool else []
    return Decision(kind="conclude", summary="s", escalate=not plan, remediation_plan=plan,
                    hypotheses=[Hypothesis(cause=cause, description="d", confidence=0.9, evidence=["e"])])


def call(tool, **args):
    return Decision(kind="tool_call", tool=tool, args=args, reasoning="r")


def with_planner(c, planner):
    c.runtime.planner_factory = lambda cfg: planner
    return c


def test_iteration_limit_enforced(make_container):
    c = make_container(cfg=fast_config(max_iterations=4, max_consecutive_blocked_calls=10))
    services = ["orders-api", "payments-api", "checkout-api"]
    steps = [call("get_service_health", service=services[i % 3]) if i < 3 else call("get_cpu_usage", service="orders-api")
             for i in range(20)]
    p = with_planner(c, Scripted(steps, conclusion(tool=None, cause="unknown"))).runtime.planner_factory(None)
    iid = open_incident(c, "db_connection_exhaustion")
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert st.iteration == 4
    assert p.concluded == 1
    assert any("Iteration limit" in n for n in st.notes)
    assert st.phase == Phase.ESCALATED


def test_repeated_calls_blocked_and_forced_conclusion(make_container):
    c = make_container(cfg=fast_config(max_consecutive_blocked_calls=3))
    same = [call("get_service_health", service="orders-api") for _ in range(10)]
    with_planner(c, Scripted(same, conclusion()))
    iid = open_incident(c, "db_connection_exhaustion")
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    statuses = [t.status for t in st.tool_history if t.tool == "get_service_health"]
    assert statuses[:4] == ["success", "blocked", "blocked", "blocked"]
    assert st.blocked_calls == 3
    assert st.phase == Phase.AWAITING_APPROVAL


def test_model_cannot_run_remediation_during_investigation(make_container):
    c = make_container()
    with_planner(c, Scripted([call("restart_service", service="orders-api"), call("drop_tables")],
                             conclusion(tool=None, cause="unknown")))
    iid = open_incident(c, "db_connection_exhaustion")
    restarts_before = c.simulator.services["orders-api"].restarts
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    blocked = [t for t in st.tool_history if t.status == "blocked"]
    assert {b.tool for b in blocked} == {"restart_service", "drop_tables"}
    assert c.simulator.services["orders-api"].restarts == restarts_before


def test_invalid_tool_arguments_recorded(make_container):
    c = make_container()
    with_planner(c, Scripted([call("get_service_health", service="billing-api")], conclusion(tool=None)))
    iid = open_incident(c, "db_connection_exhaustion")
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert st.tool_history[0].status == "invalid_arguments"


def test_approval_pause_and_resume_resolves(make_container):
    c = make_container()
    iid = open_incident(c, "db_connection_exhaustion")
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert st.phase == Phase.AWAITING_APPROVAL and st.pending_approval_id
    assert c.simulator.services["orders-api"].restarts == 0  # nothing executed before approval
    c.runtime.resume(iid)  # still pending: no-op
    assert c.repo.load_state(iid).phase == Phase.AWAITING_APPROVAL
    c.approvals.decide(st.pending_approval_id, True, "alice")
    c.runtime.resume(iid)
    st = c.repo.load_state(iid)
    assert st.phase == Phase.RESOLVED
    assert st.verification["passed"] is True
    assert st.attempted_remediations[0]["approved_by"] == "alice"
    assert c.repo.get(iid).report["status"] == "resolved"


def test_rejection_escalates_without_executing(make_container):
    c = make_container()
    iid = open_incident(c, "db_connection_exhaustion")
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    c.approvals.decide(st.pending_approval_id, False, "bob", "not during peak")
    c.runtime.resume(iid)
    st = c.repo.load_state(iid)
    assert st.phase == Phase.ESCALATED
    assert c.simulator.services["orders-api"].restarts == 0
    assert "rejected" in st.attempted_remediations[0]["outcome"]


def test_double_decision_and_resume_are_idempotent(make_container):
    c = make_container()
    iid = open_incident(c, "db_connection_exhaustion")
    c.runtime.start(iid)
    apr = c.repo.load_state(iid).pending_approval_id
    c.approvals.decide(apr, True, "alice")
    with pytest.raises(ValueError):
        c.approvals.decide(apr, True, "alice")
    c.runtime.resume(iid)
    c.runtime.resume(iid)
    assert c.simulator.services["orders-api"].restarts == 1
    remediation_calls = [t for t in c.repo.tool_calls(iid) if t.tool == "restart_service"]
    assert len(remediation_calls) == 1


def test_idempotency_key_prevents_second_execution(make_container):
    c = make_container()
    iid = open_incident(c, "db_connection_exhaustion")
    c.runtime.start(iid)
    apr = c.approvals.repo.get_approval(c.repo.load_state(iid).pending_approval_id)
    c.approvals.decide(apr.id, True, "alice")
    ctx = c.runtime._context(c.repo.load_state(iid))
    first = c.executor.execute("restart_service", apr.args, ctx, approval_id=apr.id,
                               idempotency_key=apr.idempotency_key)
    second = c.executor.execute("restart_service", apr.args, ctx, approval_id=apr.id,
                                idempotency_key=apr.idempotency_key)
    assert first.ok and second.idempotent_replay
    assert c.simulator.services["orders-api"].restarts == 1


def test_no_resolution_without_verification(make_container):
    """Wrong fix (restart for a bad release) must not be reported as resolved."""
    c = make_container(cfg=fast_config(max_remediation_attempts=1))
    with_planner(c, Scripted([], conclusion(tool="restart_service", cause="db_connection_exhaustion")))
    iid = open_incident(c, "bad_deployment")
    c.runtime.start(iid)
    c.approvals.decide(c.repo.load_state(iid).pending_approval_id, True, "alice")
    c.runtime.resume(iid)
    st = c.repo.load_state(iid)
    assert st.phase == Phase.FAILED
    assert st.verification["passed"] is False
    assert st.attempted_remediations[0]["outcome"].startswith("did not resolve")


def test_failed_fix_triggers_reinvestigation_and_recovery(make_container):
    c = make_container(auto_approve=True)
    iid = open_incident(c, "bad_deployment", leak_connections=True)
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert [a["tool"] for a in st.attempted_remediations] == ["restart_service", "rollback_deployment"]
    assert st.initial_root_cause == "db_connection_exhaustion"
    assert st.root_cause == "bad_deployment"
    assert st.phase == Phase.RESOLVED


def test_escalates_when_no_safe_fix(make_container):
    c = make_container()
    iid = open_incident(c, "high_latency")
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert st.phase == Phase.ESCALATED and st.root_cause == "downstream_latency"
    assert c.repo.list_approvals() == []


@pytest.mark.parametrize("fault,service,expected", [
    ("db_connection_exhaustion", "orders-api", "db_connection_exhaustion"),
    ("high_cpu", "orders-api", "high_cpu"),
    ("memory_exhaustion", "checkout-api", "memory_exhaustion"),
    ("bad_deployment", "payments-api", "bad_deployment"),
    ("cache_inconsistency", "checkout-api", "cache_inconsistency"),
    ("intermittent_errors", "orders-api", "unhealthy_replica"),
    ("high_latency", "payments-api", "downstream_latency"),
])
def test_root_cause_identification(make_container, fault, service, expected):
    c = make_container(auto_approve=True)
    iid = open_incident(c, fault, service)
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert st.root_cause == expected
    assert st.hypotheses[0].evidence


def test_state_persists_across_processes(tmp_path):
    """Pause in one container, resume from a brand-new container on the same database."""
    url = f"sqlite:///{tmp_path / 'p.db'}"
    clock = VirtualClock()
    sim = SimulatedEnvironment(clock, seed=3)
    cfg = fast_config()
    c1 = build_container(Settings(gemini_api_key=None), database_url=url, clock=clock, simulator=sim, migrate=True,
                         runtime_config=cfg, persist_config=False, seconds_per_tool_call=2)
    sim.trigger("db_connection_exhaustion")
    clock.advance(40)
    iid = c1.incidents.create(title="alert", service="orders-api").id
    c1.runtime.start(iid)
    apr = c1.repo.load_state(iid).pending_approval_id
    c1.worker.shutdown()
    c1.engine.dispose()

    c2 = build_container(Settings(gemini_api_key=None), database_url=url, clock=clock, simulator=sim, migrate=True,
                         runtime_config=cfg, persist_config=False, seconds_per_tool_call=2)
    st = c2.repo.load_state(iid)
    assert st.phase == Phase.AWAITING_APPROVAL and len(st.tool_history) >= 8 and st.hypotheses
    c2.approvals.decide(apr, True, "alice")
    c2.runtime.resume(iid)
    assert c2.repo.load_state(iid).phase == Phase.RESOLVED
    c2.worker.shutdown()
    c2.engine.dispose()


def test_retries_counted_with_flaky_telemetry(make_container):
    c = make_container(failure_rate=0.3, cfg=fast_config(sim_tool_failure_rate=0.3, max_tool_retries=3))
    iid = open_incident(c, "high_cpu")
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert st.retries > 0
    assert st.root_cause == "high_cpu"


def test_rule_based_plan_has_steps():
    from app.agent.state import IncidentState
    plan = RuleBasedPlanner().create_plan(IncidentState(incident_id="x", title="t", service="orders-api"))
    assert plan[0] == "Inspect API health" and plan[-1] == "Recommend remediation"
