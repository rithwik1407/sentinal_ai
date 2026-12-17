"""Gemini speed and failure handling: thinking settings, timeouts, fallback models, fail-fast runtime,
and the connection test. Gemini is simulated with an HTTP mock (no network)."""

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agent.planner import LLMPlanner
from app.agent.state import Phase
from app.config import Settings
from app.llm.base import LLMError
from app.llm.gemini import GeminiProvider
from app.main import create_app
from tests.conftest import fast_config, open_incident

OK = {"candidates": [{"content": {"parts": [{"text": "OK"}]}}],
      "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 1}}


def provider(handler, model="gemini-3.8-flash", **kw):
    kw.setdefault("max_retries", 1)
    return GeminiProvider("k", model, client=httpx.Client(transport=httpx.MockTransport(handler), timeout=5),
                          sleep=lambda s: None, **kw)


def test_gemini3_uses_low_thinking_and_default_temperature():
    seen = {}

    def h(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json=OK)

    provider(h).generate(system="s", prompt="p")
    gen = seen["generationConfig"]
    assert gen["thinkingConfig"] == {"thinkingLevel": "low"}
    assert "temperature" not in gen  # Google recommends the default (1.0) for Gemini 3


def test_gemini25_uses_thinking_budget_and_low_temperature():
    seen = {}

    def h(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json=OK)

    provider(h, model="gemini-2.5-flash").generate(system="s", prompt="p")
    assert seen["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 512}
    assert seen["generationConfig"]["temperature"] == 0.1


def test_timeout_moves_to_fallback_model_without_retrying_slow_model():
    calls = []

    def h(req):
        calls.append(req.url.path)
        if "gemini-3.8-flash" in req.url.path:
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(200, json=OK)

    p = provider(h, fallback_models=["gemini-3.5-flash-lite"])
    p.generate(system="s", prompt="p")
    assert [c.split("/")[-1] for c in calls] == ["gemini-3.8-flash:generateContent", "gemini-3.5-flash-lite:generateContent"]
    assert p.last_model_used == "gemini-3.5-flash-lite"


def test_all_models_timing_out_raises_clear_error():
    def h(req):
        raise httpx.ReadTimeout("slow", request=req)

    with pytest.raises(LLMError) as e:
        provider(h, fallback_models=["gemini-3.5-flash-lite"]).generate(system="s", prompt="p")
    assert "did not answer within" in str(e.value)


def test_model_rejecting_thinking_settings_is_retried_without_them():
    bodies = []

    def h(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "thinkingConfig" in body["generationConfig"]:
            return httpx.Response(400, text='{"error": {"message": "thinking_level is not supported for this model"}}')
        return httpx.Response(200, json=OK)

    p = provider(h)
    p.generate(system="s", prompt="p")
    p.generate(system="s", prompt="p")
    assert len(bodies) == 3  # one rejected attempt, then it remembers and skips thinking


def test_invalid_key_fails_fast_with_actionable_message():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(400, text='{"error": {"message": "API key not valid. Please pass a valid API key."}}')

    with pytest.raises(LLMError) as e:
        provider(h, fallback_models=["gemini-3.5-flash-lite"]).generate(system="s", prompt="p")
    assert "invalid" in str(e.value) and "aistudio.google.com" in str(e.value)
    assert len(calls) == 1  # a bad key is not retried and fallback models are not tried


def test_unknown_model_tries_fallback():
    def h(req):
        if "gemini-9" in req.url.path:
            return httpx.Response(404, text="not found")
        return httpx.Response(200, json=OK)

    p = provider(h, model="gemini-9-flash", fallback_models=["gemini-3.8-flash"])
    assert p.ping()["model"] == "gemini-3.8-flash"


class SlowFailingProvider:
    name = "gemini"
    model = "gemini-3.8-flash"

    def __init__(self):
        self.calls = 0

    def generate(self, **kw):
        self.calls += 1
        raise LLMError("Gemini did not answer within 25s", retryable=True)


def test_runtime_fails_fast_and_playbook_finishes_incident(make_container):
    c = make_container(cfg=fast_config(llm_max_consecutive_failures=1))
    slow = SlowFailingProvider()
    c.runtime.planner_factory = lambda _cfg: LLMPlanner(slow, c.registry)
    iid = open_incident(c, "db_connection_exhaustion")
    started = time.perf_counter()
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert slow.calls == 1  # one failed call, then the model is not asked again
    assert st.llm_disabled and st.phase == Phase.AWAITING_APPROVAL
    assert st.root_cause == "db_connection_exhaustion" and len(st.tool_history) >= 8
    events = [e for e in c.repo.events(iid) if e.type in ("llm_request", "llm_error")]
    assert [e.type for e in events] == ["llm_request", "llm_error"]
    assert events[1].data["model_disabled"] is True
    assert time.perf_counter() - started < 10


def test_runtime_tolerates_occasional_failures_when_configured(make_container):
    from tests.test_llm import CONCLUDE, FakeProvider
    c = make_container(cfg=fast_config(llm_max_consecutive_failures=2))
    p = FakeProvider([LLMError("blip", True), ("call", "get_service_health", {"service": "orders-api", "reason": "r"}),
                      ("call", "conclude_investigation", CONCLUDE)])
    c.runtime.planner_factory = lambda _cfg: LLMPlanner(p, c.registry)
    iid = open_incident(c, "db_connection_exhaustion")
    c.runtime.start(iid)
    st = c.repo.load_state(iid)
    assert not st.llm_disabled and st.llm_failures == 0  # counter resets after a success
    assert st.llm.calls == 2


def _client(make_container, settings, factory=None):
    c = make_container(settings=settings)
    if factory:
        c.extras["gemini_factory"] = factory
    tc = TestClient(create_app(settings, container=c, start_background=False))
    tc.__enter__()
    return tc


def test_connection_test_endpoint(make_container):
    class Ok:
        def ping(self):
            return {"ok": True, "model": "gemini-3.5-flash-lite", "latency_ms": 812, "reply": "OK"}

    class Bad:
        def ping(self):
            raise LLMError("Gemini API key is invalid.")

    s = Settings(gemini_api_key="AIza-test-1234", rate_limit_per_minute=1000)
    r = _client(make_container, s, lambda cfg, st: Ok()).post("/api/settings/test-llm").json()
    assert r["ok"] and r["latency_ms"] == 812 and "fallback" in r["note"]
    r = _client(make_container, s, lambda cfg, st: Bad()).post("/api/settings/test-llm").json()
    assert not r["ok"] and "invalid" in r["error"]
    r = _client(make_container, Settings(gemini_api_key=None, rate_limit_per_minute=1000)).post("/api/settings/test-llm").json()
    assert not r["ok"] and "GEMINI_API_KEY" in r["error"]
    info = _client(make_container, s).get("/api/settings").json()
    assert info["gemini_key_hint"] == "…1234" and "AIza-test" not in json.dumps(info)


def test_new_settings_validated(make_container):
    tc = _client(make_container, Settings(gemini_api_key=None, rate_limit_per_minute=1000))
    ok = tc.put("/api/settings", json={"gemini_thinking_level": "low", "llm_timeout_seconds": 20,
                                       "gemini_fallback_models": ["gemini-3.5-flash-lite"]})
    assert ok.status_code == 200 and ok.json()["config"]["llm_timeout_seconds"] == 20
    assert tc.put("/api/settings", json={"gemini_thinking_level": "turbo"}).status_code == 422
    assert tc.put("/api/settings", json={"gemini_fallback_models": ["bad model!"]}).status_code == 422


def _quota_body(quota_id: str, retry: str | None) -> str:
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [{"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                                "quotaId": quota_id}]}]
    if retry:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry})
    return json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your current quota",
                                 "details": details}})


