"""Log tools."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.tools.common import ServiceName, call_sim
from app.tools.registry import ToolCategory, ToolContext, ToolRegistry


class AppLogsInput(BaseModel):
    service: ServiceName
    level: Literal["INFO", "WARN", "ERROR"] | None = Field(default=None, description="Filter by level")
    since_seconds: int = Field(default=300, ge=10, le=3600)
    limit: int = Field(default=40, ge=1, le=200)
    contains: str | None = Field(default=None, max_length=80, description="Only lines containing this text")


class ErrorLogsInput(BaseModel):
    service: ServiceName
    since_seconds: int = Field(default=600, ge=10, le=3600)
    limit: int = Field(default=15, ge=1, le=100)


def register(registry: ToolRegistry) -> None:
    @registry.tool(
        name="get_application_logs",
        description="Raw application log lines for a service, optionally filtered by level or text. "
                    "Includes INFO and WARN lines that error summaries omit.",
        input_model=AppLogsInput, category=ToolCategory.INVESTIGATION, timeout_seconds=4,
    )
    def get_application_logs(args: AppLogsInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "get_application_logs", lambda s: s.get_logs(
            args.service, args.level, args.since_seconds, args.limit, args.contains))

    @registry.tool(
        name="get_error_logs",
        description="Error and warning summary for a service: counts, the most frequent error "
                    "signatures with their share, top warnings and a sample of recent error lines.",
        input_model=ErrorLogsInput, category=ToolCategory.INVESTIGATION, timeout_seconds=4,
    )
    def get_error_logs(args: ErrorLogsInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "get_error_logs", lambda s: s.error_logs(args.service, args.since_seconds, args.limit))
