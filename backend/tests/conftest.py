import os
import time

import pytest

from app.agent.config import RuntimeConfig
from app.config import Settings
from app.container import build_container
from app.observability.metrics import AgentMetrics
from app.simulator.clock import VirtualClock
from app.simulator.environment import SimulatedEnvironment

# Tests never talk to a real deployment, whatever backend/.env says.
os.environ["SENTINEL_TARGET"] = "simulator"


def fast_config(**kw) -> RuntimeConfig:
    base = dict(llm_provider="rule_based", sim_tool_failure_rate=0.0, verification_interval_seconds=3,
                verification_settle_seconds=8, auto_detect_incidents=False)
    base.update(kw)
    return RuntimeConfig(**base)


@pytest.fixture
def make_container(tmp_path):
    created = []

    def factory(*, cfg: RuntimeConfig | None = None, auto_approve: bool = False, database_url: str | None = None,
                seed: int = 11, failure_rate: float = 0.0, settings: Settings | None = None):
        # A file database (not in-memory): API tests touch it from several threads at once.
        database_url = database_url or f"sqlite:///{tmp_path / f'test-{len(created)}.db'}"
        clock = VirtualClock()
        sim = SimulatedEnvironment(clock, seed=seed, tool_failure_rate=failure_rate)
        c = build_container(settings or Settings(gemini_api_key=None), database_url=database_url, clock=clock,
                            simulator=sim, migrate=False, metrics=AgentMetrics(),
                            auto_approve_actor="test-harness" if auto_approve else None,
                            seconds_per_tool_call=2.0, runtime_config=cfg or fast_config(sim_tool_failure_rate=failure_rate),
                            persist_config=False)
        created.append(c)
        return c

    yield factory
    for c in created:
        c.worker.shutdown()
        c.engine.dispose()


def open_incident(c, fault: str, service: str | None = None, warmup: int = 45, **params):
    f = c.simulator.trigger(fault, service, 1.0, params)
    c.clock.advance(warmup)
    inc = c.incidents.create(title=f"{f.service} alert", service=f.service)
    return inc.id


def wait_for(predicate, timeout=20.0, interval=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False