def test_per_minute_limit_waits_as_google_asks_then_succeeds():
    calls, waits = [], []

    def h(req):
        calls.append(req.url.path)
        if len(calls) == 1:
            return httpx.Response(429, text=_quota_body("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "7s"))
        return httpx.Response(200, json=OK)

    p = GeminiProvider("k", "gemini-3.8-flash", client=httpx.Client(transport=httpx.MockTransport(h)),
                       sleep=waits.append, max_retries=0, fallback_models=["gemini-3.5-flash-lite"])
    p.generate(system="s", prompt="p")
    assert waits == [7.0] and len(calls) == 2 and p.last_model_used == "gemini-3.8-flash"


def test_long_wait_or_daily_quota_switches_to_fallback_model():
    for quota_id, retry in [("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "45s"),
                            ("GenerateRequestsPerDayPerProjectPerModel-FreeTier", None)]:
        waits = []

        def h(req, quota_id=quota_id, retry=retry):
            if "gemini-3.8-flash" in req.url.path:
                return httpx.Response(429, text=_quota_body(quota_id, retry))
            return httpx.Response(200, json=OK)

        p = GeminiProvider("k", "gemini-3.8-flash", client=httpx.Client(transport=httpx.MockTransport(h)),
                           sleep=waits.append, fallback_models=["gemini-3.5-flash-lite"])
        p.generate(system="s", prompt="p")
        assert p.last_model_used == "gemini-3.5-flash-lite" and waits == []


def test_daily_quota_message_is_clear():
    def h(req):
        return httpx.Response(429, text=_quota_body("GenerateRequestsPerDayPerProjectPerModel-FreeTier", None))

    with pytest.raises(LLMError) as e:
        provider(h).generate(system="s", prompt="p")
    assert "daily free quota" in str(e.value) and "midnight Pacific" in str(e.value)


def test_pacer_spaces_requests_per_model():
    from app.llm.gemini import _Pacer
    pacer, waits = _Pacer(), []
    for _ in range(3):
        pacer.wait("m", 30, waits.append)  # 30 rpm -> 2s apart
    assert waits[0] == pytest.approx(2.0, abs=0.1) and waits[1] == pytest.approx(4.0, abs=0.1)
    pacer.wait("other-model", 30, waits.append)
    assert len(waits) == 2  # separate budget per model


def test_doctor_reads_quota_type():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("launcher", Path(__file__).resolve().parents[2] / "run.py")
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    assert launcher.quota_info(_quota_body("GenerateRequestsPerDayPerProjectPerModel-FreeTier", None)) == ("per-day", None)
    assert launcher.quota_info(_quota_body("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "12s")) == ("per-minute", 12.0)
    assert launcher.quota_info("not json") == (None, None)
