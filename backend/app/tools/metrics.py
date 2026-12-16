"""Metrics tools: API, CPU, memory."""

from typing import Any

from pydantic import BaseModel, Field

from app.tools.common import ServiceName, call_sim
from app.tools.health import ServiceInput
from app.tools.registry import ToolCategory, ToolContext, ToolRegistry


class ApiMetricsInput(BaseModel):
    service: ServiceName
    window_seconds: int = Field(default=300, ge=30, le=1800)


def register(registry: ToolRegistry) -> None:
    @registry.tool(
        name="get_api_metrics",
        description="Request rate, error rate and p95 latency for a service over a window, with values at "
                    "the start of the window, now, the baseline, and a short time series.",
        input_model=ApiMetricsInput, category=ToolCategory.INVESTIGATION, timeout_seconds=4,
    )
    def get_api_metrics(args: ApiMetricsInput, ctx: ToolContext) -> dict[str, Any]:
        def run(s):
            data = s.api_metrics(args.service, args.window_seconds)
            data["series"] = data["series"][-20:]
            return data
        return call_sim(ctx, "get_api_metrics", run)

    @registry.tool(
        name="get_cpu_usage",
        description="CPU utilisation of a service: current, 5-minute average and maximum, and throttling.",
        input_model=ServiceInput, category=ToolCategory.INVESTIGATION, timeout_seconds=3,
    )
    def get_cpu_usage(args: ServiceInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "get_cpu_usage", lambda s: s.cpu_usage(args.service))

    @registry.tool(
        name="get_memory_usage",
        description="Memory utilisation of a service: current, 5-minute average, trend per minute and "
                    "OOM kills in the last 10 minutes.",
        input_model=ServiceInput, category=ToolCategory.INVESTIGATION, timeout_seconds=3,
    )
    def get_memory_usage(args: ServiceInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "get_memory_usage", lambda s: s.memory_usage(args.service))
