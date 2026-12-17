"""Tools for the real SquadSync deployment. Investigation tools only read; remediation tools change
the live system and go through the approval gate (low-risk ones can be auto-approved)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.targets.squadsync.causes import API, WEB
from app.targets.squadsync.clients import SquadSyncClients
from app.tools import reporting
from app.tools.registry import Permission, RiskLevel, ToolCategory, ToolContext, ToolRegistry


class NoInput(BaseModel):
    model_config = ConfigDict(extra="ignore")


class LogsInput(BaseModel):
    minutes: int = Field(default=30, ge=5, le=180, description="How far back to read")
    errors_only: bool = Field(default=True, description="Only error-looking lines")
    contains: str | None = Field(default=None, max_length=60, description="Only lines containing this text")


class MetricsInput(BaseModel):
    minutes: int = Field(default=30, ge=5, le=180)


class ApiInput(BaseModel):
    service: Literal["squadsync-api"] = Field(default=API, description="Always squadsync-api")


class WebInput(BaseModel):
    service: Literal["squadsync-web"] = Field(default=WEB, description="Always squadsync-web")


class Result(BaseModel):
    model_config = ConfigDict(extra="allow")


INVESTIGATION = [
    "check_squadsync_api", "check_squadsync_ops", "check_squadsync_web", "get_render_service",
    "get_render_logs", "get_render_metrics", "get_vercel_deployments",
]


def build_registry(clients: SquadSyncClients) -> ToolRegistry:
    reg = ToolRegistry()
    cfg = clients.cfg
    inv = {"category": ToolCategory.INVESTIGATION}
    fix = {"category": ToolCategory.REMEDIATION, "permission": Permission.WRITE, "requires_approval": True,
           "output_model": Result}

    @reg.tool(name="check_squadsync_api",
              description="Call the live SquadSync API's /api/health: reachable or not, HTTP status, response time, "
                          "whether MongoDB is connected, and whether it was asleep (cold start on Render's free plan).",
              input_model=NoInput, timeout_seconds=cfg.cold_start_timeout + 10, **inv)
    def check_api(_: NoInput, ctx: ToolContext) -> dict[str, Any]:
        return clients.api_health()

    @reg.tool(name="check_squadsync_ops",
              description="SquadSync's detailed ops check (/api/ops/health): MongoDB, Redis (Upstash), the BullMQ "
                          "match-alert queue (waiting/failed jobs and why they failed), whether the alert worker runs, "
                          "the Telegram webhook, notification channels and the last error lines.",
              input_model=NoInput, timeout_seconds=30, **inv)
    def check_ops(_: NoInput, ctx: ToolContext) -> dict[str, Any]:
        return clients.ops_health()

    @reg.tool(name="check_squadsync_web",
              description="Load the SquadSync web app on Vercel and call /api/ping through Vercel's proxy to Render. "
                          "Shows whether the site, the proxy, or both are failing.",
              input_model=NoInput, timeout_seconds=75, **inv)
    def check_web(_: NoInput, ctx: ToolContext) -> dict[str, Any]:
        return clients.web_check()

    @reg.tool(name="get_render_service",
              description="Render status of the SquadSync API: suspended or not, plan, region, and the latest deploys "
                          "with status (live, build_failed, update_failed, deactivated...), commit and how long ago.",
              input_model=NoInput, timeout_seconds=25, **inv)
    def render_service(_: NoInput, ctx: ToolContext) -> dict[str, Any]:
        return {**clients.render_service(), "deploys": clients.render_deploys()}

    @reg.tool(name="get_render_logs",
              description="Recent SquadSync API log lines from Render (errors by default), grouped into signatures. "
                          "Shows crashes, database/Redis errors, Telegram/WhatsApp/Firebase failures and deploy errors.",
              input_model=LogsInput, timeout_seconds=35, **inv)
    def render_logs(args: LogsInput, ctx: ToolContext) -> dict[str, Any]:
        return clients.render_logs(args.minutes, args.errors_only, args.contains)

    @reg.tool(name="get_render_metrics",
              description="CPU and memory of the SquadSync API on Render over the last minutes (current and max).",
              input_model=MetricsInput, timeout_seconds=30, **inv)
    def render_metrics(args: MetricsInput, ctx: ToolContext) -> dict[str, Any]:
        return clients.render_metrics(args.minutes)

    @reg.tool(name="get_vercel_deployments",
              description="Latest production deployments of the SquadSync web app on Vercel with state "
                          "(READY, ERROR, BUILDING), commit and age.",
              input_model=NoInput, timeout_seconds=25, **inv)
    def vercel_deploys(_: NoInput, ctx: ToolContext) -> dict[str, Any]:
        return {"service": WEB, "deployments": clients.vercel_deployments()}

    # ----------------------------------------------------------- remediation
    @reg.tool(name="wake_squadsync_api",
              description="Wake the SquadSync API if Render's free instance is asleep by calling /api/ping until it "
                          "answers. Harmless; fixes a sleeping instance only.",
              input_model=ApiInput, risk=RiskLevel.LOW, timeout_seconds=cfg.cold_start_timeout + 10, **fix)
    def wake(_: ApiInput, ctx: ToolContext) -> dict[str, Any]:
        r = clients.api_ping(cfg.cold_start_timeout)
        return {"service": API, "action": "wake", "answered": r["ok"], "latency_ms": r["latency_ms"],
                "error": r.get("error")}

    @reg.tool(name="reregister_telegram_webhook",
              description="Ask SquadSync to set its Telegram webhooks again (the same as on startup). Fixes a missing "
                          "webhook, so bot replies and button taps reach the server again.",
              input_model=ApiInput, risk=RiskLevel.LOW, timeout_seconds=45, **fix)
    def webhook(_: ApiInput, ctx: ToolContext) -> dict[str, Any]:
        return {"service": API, "action": "telegram_webhook", **clients.ops_telegram_webhook()}

    @reg.tool(name="retry_failed_alerts",
              description="Retry match-alert jobs that failed in the last 24 hours. Use when they failed for a "
                          "temporary reason (network, timeout); useless for wrong or expired credentials.",
              input_model=ApiInput, risk=RiskLevel.MEDIUM, timeout_seconds=45, **fix)
    def retry(_: ApiInput, ctx: ToolContext) -> dict[str, Any]:
        return {"service": API, "action": "retry_failed_alerts", **clients.ops_retry_failed()}

    @reg.tool(name="restart_render_service",
              description="Restart the SquadSync API on Render (about 1-2 minutes). Fixes a crashed or stuck process, "
                          "a stopped alert worker and dropped MongoDB/Redis connections. Does not fix bad code or config.",
              input_model=ApiInput, risk=RiskLevel.HIGH, timeout_seconds=40, idempotent=False, **fix)
    def restart(_: ApiInput, ctx: ToolContext) -> dict[str, Any]:
        return clients.render_restart()

    @reg.tool(name="rollback_render_deploy",
              description="Roll the SquadSync API back to the deploy that was live before the current one. Fixes a "
                          "release that broke the API. Takes a few minutes; Render may pause auto-deploys after it.",
              input_model=ApiInput, risk=RiskLevel.HIGH, timeout_seconds=60, idempotent=False, **fix)
    def rollback(_: ApiInput, ctx: ToolContext) -> dict[str, Any]:
        return clients.render_rollback()

    @reg.tool(name="redeploy_render_service",
              description="Deploy the latest commit of the SquadSync API again with a clean build cache. Fixes a deploy "
                          "that failed for a temporary reason (npm or network error during the build).",
              input_model=ApiInput, risk=RiskLevel.MEDIUM, timeout_seconds=40, idempotent=False, **fix)
    def redeploy(_: ApiInput, ctx: ToolContext) -> dict[str, Any]:
        return clients.render_redeploy()

    @reg.tool(name="rollback_vercel_deployment",
              description="Point the SquadSync web app back to the previous ready production deployment on Vercel "
                          "(instant). Fixes a broken front-end release.",
              input_model=WebInput, risk=RiskLevel.HIGH, timeout_seconds=40, idempotent=False, **fix)
    def vercel_rollback(_: WebInput, ctx: ToolContext) -> dict[str, Any]:
        return clients.vercel_rollback()

    reporting.register(reg)

    # Tools whose credentials are missing stay listed but switched off, with the reason.
    missing: dict[str, str] = {}
    if not cfg.has_ops:
        for n in ("check_squadsync_ops", "retry_failed_alerts", "reregister_telegram_webhook"):
            missing[n] = "Set SQUADSYNC_OPS_KEY in backend/.env"
    if not cfg.has_web:
        missing["check_squadsync_web"] = "Set SQUADSYNC_WEB_URL in backend/.env"
    if not cfg.has_render:
        for n in ("get_render_service", "get_render_logs", "get_render_metrics", "restart_render_service",
                  "rollback_render_deploy", "redeploy_render_service"):
            missing[n] = "Set RENDER_API_KEY and RENDER_SERVICE_ID in backend/.env"
    if not cfg.has_vercel:
        for n in ("get_vercel_deployments", "rollback_vercel_deployment"):
            missing[n] = "Set VERCEL_TOKEN and VERCEL_PROJECT_ID in backend/.env"
    for name, reason in missing.items():
        spec = reg.get(name)
        spec.enabled = False
        spec.unavailable_reason = reason
    return reg
