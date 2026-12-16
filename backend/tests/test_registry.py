import pytest
from pydantic import BaseModel

from app.tools import build_registry
from app.tools.registry import (
    DuplicateToolError,
    Permission,
    RiskLevel,
    ToolCategory,
    ToolRegistry,
    ToolSpec,
    UnknownToolError,
    to_gemini_schema,
)


class Empty(BaseModel):
    pass


def spec(name="probe", **kw):
    return ToolSpec(name=name, description="d", input_model=Empty, func=lambda a, c: {"ok": True},
                    category=kw.pop("category", ToolCategory.INVESTIGATION), **kw)


def test_builtin_tools_registered():
    reg = build_registry()
    names = {t.name for t in reg.all()}
    assert {"get_service_health", "get_application_logs", "get_error_logs", "get_api_metrics",
            "get_database_status", "get_cpu_usage", "get_memory_usage", "inspect_recent_deployments",
            "restart_service", "clear_application_cache", "generate_incident_report",
            "rollback_deployment"} == names


def test_every_tool_has_full_metadata():
    for t in build_registry().all():
        d = t.describe()
        assert d["description"] and d["input_schema"]["type"] == "object"
        assert d["timeout_seconds"] > 0
        assert d["permission"] in ("read", "write") and d["risk"] in ("low", "medium", "high")


def test_remediation_tools_require_approval():
    for t in build_registry().by_category(ToolCategory.REMEDIATION):
        assert t.requires_approval and t.permission == Permission.WRITE


def test_duplicate_registration_rejected():
    reg = ToolRegistry()
    reg.register(spec())
    with pytest.raises(DuplicateToolError):
        reg.register(spec())


def test_invalid_name_rejected():
    with pytest.raises(ValueError):
        ToolRegistry().register(spec(name="rm -rf"))


def test_high_risk_write_must_require_approval():
    with pytest.raises(ValueError):
        ToolRegistry().register(spec(name="danger", permission=Permission.WRITE, risk=RiskLevel.HIGH))


def test_unknown_tool_lookup():
    with pytest.raises(UnknownToolError):
        ToolRegistry().get("nope")


def test_decorator_registration_and_disable():
    reg = ToolRegistry()

    @reg.tool(name="hello", description="says hi", input_model=Empty, category=ToolCategory.INVESTIGATION)
    def hello(args, ctx):
        return {"hi": 1}

    assert reg.has("hello")
    reg.set_enabled("hello", False)
    assert reg.by_category(ToolCategory.INVESTIGATION) == []


def test_gemini_schema_conversion_inlines_and_strips():
    reg = build_registry()
    decls = reg.function_declarations(reg.all())
    logs = next(d for d in decls if d["name"] == "get_application_logs")
    params = logs["parameters"]
    assert "title" not in params and "$defs" not in params
    assert params["properties"]["service"]["enum"] == ["orders-api", "payments-api", "checkout-api"]
    assert params["properties"]["level"]["nullable"] is True
    assert to_gemini_schema(Empty.model_json_schema()) == {"type": "object", "properties": {}}
