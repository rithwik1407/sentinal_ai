"""Service health tools."""

from typing import Any

from pydantic import BaseModel, Field

from app.simulator.environment import SERVICES
from app.tools.common import ServiceName, call_sim
from app.tools.registry import ToolCategory, ToolContext, ToolRegistry


class ServiceInput(BaseModel):
    service: ServiceName = Field(description=f"Service name. One of: {', '.join(SERVICES)}")


def register(registry: ToolRegistry) -> None:
    @registry.tool(
        name="get_service_health",
        description="Current health of a service: status, error rate and p95 latency over the last 10s, "
                    "running version, uptime and per-replica readiness.",
        input_model=ServiceInput, category=ToolCategory.INVESTIGATION, timeout_seconds=3,
    )
    def get_service_health(args: ServiceInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "get_service_health", lambda s: s.service_health(args.service))
