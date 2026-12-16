"""Incident report tool."""

from typing import Any

from pydantic import BaseModel, Field

from app.tools.registry import ToolCategory, ToolContext, ToolError, ToolRegistry


class ReportInput(BaseModel):
    incident_id: str = Field(min_length=3, max_length=32)


def register(registry: ToolRegistry) -> None:
    @registry.tool(
        name="generate_incident_report",
        description="Build the final incident report from the saved incident state: timeline, evidence, "
                    "root cause, actions taken and verification result.",
        input_model=ReportInput, category=ToolCategory.REPORTING, timeout_seconds=5,
    )
    def generate_incident_report(args: ReportInput, ctx: ToolContext) -> dict[str, Any]:
        builder = ctx.extras.get("report_builder")
        if builder is None:
            raise ToolError("report builder not available in this context")
        if ctx.incident_id and args.incident_id != ctx.incident_id:
            raise ToolError("can only report on the incident being handled")
        return builder(args.incident_id)
