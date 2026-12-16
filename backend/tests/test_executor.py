import time

from pydantic import BaseModel

from app.agent.executor import RetryPolicy, ToolExecutor
from app.tools.registry import (
    Permission,
    RiskLevel,
    ToolCategory,
    ToolContext,
    ToolError,
    ToolRegistry,
    ToolSpec,
    TransientToolError,
)


class Args(BaseModel):
    n: int


class Gate:
    def __init__(self, ok):
        self.ok = ok
        self.asked = []

    def is_approved(self, approval_id, tool, args):
        self.asked.append((approval_id, tool, args))
        return self.ok


class Store:
    def __init__(self):
        self.data = {}

    def get_action(self, key):
        return self.data.get(key)

    def save_action(self, key, incident_id, tool, args, result):
        self.data[key] = result


def make(func, *, timeout=1.0, category=ToolCategory.INVESTIGATION, write=False, retries=2, gate=None, store=None,
         output_model=None):
    reg = ToolRegistry()
    reg.register(ToolSpec(name="t", description="d", input_model=Args, func=func, category=category,
                          timeout_seconds=timeout, output_model=output_model,
                          permission=Permission.WRITE if write else Permission.READ,
                          risk=RiskLevel.HIGH if write else RiskLevel.LOW, requires_approval=write))
    delays = []
    ex = ToolExecutor(reg, retry=RetryPolicy(retries, 0.1, 1.0), sleep=delays.append, approvals=gate,
                      idempotency=store)
    return ex, delays


CTX = ToolContext(incident_id="INC-1", simulator=None)


def test_success_and_duration():
    ex, _ = make(lambda a, c: {"double": a.n * 2})
    r = ex.execute("t", {"n": 4}, CTX)
    assert r.ok and r.result == {"double": 8} and r.attempts == 1 and r.duration_ms >= 0


def test_invalid_arguments_not_executed():
    called = []
    ex, _ = make(lambda a, c: called.append(1) or {})
    r = ex.execute("t", {"n": "four"}, CTX)
    assert r.status == "invalid_arguments" and "n" in r.error and not called
    assert ex.execute("t", {}, CTX).status == "invalid_arguments"
    assert ex.execute("t", "rm -rf /", CTX).status == "invalid_arguments"


def test_unknown_tool():
    ex, _ = make(lambda a, c: {})
    assert ex.execute("drop_database", {}, CTX).status == "unknown_tool"


def test_category_not_allowed():
    ex, _ = make(lambda a, c: {}, category=ToolCategory.REMEDIATION)
    r = ex.execute("t", {"n": 1}, CTX, allowed_categories={ToolCategory.INVESTIGATION})
    assert r.status == "denied"


def test_retry_with_exponential_backoff_then_success():
    calls = []

    def flaky(a, c):
        calls.append(1)
        if len(calls) < 3:
            raise TransientToolError("telemetry down")
        return {"ok": True}

    ex, delays = make(flaky, retries=3)
    r = ex.execute("t", {"n": 1}, CTX)
    assert r.ok and r.attempts == 3 and r.retries == 2
    assert delays == [0.1, 0.2]
    assert len(r.retry_errors) == 2


def test_retries_exhausted():
    def always(a, c):
        raise TransientToolError("down")

    ex, delays = make(always, retries=2)
    r = ex.execute("t", {"n": 1}, CTX)
    assert r.status == "error" and r.attempts == 3 and delays == [0.1, 0.2]


def test_permanent_error_not_retried():
    def bad(a, c):
        raise ToolError("unknown service")

    ex, delays = make(bad)
    r = ex.execute("t", {"n": 1}, CTX)
    assert r.status == "error" and r.attempts == 1 and delays == []


def test_timeout_is_enforced_and_retried():
    ex, delays = make(lambda a, c: time.sleep(0.5) or {}, timeout=0.05, retries=1)
    r = ex.execute("t", {"n": 1}, CTX)
    assert r.status == "timeout" and r.attempts == 2 and len(delays) == 1


def test_tool_crash_is_contained():
    ex, _ = make(lambda a, c: 1 / 0)
    r = ex.execute("t", {"n": 1}, CTX)
    assert r.status == "error" and "ZeroDivisionError" in r.error


def test_output_validation():
    ex, _ = make(lambda a, c: ["not", "a", "dict"])
    assert ex.execute("t", {"n": 1}, CTX).status == "invalid_output"
    ex, _ = make(lambda a, c: {"x": float("nan")})
    assert ex.execute("t", {"n": 1}, CTX).status == "invalid_output"

    class Out(BaseModel):
        service: str

    ex, _ = make(lambda a, c: {"other": 1}, output_model=Out)
    assert ex.execute("t", {"n": 1}, CTX).status == "invalid_output"


def test_sensitive_tool_requires_approval():
    ran = []
    ex, _ = make(lambda a, c: ran.append(1) or {"done": True}, write=True, gate=Gate(False), store=Store())
    assert ex.execute("t", {"n": 1}, CTX, idempotency_key="k").status == "denied"
    assert ex.execute("t", {"n": 1}, CTX, approval_id="APR-1", idempotency_key="k").status == "denied"
    assert not ran


def test_write_tool_without_gate_is_denied():
    ex, _ = make(lambda a, c: {"done": True}, write=True, gate=None, store=Store())
    assert ex.execute("t", {"n": 1}, CTX, approval_id="APR-1", idempotency_key="k").status == "denied"


def test_idempotent_remediation():
    ran = []
    store = Store()
    ex, _ = make(lambda a, c: ran.append(1) or {"restarted": True}, write=True, gate=Gate(True), store=store)
    first = ex.execute("t", {"n": 1}, CTX, approval_id="APR-1", idempotency_key="INC-1:t:1")
    second = ex.execute("t", {"n": 1}, CTX, approval_id="APR-1", idempotency_key="INC-1:t:1")
    assert first.ok and not first.idempotent_replay
    assert second.ok and second.idempotent_replay and second.result == first.result
    assert len(ran) == 1


def test_write_tool_requires_idempotency_key():
    ex, _ = make(lambda a, c: {}, write=True, gate=Gate(True), store=Store())
    assert ex.execute("t", {"n": 1}, CTX, approval_id="APR-1").status == "denied"
