"""Connection settings for watching SquadSync, read from backend/.env (never from the dashboard)."""

from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings


@dataclass(frozen=True)
class SquadSyncConfig:
    api_url: str
    web_url: str | None = None
    ops_key: str | None = None
    render_api_key: str | None = None
    render_service_id: str | None = None
    vercel_token: str | None = None
    vercel_project_id: str | None = None
    vercel_team_id: str | None = None
    check_interval: float = 60.0
    deep_check_interval: float = 300.0
    cold_start_timeout: float = 75.0
    slow_ms: float = 3000.0

    @classmethod
    def from_settings(cls, s: Settings) -> SquadSyncConfig:
        strip = lambda v: v.strip().rstrip("/") if v and v.strip() else None  # noqa: E731
        return cls(api_url=strip(s.squadsync_api_url) or "", web_url=strip(s.squadsync_web_url),
                   ops_key=strip(s.squadsync_ops_key), render_api_key=strip(s.render_api_key),
                   render_service_id=strip(s.render_service_id), vercel_token=strip(s.vercel_token),
                   vercel_project_id=strip(s.vercel_project_id), vercel_team_id=strip(s.vercel_team_id),
                   check_interval=s.squadsync_check_interval_seconds,
                   deep_check_interval=s.squadsync_deep_check_interval_seconds,
                   cold_start_timeout=s.squadsync_cold_start_timeout_seconds, slow_ms=s.squadsync_slow_ms)

    @property
    def has_ops(self) -> bool:
        return bool(self.ops_key)

    @property
    def has_render(self) -> bool:
        return bool(self.render_api_key and self.render_service_id)

    @property
    def has_web(self) -> bool:
        return bool(self.web_url)

    @property
    def has_vercel(self) -> bool:
        return bool(self.vercel_token and self.vercel_project_id)

    def integrations(self) -> dict[str, dict[str, object]]:
        """What is connected, for the dashboard. Never includes secret values."""
        return {
            "api": {"connected": bool(self.api_url), "url": self.api_url},
            "ops": {"connected": self.has_ops, "needs": "SQUADSYNC_OPS_KEY (the CRON_SECRET value from Render)"},
            "render": {"connected": self.has_render, "needs": "RENDER_API_KEY and RENDER_SERVICE_ID"},
            "web": {"connected": self.has_web, "url": self.web_url, "needs": "SQUADSYNC_WEB_URL"},
            "vercel": {"connected": self.has_vercel, "needs": "VERCEL_TOKEN and VERCEL_PROJECT_ID"},
        }
