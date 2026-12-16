"""Remediation tools. All of them change the system, are classified as risky and require an
approved approval record before the executor will run them."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from app.tools.common import call_sim
from app.tools.health import ServiceInput
from app.tools.registry import Permission, RiskLevel, ToolCategory, ToolContext, ToolRegistry


class RemediationResult(BaseModel):
    model_config = ConfigDict(extra="allow")
    service: str


def register(registry: ToolRegistry) -> None:
    @registry.tool(
        name="restart_service",
        description="Rolling restart of all replicas of a service. Releases leaked connections and memory "
                    "and kills runaway processes. Does not fix code bugs from a bad release.",
        input_model=ServiceInput, category=ToolCategory.REMEDIATION, permission=Permission.WRITE,
        risk=RiskLevel.HIGH, requires_approval=True, timeout_seconds=10, output_model=RemediationResult,
    )
    def restart_service(args: ServiceInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "restart_service", lambda s: s.restart_service(args.service), flaky=False)

    @registry.tool(
        name="clear_application_cache",
        description="Flush the application cache namespace of a service in Redis. Fixes stale or "
                    "inconsistent cached data; causes a temporary cache-miss spike.",
        input_model=ServiceInput, category=ToolCategory.REMEDIATION, permission=Permission.WRITE,
        risk=RiskLevel.MEDIUM, requires_approval=True, timeout_seconds=8, output_model=RemediationResult,
    )
    def clear_application_cache(args: ServiceInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "clear_application_cache", lambda s: s.clear_cache(args.service), flaky=False)

    @registry.tool(
        name="rollback_deployment",
        description="Roll a service back to the version before its latest deployment. Fixes regressions "
                    "introduced by a release.",
        input_model=ServiceInput, category=ToolCategory.REMEDIATION, permission=Permission.WRITE,
        risk=RiskLevel.HIGH, requires_approval=True, timeout_seconds=10, output_model=RemediationResult,
    )
    def rollback_deployment(args: ServiceInput, ctx: ToolContext) -> dict[str, Any]:
        return call_sim(ctx, "rollback_deployment", lambda s: s.rollback_deployment(args.service), flaky=False)
