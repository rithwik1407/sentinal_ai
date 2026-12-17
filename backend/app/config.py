"""Application configuration.

Everything is read from environment variables (or a local .env file). Secrets such as
the Gemini API key are never hardcoded. Defaults are chosen so that Sentinel runs on a
laptop with no Docker, no Postgres and no Redis: SQLite + in-memory fallbacks.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    app_name: str = "Sentinel"
    environment: str = "development"
    log_level: str = "INFO"

    # Storage. SQLite by default; set DATABASE_URL=postgresql+psycopg://... for Postgres.
    database_url: str = "sqlite:///./sentinel.db"
    auto_migrate: bool = True
    # The backend serves the built dashboard (frontend/dist) on the same port, so one process runs everything.
    serve_frontend: bool = True
    frontend_dist: str = str(Path(__file__).resolve().parents[2] / "frontend" / "dist")
    # Optional. When set, used for distributed rate limiting.
    redis_url: str | None = None

    # LLM provider: "auto" uses Gemini when a key is configured, else the rule-based planner.
    llm_provider: str = "auto"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.8-flash"
    # Comma-separated models tried in order if the main one times out or is unavailable.
    gemini_fallback_models: str = "gemini-3.5-flash-lite"
    # minimal | low | medium | high | off. Lower is much faster; "low" is plenty for tool selection.
    gemini_thinking_level: str = "low"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_timeout_seconds: float = 25.0
    gemini_max_retries: int = 1
    # Optional pacing for free-tier keys: max requests per minute per model (0 = no pacing).
    gemini_max_rpm: int = 0
    # Wait up to this many seconds when Google says "retry in N s"; longer waits switch to the fallback model.
    gemini_max_quota_wait_seconds: float = 20.0
    llm_fallback_to_rule_based: bool = True
    # After this many failed model calls in one incident, the rest of the incident uses the playbook.
    llm_max_consecutive_failures: int = 1
    # Optional pricing (USD per 1M tokens) so evaluation can report cost.
    llm_input_price_per_mtok: float | None = None
    llm_output_price_per_mtok: float | None = None

    # Agent limits.
    max_iterations: int = Field(default=12, ge=1, le=50)
    max_tool_retries: int = Field(default=2, ge=0, le=5)
    retry_base_delay_seconds: float = 0.2
    retry_max_delay_seconds: float = 2.0
    default_tool_timeout_seconds: float = 5.0
    max_remediation_attempts: int = Field(default=2, ge=1, le=5)
    max_consecutive_blocked_calls: int = 3
    incident_timeout_seconds: float = 600.0

    # Verification of recovery.
    verification_checks: int = 3
    verification_interval_seconds: float = 3.0

    # Simulation.
    sim_tool_failure_rate: float = 0.05
    sim_seed: int | None = None
    auto_detect_incidents: bool = True
    auto_investigate: bool = True
    detection_interval_seconds: float = 5.0

    # What Sentinel watches: "simulator" (built-in demo services), "squadsync" (the real SquadSync
    # deployment) or "auto" (squadsync when SQUADSYNC_API_URL is set, else the simulator).
    sentinel_target: str = "auto"
    squadsync_api_url: str | None = None          # e.g. https://squadsync-api-hx9f.onrender.com
    squadsync_web_url: str | None = None          # e.g. https://<your-app>.vercel.app
    squadsync_ops_key: str | None = None          # the CRON_SECRET value from Render (for /api/ops)
    render_api_key: str | None = None             # Render > Account settings > API keys
    render_service_id: str | None = None          # srv-... (from the service URL on Render)
    vercel_token: str | None = None               # Vercel > Account settings > Tokens
    vercel_project_id: str | None = None          # prj_... (Vercel project > Settings > General)
    vercel_team_id: str | None = None             # only for projects owned by a Vercel team
    squadsync_check_interval_seconds: float = Field(default=60.0, ge=15, le=3600)
    squadsync_deep_check_interval_seconds: float = Field(default=300.0, ge=60, le=86400)
    squadsync_cold_start_timeout_seconds: float = Field(default=75.0, ge=10, le=180)
    squadsync_slow_ms: float = Field(default=3000.0, ge=200, le=60000)

    # API.
    api_key: str | None = None  # when set, mutating endpoints require X-API-Key
    rate_limit_per_minute: int = 300
    cors_origins: str = "http://localhost:5173"
    worker_threads: int = 4

    # Observability.
    otel_exporter_otlp_endpoint: str | None = None
    otel_service_name: str = "sentinel-backend"

    @field_validator("database_url")
    @classmethod
    def _sqlalchemy_driver(cls, v: str) -> str:
        """Hosting providers hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the psycopg driver."""
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def resolved_provider(self) -> str:
        if self.llm_provider == "auto":
            return "gemini" if self.gemini_api_key else "rule_based"
        return self.llm_provider


@lru_cache
def get_settings() -> Settings:
    return Settings()
