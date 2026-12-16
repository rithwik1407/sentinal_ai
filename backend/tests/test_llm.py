"""Gemini provider (HTTP mocked) and the LLM planner with a fake provider."""

import json

import httpx
import pytest

from app.agent.planner import LLMPlanner
from app.agent.state import IncidentState, Phase
from app.llm.base import FunctionCall, LLMError, LLMProvider, LLMResponse
from app.llm.gemini import GeminiProvider
from app.tools import build_registry
from tests.conftest import open_incident


def gemini_with(handler):
    return GeminiProvider("test-key", "gemini-test", client=httpx.Client(transport=httpx.MockTransport(handler)),
                          max_retries=1)


def test_gemini_function_call_parsing_and_usage():
    seen = {}

    def handler(req: httpx.Request):
        seen["body"] = json.loads(req.content)
        seen["key"] = req.headers["x-goog-api-key"]
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [
                {"functionCall": {"name": "get_service_health", "args": {"service": "orders-api", "reason": "check"}}}]}}],
            "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 15}})

    p = gemini_with(handler)
    reg = build_registry()
    r = p.generate(system="s", prompt="p", functions=reg.function_declarations(reg.all()[:2]))
    assert r.function_calls[0].name == "get_service_health"
    assert r.prompt_tokens == 120 and r.completion_tokens == 15
    assert seen["key"] == "test-key"
    assert seen["body"]["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"
    assert seen["body"]["tools"][0]["functionDeclarations"][0]["name"] == "get_service_health"


def test_gemini_retries_on_429_then_succeeds(monkeypatch):
    monkeypatch.setattr("app.llm.gemini.time.sleep", lambda s: None)
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, text="quota")
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "{\"steps\": [\"a\"]}"}]}}]})

    r = gemini_with(handler).generate(system="s", prompt="p")
    assert len(calls) == 2 and r.text


def test_gemini_non_retryable_error():
    p = gemini_with(lambda req: httpx.Response(400, text="bad request"))
    with pytest.raises(LLMError) as e:
        p.generate(system="s", prompt="p")
    assert not e.value.retryable


def test_gemini_requires_key():
    with pytest.raises(ValueError):
        GeminiProvider("")


class FakeProvider(LLMProvider):
    name = "fake"
    model = "fake-1"

    def __init__(self, script):
        self.script = list(script)
        self.prompts = []

    def generate(self, *, system, prompt, functions=None, allowed_functions=None, response_schema=None,
                 temperature=0.1):
        self.prompts.append(prompt)
        item = self.script.pop(0) if self.script else ("call", "conclude_investigation", {})
        if isinstance(item, Exception):
            raise item
        kind, name, args = item
        if kind == "json":
            return LLMResponse(text=json.dumps(args), prompt_tokens=50, completion_tokens=10, latency_ms=12)
        if kind == "text":
            return LLMResponse(text=name, prompt_tokens=10, completion_tokens=5, latency_ms=5)
        return LLMResponse(function_calls=[FunctionCall(name, args)], prompt_tokens=100, completion_tokens=20,
                           latency_ms=30)


CONCLUDE = {"reason": "pool exhausted", "summary": "Pool exhausted.", "escalate": False,
            "hypotheses": [{"cause": "db_connection_exhaustion", "description": "pool", "confidence": 0.9,
                            "evidence": ["pool 100/100"]}],
            "remediation_plan": [{"tool": "restart_service", "service": "orders-api", "reason": "release conns"}]}


def run_with(make_container, script, **cfg):
    from tests.conftest import fast_config
    c = make_container(cfg=fast_config(**cfg))
    provider = FakeProvider(script)
    c.runtime.planner_factory = lambda _cfg: LLMPlanner(provider, c.registry)
    iid = open_incident(c, "db_connection_exhaustion")
    c.runtime.start(iid)
    return c, iid, provider


def test_llm_planner_drives_tools_and_records_usage(make_container):
    c, iid, provider = run_with(make_container, [
        ("json", None, {"steps": ["check health", "check db", "conclude"]}),
        ("call", "get_service_health", {"service": "orders-api", "reason": "start"}),
        ("call", "get_database_status", {"reason": "pool"}),
        ("call", "conclude_investigation", CONCLUDE),
    ])
    st = c.repo.load_state(iid)
    assert st.plan == ["check health", "check db", "conclude"]
    assert [t.tool for t in st.tool_history] == ["get_service_health", "get_database_status"]
    assert st.tool_history[0].reasoning == "start"
    assert st.llm.calls == 4 and st.llm.prompt_tokens == 350
    assert st.phase == Phase.AWAITING_APPROVAL
    assert "pool 100/100" in json.dumps(st.hypotheses[0].model_dump())
    # later prompts contain earlier tool results (context management)
    assert "get_database_status" in provider.prompts[-1] or "connections_in_use" in provider.prompts[-1]


def test_llm_invalid_output_and_hallucinated_tool_are_contained(make_container):
    c, iid, _ = run_with(make_container, [
        ("json", None, {"steps": ["a", "b", "c"]}),
        ("text", "I think we should restart everything", None),
        ("call", "execute_shell", {"cmd": "rm -rf /", "reason": "yolo"}),
        ("call", "restart_service", {"service": "orders-api", "reason": "fix it now"}),
        ("call", "conclude_investigation", CONCLUDE),
    ])
    st = c.repo.load_state(iid)
    blocked = [t.tool for t in st.tool_history if t.status == "blocked"]
    assert blocked == ["execute_shell", "restart_service"]
    assert c.simulator.services["orders-api"].restarts == 0
    events = [e.type for e in c.repo.events(iid)]
    assert "invalid_decision" in events


def test_llm_failure_falls_back_to_playbook(make_container):
    c, iid, _ = run_with(make_container, [LLMError("quota", True)] * 30)
    st = c.repo.load_state(iid)
    assert st.root_cause == "db_connection_exhaustion"
    assert any("llm_error" == e.type for e in c.repo.events(iid))


def test_llm_failure_without_fallback_fails_run(make_container):
    from tests.conftest import fast_config
    c = make_container(cfg=fast_config(llm_fallback_to_rule_based=False))
    provider = FakeProvider([LLMError("down")] * 5)
    c.runtime.planner_factory = lambda _cfg: LLMPlanner(provider, c.registry)
    iid = open_incident(c, "db_connection_exhaustion")
    with pytest.raises(LLMError):
        c.runtime.start(iid)


def test_llm_conclusion_with_unknown_remediation_is_ignored(make_container):
    bad = dict(CONCLUDE, remediation_plan=[{"tool": "delete_database", "service": "orders-api", "reason": "x"}])
    c, iid, _ = run_with(make_container, [("json", None, {"steps": ["a", "b", "c"]}),
                                          ("call", "conclude_investigation", bad)])
    st = c.repo.load_state(iid)
    assert st.phase == Phase.ESCALATED
    assert any("delete_database" in n for n in st.notes)


def test_context_trims_old_results():
    from app.agent.memory import FULL_RESULTS, build_context
    from app.agent.state import ToolCallRecord
    st = IncidentState(incident_id="x", title="t", service="orders-api")
    for i in range(10):
        st.tool_history.append(ToolCallRecord(iteration=i, tool="get_cpu_usage", args={"service": "orders-api"},
                                              status="success", result={"service": "orders-api", "cpu_pct_current": i,
                                                                        "cpu_pct_avg_5m": 1, "cpu_pct_max_5m": 2,
                                                                        "limit_cores": 2, "throttled": False}))
    text = build_context(st, 12, 10)
    assert text.count('"cpu_pct_current"') == FULL_RESULTS
    assert "cpu 0% now" in text
