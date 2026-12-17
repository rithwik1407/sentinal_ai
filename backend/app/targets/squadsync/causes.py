"""Root causes Sentinel can identify in SquadSync, and the fix (if any) it may propose for each."""

from __future__ import annotations

API = "squadsync-api"
WEB = "squadsync-web"
SERVICES = [API, WEB]

CAUSES: dict[str, str] = {
    "api_asleep": "The Render free instance was asleep (cold start) and answered only after waking up",
    "api_down": "The SquadSync API is not answering (crashed or stuck process)",
    "bad_deploy": "A recent Render deploy broke the API",
    "deploy_failed": "The latest Render deploy failed to build or start; the previous version is still serving",
    "deploy_failed_transient": "The latest Render deploy failed for a temporary reason (network or npm error during the build)",
    "render_suspended": "The Render service is suspended",
    "database_down": "MongoDB Atlas is disconnected from the API",
    "database_config": "MongoDB refuses the connection (MONGODB_URI, password or Atlas network access)",
    "redis_down": "Redis (Upstash) is not answering, so match alerts cannot be queued or sent",
    "redis_quota": "The Upstash Redis free request limit is used up",
    "worker_stopped": "The alert worker inside the API stopped, so match alerts are not sent",
    "alerts_failing_transient": "Match alert jobs failed because of temporary network errors",
    "alerts_failing_credentials": "Match alerts fail because a Telegram, WhatsApp or Firebase credential is wrong or expired",
    "telegram_webhook": "The Telegram webhook is missing or failing, so bot replies and button taps never arrive",
    "frontend_down": "The live Vercel deployment of the SquadSync web app is broken",
    "web_deploy_failed": "The latest Vercel deployment failed; the previous version is still serving",
    "proxy_broken": "Vercel's /api proxy to Render is failing while the API itself is up",
    "slow_api": "The API answers slowly while awake",
    "unknown": "No clear root cause in the evidence",
}

# Which remediation tool fixes each cause. None = needs a person (config, quota, code fix).
REMEDIATION: dict[str, str | None] = {
    "api_asleep": "wake_squadsync_api",
    "api_down": "restart_render_service",
    "bad_deploy": "rollback_render_deploy",
    "deploy_failed": None,
    "deploy_failed_transient": "redeploy_render_service",
    "render_suspended": None,
    "database_down": "restart_render_service",
    "database_config": None,
    "redis_down": "restart_render_service",
    "redis_quota": None,
    "worker_stopped": "restart_render_service",
    "alerts_failing_transient": "retry_failed_alerts",
    "alerts_failing_credentials": None,
    "telegram_webhook": "reregister_telegram_webhook",
    "frontend_down": "rollback_vercel_deployment",
    "web_deploy_failed": None,
    "proxy_broken": None,
    "slow_api": "restart_render_service",
    "unknown": None,
}

WEB_CAUSES = {"frontend_down", "web_deploy_failed", "proxy_broken"}

# What a person should do when Sentinel cannot fix the cause itself.
HUMAN_ACTION: dict[str, str] = {
    "deploy_failed": "Open the failed deploy's logs on Render, fix the build error and push again.",
    "render_suspended": "Resume the service in the Render dashboard (free plans suspend after the monthly hours run out).",
    "database_config": "Check MONGODB_URI on Render and that MongoDB Atlas > Network Access allows 0.0.0.0/0.",
    "redis_quota": "Upstash's free request limit is used up: wait for the reset or upgrade, then restart the API.",
    "alerts_failing_credentials": "Renew the token named in the error (Telegram bot token, WhatsApp token or Firebase key) on Render.",
    "web_deploy_failed": "Open the failed deployment on Vercel, fix the build and push again.",
    "proxy_broken": "Check the /api rewrite in client/vercel.json points at the current Render URL.",
    "unknown": "Look at the evidence above; nothing matched a known SquadSync failure.",
}
