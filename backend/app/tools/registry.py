"""Dynamic tool registry.

A tool is data, not a prompt: name, description, a Pydantic input schema, the function that
runs it, a timeout, a permission level and a risk classification. The model only ever sees
the tools exposed here, and the executor enforces every field.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from pydantic import BaseModel


class Permission(str, Enum):
    READ = "read"          # observe the system
    WRITE = "write"        # changes the system


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ToolCategory(str, Enum):
    INVESTIGATION = "investigation"
    REMEDIATION = "remediation"
    REPORTING = "reporting"


class ToolError(Exception):
    """Permanent tool failure (bad input for the environment, unknown service...). Not retried."""


class TransientToolError(Exception):
    """Temporary failure. The executor retries these with exponential backoff."""


@dataclass
class ToolContext:
    incident_id: str | None
    simulator: Any
    extras: dict[str, Any] = field(default_factory=dict)


ToolFunc = Callable[[BaseModel, ToolContext], dict[str, Any]]


@dataclass
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    func: ToolFunc
    category: ToolCategory
    permission: Permission = Permission.READ
    risk: RiskLevel = RiskLevel.LOW
    timeout_seconds: float = 5.0
    requires_approval: bool = False
    idempotent: bool = True
    output_model: type[BaseModel] | None = None
    enabled: bool = True
    # Set when the tool cannot work in this setup (for example a missing API key); it then stays disabled.
    unavailable_reason: str | None = None

    def input_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name, "description": self.description, "category": self.category.value,
            "permission": self.permission.value, "risk": self.risk.value,
            "timeout_seconds": self.timeout_seconds, "requires_approval": self.requires_approval,
            "enabled": self.enabled, "unavailable_reason": self.unavailable_reason, "input_schema": self.input_schema(),
        }


class DuplicateToolError(ValueError):
    pass


class UnknownToolError(KeyError):
    pass


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> ToolSpec:
        if not spec.name.isidentifier():
            raise ValueError(f"invalid tool name '{spec.name}'")
        if spec.name in self._tools:
            raise DuplicateToolError(f"tool '{spec.name}' already registered")
        if spec.permission == Permission.WRITE and spec.risk == RiskLevel.HIGH and not spec.requires_approval:
            raise ValueError(f"high-risk write tool '{spec.name}' must require approval")
        self._tools[spec.name] = spec
        return spec

    def tool(self, *, name: str, description: str, input_model: type[BaseModel], **kwargs: Any):
        def decorator(func: ToolFunc) -> ToolFunc:
            self.register(ToolSpec(name=name, description=description, input_model=input_model,
                                   func=func, **kwargs))
            return func
        return decorator

    def get(self, name: str) -> ToolSpec:
        try:
            return self._tools[name]
        except KeyError:
            raise UnknownToolError(name) from None

    def has(self, name: str) -> bool:
        return name in self._tools

    def all(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def by_category(self, category: ToolCategory, enabled_only: bool = True) -> list[ToolSpec]:
        return [t for t in self._tools.values() if t.category == category and (t.enabled or not enabled_only)]

    def set_enabled(self, name: str, enabled: bool) -> None:
        self.get(name).enabled = enabled

    def function_declarations(self, tools: list[ToolSpec]) -> list[dict[str, Any]]:
        """Tool schemas in the OpenAPI subset accepted by Gemini function calling."""
        return [{"name": t.name, "description": t.description,
                 "parameters": to_gemini_schema(t.input_schema())} for t in tools]


def to_gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Convert a Pydantic JSON schema into Gemini's OpenAPI-subset schema (inline $refs, drop
    unsupported keys, map nullable unions)."""
    schema = copy.deepcopy(schema)
    defs = schema.pop("$defs", {})

    def conv(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return conv(defs[node["$ref"].split("/")[-1]])
        if "anyOf" in node:
            options = [o for o in node["anyOf"] if o.get("type") != "null"]
            base = conv(options[0]) if options else {"type": "string"}
            if len(options) < len(node["anyOf"]):
                base["nullable"] = True
            if "description" in node:
                base["description"] = node["description"]
            return base
        out: dict[str, Any] = {}
        for k, v in node.items():
            if k in ("title", "default", "additionalProperties", "examples", "const"):
                continue
            if k == "properties":
                out[k] = {pk: conv(pv) for pk, pv in v.items()}
            elif k == "items":
                out[k] = conv(v)
            elif k in ("type", "description", "enum", "required", "format", "minimum", "maximum",
                       "minItems", "maxItems", "nullable"):
                out[k] = v
        if out.get("type") == "integer" and "format" in out:
            out.pop("format")
        return out

    result = conv(schema)
    if result.get("type") == "object" and not result.get("properties"):
        result = {"type": "object", "properties": {}}
    return result
