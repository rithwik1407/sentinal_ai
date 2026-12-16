"""Database and deployment inspection tools."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.tools.common import ServiceName, call_sim
from app.tools.registry import ToolCategory, ToolContext, ToolRegistry


class DatabaseInput(BaseModel):
    database: Literal["orders-db"] = "orders-db"


class DeploymentsInput(BaseModel):
    service: ServiceName | None = Field(default=None, description="Limit to one service; omit for all")
    hours: float = Field(default=24, gt=0, le=168)


def register(registry: ToolRegistry) -> None:
    @registry.tool(
        name="get_database_status",
        description="PostgreSQL status: connection pool usage, clients waiting, connections per service, "
                    "pool timeouts in the last 5 minutes and query latency.",
        input_model=DatabaseInput, category=ToolCategory.INVESTIGATION, timeout_seconds=3,
    )
    def get_database_status(args: DatabaseInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "get_database_status", lambda s: s.database_status(args.database))

    @registry.tool(
        name="inspect_recent_deployments",
        description="Recent deployments and rollbacks: version, previous version, author, change "
                    "description and how many minutes ago.",
        input_model=DeploymentsInput, category=ToolCategory.INVESTIGATION, timeout_seconds=3,
    )
    def inspect_recent_deployments(args: DeploymentsInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "inspect_recent_deployments", lambda s: s.recent_deployments(args.service, args.hours))
