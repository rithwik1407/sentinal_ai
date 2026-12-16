"""Integration tests against real PostgreSQL and Redis.

Skipped unless TEST_DATABASE_URL / TEST_REDIS_URL are set (CI sets both via service containers):

    TEST_DATABASE_URL=postgresql+psycopg://sentinel:sentinel@localhost:5432/sentinel_test \
    TEST_REDIS_URL=redis://localhost:6379/0 pytest tests/test_integration_services.py
"""

import os
import uuid

import pytest
from sqlalchemy import text

from app.agent.state import Phase
from app.api.security import RedisLimiter
from app.config import Settings
from app.container import build_container
from app.simulator.clock import VirtualClock
from app.simulator.environment import SimulatedEnvironment
from tests.conftest import fast_config

PG = os.environ.get("TEST_DATABASE_URL")
REDIS = os.environ.get("TEST_REDIS_URL")


@pytest.fixture
def pg_container():
    if not PG:
        pytest.skip("TEST_DATABASE_URL not set")
    from sqlalchemy import create_engine
    eng = create_engine(PG)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    eng.dispose()
    clock = VirtualClock()
    sim = SimulatedEnvironment(clock, seed=21)
    c = build_container(Settings(gemini_api_key=None), database_url=PG, clock=clock, simulator=sim, migrate=True,
                        runtime_config=fast_config(), persist_config=True, seconds_per_tool_call=2)
    yield c
    c.worker.shutdown()
    c.engine.dispose()


def test_postgres_migrations_and_full_flow(pg_container):
    c = pg_container
    with c.engine.connect() as conn:
        version = conn.execute(text("select version_num from alembic_version")).scalar()
        assert version == "0001"
    c.simulator.trigger("db_connection_exhaustion")
    c.clock.advance(40)
    iid = c.incidents.create(title="pg flow", service="orders-api").id
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert st.phase == Phase.AWAITING_APPROVAL
    c.approvals.decide(st.pending_approval_id, True, "pg-tester")
    with pytest.raises(ValueError):
        c.approvals.decide(st.pending_approval_id, True, "pg-tester")
    c.runtime.resume(iid)
    row = c.repo.get(iid)
    assert row.status == "resolved" and row.report["status"] == "resolved"
    assert row.created_at.tzinfo is not None
    assert len(c.repo.tool_calls(iid)) >= 10
    assert c.repo.stats()["resolved"] == 1


def test_postgres_settings_persist(pg_container):
    c = pg_container
    c.config.update({"max_iterations": 9})
    c2 = build_container(Settings(gemini_api_key=None), database_url=PG, migrate=True, persist_config=True)
    assert c2.config.get().max_iterations == 9
    c2.worker.shutdown()
    c2.engine.dispose()


def test_postgres_idempotency_first_write_wins(pg_container):
    repo = pg_container.repo
    key = f"k-{uuid.uuid4().hex}"
    repo.save_action(key, "INC-1", "restart_service", {"service": "orders-api"}, {"n": 1})
    repo.save_action(key, "INC-1", "restart_service", {"service": "orders-api"}, {"n": 2})
    assert repo.get_action(key) == {"n": 1}


def test_redis_rate_limiter():
    if not REDIS:
        pytest.skip("TEST_REDIS_URL not set")
    lim = RedisLimiter(REDIS)
    client = f"test-{uuid.uuid4().hex}"
    assert [lim.hit(client, 1) for _ in range(3)] == [1, 2, 3]
    assert lim.hit(client, 2) == 1
