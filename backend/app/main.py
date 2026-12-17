"""FastAPI application entry point.

    python -m app.main            # or: uvicorn app.main:app --reload
"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.staticfiles import StaticFiles

from app.api.routes import router
from app.api.security import RateLimitMiddleware
from app.config import Settings, get_settings
from app.container import Container, build_container
from app.incidents.detection import AlertMonitor
from app.observability.logging import setup_logging
from app.observability.tracing import setup_tracing
from app.simulator.environment import SERVICES

log = logging.getLogger("sentinel")


def create_app(settings: Settings | None = None, container: Container | None = None,
               start_background: bool = True) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        c = container or build_container(settings)
        app.state.container = c
        monitor = None
        stop = threading.Event()
        if start_background:
            def open_incident(alert):
                cfg = c.config.get()
                c.incidents.create(title=alert.title, service=alert.service, description=alert.description,
                                   severity=alert.severity, source="alert", investigate=cfg.auto_investigate)
            target = c.target
            real = target is not None and target.name != "simulator"
            if real:
                clear_simulated_history(c)
            monitor = AlertMonitor(target.evaluate if target else c.simulator, open_incident, c.repo.has_open_incident,
                                   enabled=lambda: c.config.get().auto_detect_incidents,
                                   interval=target.monitor.cfg.check_interval if real else settings.detection_interval_seconds,
                                   should_open=target.should_open if target else None)
            monitor.start()
            app.state.monitor = monitor

            def gauges():
                while not stop.wait(5):
                    try:
                        if real:
                            c.metrics.active_incidents.set(c.repo.stats()["active"])
                            continue
                        for s in SERVICES:
                            h = c.simulator.service_health(s)
                            c.metrics.service_error_rate.labels(s).set(h["error_rate_pct"])
                            c.metrics.service_p95.labels(s).set(h["p95_latency_ms"])
                            c.metrics.service_cpu.labels(s).set(c.simulator.cpu_usage(s)["cpu_pct_current"])
                        c.metrics.active_incidents.set(c.repo.stats()["active"])
                    except Exception:
                        log.exception("gauge update failed")
            threading.Thread(target=gauges, daemon=True, name="gauges").start()
        log.info("Sentinel started", extra={"provider": settings.resolved_provider,
                                            "target": c.target.name if c.target else "simulator",
                                            "database": settings.database_url.split("://")[0]})
        yield
        stop.set()
        if monitor:
            monitor.stop()
        c.worker.shutdown()

    app = FastAPI(title="Sentinel API", version="1.0.0", lifespan=lifespan,
                  description="Autonomous AI SRE agent harness: incidents, tools, approvals, simulator, evaluation.")
    app.add_middleware(RateLimitMiddleware, limit_per_minute=settings.rate_limit_per_minute,
                       redis_url=settings.redis_url)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_credentials=False,
                       allow_methods=["*"], allow_headers=["*"])
    app.include_router(router)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"detail": "validation error", "errors": [
            {"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]})

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        log.exception("unhandled error")
        return JSONResponse(status_code=500, content={"detail": "internal server error"})

    @app.get("/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    @app.get("/metrics", include_in_schema=False)
    def prometheus(request: Request):
        reg = request.app.state.container.metrics.registry
        return Response(generate_latest(reg), media_type=CONTENT_TYPE_LATEST)

    setup_tracing(app, settings.otel_exporter_otlp_endpoint, settings.otel_service_name)
    if settings.serve_frontend:
        mount_frontend(app, Path(settings.frontend_dist))
    return app


SIM_HISTORY_KEY = "simulated_history_cleared"


def clear_simulated_history(c: Container) -> None:
    """When Sentinel first runs against a real system, remove the old simulated demo incidents once."""
    from app.database.models import AppSetting
    from app.database.session import session_scope
    with session_scope(c.session_factory) as s:
        if s.get(AppSetting, SIM_HISTORY_KEY) is not None:
            return
    removed = c.repo.delete_incidents_for_services(list(SERVICES))
    with session_scope(c.session_factory) as s:
        s.add(AppSetting(key=SIM_HISTORY_KEY, value={"removed": removed}))
    if removed:
        log.info("removed %d simulated incidents (now watching %s)", removed, c.target.label if c.target else "")


API_PREFIXES = ("api/", "api", "metrics", "health", "docs", "redoc", "openapi.json")


def mount_frontend(app: FastAPI, dist: Path) -> bool:
    """Serve the built React dashboard from the API process (no separate web server needed).
    Unknown paths return index.html so client-side routes like /incidents/INC-1 work on reload."""
    index = dist / "index.html"
    if not index.is_file():
        log.info("dashboard build not found at %s; serving the API only (run: python run.py build)", dist)
        return False
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
    root = dist.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith(API_PREFIXES):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        candidate = (root / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    log.info("serving dashboard from %s", dist)
    return True


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=False)
