"""REST API."""

from __future__ import annotations

import asyncio
import hmac
import json
import threading
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, StreamingResponse
from sqlalchemy import select

from app.agent.state import TERMINAL_PHASES
from app.api.schemas import (
    ApprovalOut,
    DecisionIn,
    EvaluationIn,
    ExecutionOut,
    IncidentCreate,
    IncidentDetail,
    IncidentOut,
    SettingsPatch,
    TimelineEventOut,
    ToolCallOut,
    TriggerIn,
)
from app.api.security import actor_from
from app.container import Container, make_gemini, provider_name
from app.database.models import EvaluationRun
from app.database.session import session_scope
from app.incidents.repository import NotFoundError
from app.incidents.service import InvalidTransition
from app.llm.base import LLMError
from app.simulator.environment import SERVICES, SimulatorError
from app.simulator.faults import FAULT_CATALOG

router = APIRouter(prefix="/api")
PROGRESS = {"queued": 0.0, "planning": 0.08, "investigating": 0.15, "diagnosing": 0.65,
            "awaiting_approval": 0.72, "remediating": 0.8, "verifying": 0.9}


def container(request: Request) -> Container:
    return request.app.state.container


def write_guard(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    expected = request.app.state.container.settings.api_key
    if expected and not (x_api_key and hmac.compare_digest(x_api_key, expected)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or missing X-API-Key")


def _incident_out(row, model=IncidentOut, **extra) -> Any:
    st = row.state or {}
    phase = row.status
    if phase in {p.value for p in TERMINAL_PHASES}:
        progress = 1.0
    elif phase == "investigating":
        calls = len([c for c in st.get("tool_history", []) if c.get("status") != "blocked"])
        progress = min(0.6, 0.15 + 0.05 * calls)
    else:
        progress = PROGRESS.get(phase, 0.0)
    data = IncidentOut.model_validate(row).model_dump()
    data.update(current_step=st.get("current_step"), progress=round(progress, 2))
    if model is IncidentDetail:
        data.update(state=st, report=row.report, **extra)
    return model.model_validate(data)


def _not_found(what: str, ident: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} {ident} not found")


# ------------------------------------------------------------------ incidents
@router.post("/incidents", response_model=IncidentOut, status_code=201, dependencies=[Depends(write_guard)],
             tags=["incidents"])
def create_incident(body: IncidentCreate, c: Container = Depends(container)):
    if c.target is not None and body.service not in c.target.services:
        raise HTTPException(422, f"service must be one of: {', '.join(c.target.services)}")
    row = c.incidents.create(title=body.title, service=body.service, description=body.description,
                             severity=body.severity, source="manual", investigate=body.investigate)
    return _incident_out(c.repo.get(row.id))


@router.get("/incidents", response_model=list[IncidentOut], tags=["incidents"])
def list_incidents(status_: str | None = Query(default=None, alias="status"), limit: int = Query(100, le=500),
                   offset: int = Query(0, ge=0), c: Container = Depends(container)):
    return [_incident_out(r) for r in c.repo.list(status_, limit, offset)]


@router.get("/incidents/{incident_id}", response_model=IncidentDetail, tags=["incidents"])
def get_incident(incident_id: str, c: Container = Depends(container)):
    try:
        row = c.repo.get(incident_id)
    except NotFoundError:
        raise _not_found("incident", incident_id) from None
    approvals = [ApprovalOut.model_validate(a) for a in c.repo.list_approvals() if a.incident_id == incident_id]
    return _incident_out(row, IncidentDetail, approvals=approvals, running=c.worker.is_running(incident_id))


@router.post("/incidents/{incident_id}/investigate", status_code=202, dependencies=[Depends(write_guard)],
             tags=["incidents"])
def investigate(incident_id: str, c: Container = Depends(container)):
    try:
        submitted = c.incidents.investigate(incident_id)
    except NotFoundError:
        raise _not_found("incident", incident_id) from None
    except InvalidTransition as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return {"incident_id": incident_id, "submitted": submitted}


@router.get("/incidents/{incident_id}/execution", response_model=ExecutionOut, tags=["incidents"])
def execution(incident_id: str, c: Container = Depends(container)):
    try:
        st = c.repo.load_state(incident_id)
    except NotFoundError:
        raise _not_found("incident", incident_id) from None
    calls = [ToolCallOut.model_validate(t) for t in c.repo.tool_calls(incident_id)]
    return ExecutionOut(incident_id=incident_id, phase=st.phase.value, current_step=st.current_step,
                        iteration=st.iteration, running=c.worker.is_running(incident_id), provider=st.provider,
                        plan=st.plan, hypotheses=[h.model_dump() for h in st.hypotheses],
                        remediation_plan=[p.model_dump() for p in st.remediation_plan],
                        verification=st.verification, llm=st.llm.model_dump(), retries=st.retries,
                        blocked_calls=st.blocked_calls, tool_calls=calls)


@router.get("/incidents/{incident_id}/timeline", response_model=list[TimelineEventOut], tags=["incidents"])
def timeline(incident_id: str, after: int = Query(0, ge=0), c: Container = Depends(container)):
    try:
        c.repo.get(incident_id)
    except NotFoundError:
        raise _not_found("incident", incident_id) from None
    return [TimelineEventOut.model_validate(e) for e in c.repo.events(incident_id, after)]


@router.get("/incidents/{incident_id}/stream", tags=["incidents"])
async def stream(incident_id: str, request: Request, after: int = Query(0, ge=0),
                 last_event_id: str | None = Header(default=None), c: Container = Depends(container)):
    """Server-Sent Events: replays the timeline after `after` (or Last-Event-ID), then streams new events."""
    try:
        await run_in_threadpool(c.repo.get, incident_id)
    except NotFoundError:
        raise _not_found("incident", incident_id) from None
    cursor = int(last_event_id) if last_event_id and last_event_id.isdigit() else after

    async def gen():
        nonlocal cursor
        idle_polls, since_ping = 0, 0.0
        yield "retry: 2000\n\n"
        while True:
            if await request.is_disconnected():
                return
            events = await run_in_threadpool(c.repo.events, incident_id, cursor, 200)
            for e in events:
                cursor = e.id
                payload = TimelineEventOut.model_validate(e).model_dump(mode="json")
                yield f"id: {e.id}\nevent: {e.type}\ndata: {json.dumps(payload)}\n\n"
            if events:
                idle_polls, since_ping = 0, 0.0
            else:
                idle_polls += 1
                row = await run_in_threadpool(c.repo.get, incident_id)
                terminal = row.status in {p.value for p in TERMINAL_PHASES}
                if terminal and idle_polls >= 4 and not c.worker.is_running(incident_id):
                    yield f"event: end\ndata: {json.dumps({'status': row.status})}\n\n"
                    return
            await asyncio.sleep(0.5)
            since_ping += 0.5
            if since_ping >= 15:
                since_ping = 0
                yield ": ping\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ approvals
@router.get("/approvals", response_model=list[ApprovalOut], tags=["approvals"])
def list_approvals(status_: str | None = Query(default=None, alias="status"), c: Container = Depends(container)):
    return [ApprovalOut.model_validate(a) for a in c.repo.list_approvals(status_)]


def _decide(approval_id: str, approve: bool, body: DecisionIn | None, actor: str, c: Container) -> ApprovalOut:
    try:
        approval = c.approvals.decide(approval_id, approve, actor, body.note if body else None)
    except NotFoundError:
        raise _not_found("approval", approval_id) from None
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    c.worker.submit_resume_when_free(approval.incident_id)
    return ApprovalOut.model_validate(approval)


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalOut, dependencies=[Depends(write_guard)],
             tags=["approvals"])
def approve(approval_id: str, body: DecisionIn | None = None, x_actor: str | None = Header(default=None),
            c: Container = Depends(container)):
    return _decide(approval_id, True, body, actor_from(x_actor), c)


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalOut, dependencies=[Depends(write_guard)],
             tags=["approvals"])
def reject(approval_id: str, body: DecisionIn | None = None, x_actor: str | None = Header(default=None),
           c: Container = Depends(container)):
    return _decide(approval_id, False, body, actor_from(x_actor), c)


# ---------------------------------------------------------------------- tools
@router.get("/tools", tags=["tools"])
def tools(c: Container = Depends(container)):
    stats = c.repo.tool_stats()
    out = []
    for t in c.registry.all():
        d = t.describe()
        d["stats"] = stats.get(t.name, {"calls": 0, "success": 0, "failure": 0, "blocked": 0, "avg_duration_ms": 0})
        out.append(d)
    return out


# -------------------------------------------------------------------- metrics
@router.get("/metrics", tags=["metrics"])
def metrics(c: Container = Depends(container)):
    stats = c.repo.stats()
    simulated = c.target is None or c.target.name == "simulator"
    health = {s: c.simulator.service_health(s) for s in SERVICES} if simulated else {}
    recent = [TimelineEventOut.model_validate(e).model_dump(mode="json") for e in c.repo.recent_events(25)]
    with session_scope(c.session_factory) as s:
        latest = s.scalars(select(EvaluationRun).where(EvaluationRun.status == "done")
                           .order_by(EvaluationRun.started_at.desc()).limit(1)).first()
        latest_eval = {"id": latest.id, "provider": latest.provider, "summary": latest.summary} if latest else None
    tool_stats = c.repo.tool_stats()
    calls = sum(v["calls"] for v in tool_stats.values())
    return {"incidents": stats, "services": health, "recent_activity": recent, "latest_evaluation": latest_eval,
            "tools": {"total_calls": calls, "success": sum(v["success"] for v in tool_stats.values()),
                      "blocked": sum(v["blocked"] for v in tool_stats.values())},
            "provider": provider_name(c.config.get(), c.settings),
            "target": c.target.name if c.target else "simulator"}


# --------------------------------------------------------------------- target
@router.get("/target", tags=["target"])
def target_status(c: Container = Depends(container)):
    """What Sentinel watches, which integrations are connected (never secret values) and the latest check."""
    t = c.target
    if t is None:
        return {"name": "simulator", "label": "Simulated microservices", "services": list(SERVICES)}
    return {"name": t.name, "label": t.label, "services": t.services, **t.status()}


@router.post("/target/check", dependencies=[Depends(write_guard)], tags=["target"])
async def target_check(request: Request, c: Container = Depends(container)):
    """Run every check now (including the deep ones) and open incidents for anything wrong."""
    t = c.target
    if t is None or t.name == "simulator":
        raise HTTPException(409, "the simulator is checked continuously")
    monitor = getattr(request.app.state, "monitor", None)

    def run() -> int:
        t.monitor._last_deep = 0.0
        if monitor is not None and c.config.get().auto_detect_incidents:
            return len(monitor.check_once())
        t.evaluate()
        return 0
    opened = await run_in_threadpool(run)
    return {"opened_incidents": opened, **target_status(c)}


# ------------------------------------------------------------------ simulator
@router.get("/simulator/scenarios", tags=["simulator"])
def scenarios():
    return [{"fault_type": ft.value, "label": i.label, "description": i.description,
             "default_service": i.default_service, "auto_fixable": bool(i.fixed_by)}
            for ft, i in FAULT_CATALOG.items()]


@router.get("/simulator/state", tags=["simulator"])
def simulator_state(c: Container = Depends(container)):
    return c.simulator.snapshot()


@router.get("/simulator/logs", tags=["simulator"])
def simulator_logs(service: str = Query("orders-api"), level: str | None = None, limit: int = Query(80, le=300),
                   c: Container = Depends(container)):
    if service not in SERVICES:
        raise HTTPException(422, f"unknown service {service}")
    return c.simulator.get_logs(service, level, 600, limit)


@router.post("/simulator/trigger", status_code=201, dependencies=[Depends(write_guard)], tags=["simulator"])
def trigger(body: TriggerIn, x_actor: str | None = Header(default=None), c: Container = Depends(container)):
    if c.target is not None and c.target.name != "simulator":
        raise HTTPException(409, f"Sentinel is watching {c.target.label}; the simulator is off")
    try:
        fault = c.simulator.trigger(body.fault_type, body.service, body.intensity, body.params)
    except SimulatorError as exc:
        raise HTTPException(422, str(exc)) from None
    c.repo.audit(actor_from(x_actor), "simulator.trigger", fault.id,
                 {"fault_type": fault.type.value, "service": fault.service, "intensity": fault.intensity})
    return {"id": fault.id, "fault_type": fault.type.value, "service": fault.service, "intensity": fault.intensity}


@router.post("/simulator/reset", dependencies=[Depends(write_guard)], tags=["simulator"])
def reset(x_actor: str | None = Header(default=None), c: Container = Depends(container)):
    c.simulator.reset()
    c.repo.audit(actor_from(x_actor), "simulator.reset", "simulator", {})
    return {"status": "reset"}


# -------------------------------------------------------------------- reports
@router.get("/reports/{incident_id}", tags=["reports"])
def report(incident_id: str, format: str = Query("json", pattern="^(json|markdown)$"),
           c: Container = Depends(container)):
    try:
        row = c.repo.get(incident_id)
    except NotFoundError:
        raise _not_found("incident", incident_id) from None
    if not row.report:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "report not available yet (incident still open)")
    if format == "markdown":
        return PlainTextResponse(row.report.get("markdown", ""), media_type="text/markdown")
    return row.report


# ------------------------------------------------------------------- settings
@router.get("/settings", tags=["settings"])
def get_settings(c: Container = Depends(container)):
    cfg = c.config.get()
    return {"config": cfg.model_dump(), "effective_provider": provider_name(cfg, c.settings),
            "gemini_key_configured": bool(c.settings.gemini_api_key),
            "gemini_key_hint": (f"…{c.settings.gemini_api_key[-4:]}" if c.settings.gemini_api_key else None),
            "database": c.settings.database_url.split("://")[0], "redis": bool(c.settings.redis_url),
            "target": {"name": c.target.name if c.target else "simulator",
                       "label": c.target.label if c.target else "Simulated microservices",
                       "services": c.target.services if c.target else list(SERVICES)},
            "tools": [t.name for t in c.registry.all()]}


@router.put("/settings", dependencies=[Depends(write_guard)], tags=["settings"])
def update_settings(patch: SettingsPatch, x_actor: str | None = Header(default=None),
                    c: Container = Depends(container)):
    values = patch.model_dump(exclude_none=True)
    unknown = [t for t in values.get("disabled_tools", []) if not c.registry.has(t)]
    if unknown:
        raise HTTPException(422, f"unknown tools: {', '.join(unknown)}")
    c.config.update(values)
    c.repo.audit(actor_from(x_actor), "settings.update", "runtime_config", values)
    return get_settings(c)


@router.post("/settings/test-llm", tags=["settings"])
def test_llm(c: Container = Depends(container)):
    """Make one small real request to the configured model and report latency or a clear error."""
    cfg = c.config.get()
    base = {"provider": provider_name(cfg, c.settings), "configured_model": cfg.gemini_model,
            "fallback_models": cfg.gemini_fallback_models, "thinking_level": cfg.gemini_thinking_level}
    if not c.settings.gemini_api_key:
        return {**base, "ok": False, "error": "GEMINI_API_KEY is not set in backend/.env (restart after adding it)."}
    factory = c.extras.get("gemini_factory", make_gemini)
    try:
        result = factory(cfg, c.settings).ping()
    except LLMError as exc:
        return {**base, "ok": False, "error": str(exc)}
    except Exception as exc:  # network/config problems must still produce a readable answer
        return {**base, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    used = result.get("model")
    note = (f"Main model did not answer; the fallback {used} did." if used and used != cfg.gemini_model else None)
    return {**base, **result, "note": note}


@router.get("/audit", tags=["settings"])
def audit(limit: int = Query(100, le=500), c: Container = Depends(container)):
    return [{"id": a.id, "actor": a.actor, "action": a.action, "target": a.target, "details": a.details,
             "created_at": a.created_at} for a in c.repo.audit_log(limit)]


# ----------------------------------------------------------------- evaluation
@router.post("/evaluation/run", status_code=202, dependencies=[Depends(write_guard)], tags=["evaluation"])
def run_evaluation(body: EvaluationIn, c: Container = Depends(container)):
    from app.evaluation.runner import run_benchmark

    cfg = c.config.get()
    if body.provider:
        cfg = cfg.model_copy(update={"llm_provider": body.provider})
    prov = provider_name(cfg, c.settings)
    with session_scope(c.session_factory) as s:
        running = s.scalars(select(EvaluationRun).where(EvaluationRun.status == "running")).first()
        if running:
            raise HTTPException(409, f"evaluation {running.id} is already running")
        row = EvaluationRun(id="EVAL-" + datetime.now(UTC).strftime("%m%d%H%M%S"), provider=prov,
                            model=cfg.gemini_model if prov == "gemini" else None, status="running")
        s.add(row)
        run_id = row.id

    def work() -> None:
        partial: list[dict[str, Any]] = []

        def progress(i, n, r):
            from dataclasses import asdict
            partial.append(asdict(r))
            with session_scope(c.session_factory) as s2:
                er = s2.get(EvaluationRun, run_id)
                er.results = list(partial)
                er.summary = {"progress": i, "total": n}

        try:
            result = run_benchmark(c.settings, cfg, body.scenario_ids, progress=progress)
            with session_scope(c.session_factory) as s2:
                er = s2.get(EvaluationRun, run_id)
                er.status, er.summary, er.results = "done", result["summary"], result["results"]
                er.finished_at = datetime.now(UTC)
        except Exception as exc:
            with session_scope(c.session_factory) as s2:
                er = s2.get(EvaluationRun, run_id)
                er.status, er.summary = "error", {"error": str(exc)}
                er.finished_at = datetime.now(UTC)

    threading.Thread(target=work, daemon=True, name=f"eval-{run_id}").start()
    c.repo.audit("api", "evaluation.start", run_id, {"provider": prov})
    return {"id": run_id, "provider": prov, "status": "running"}


@router.get("/evaluation/runs", tags=["evaluation"])
def evaluation_runs(c: Container = Depends(container)):
    with session_scope(c.session_factory) as s:
        rows = list(s.scalars(select(EvaluationRun).order_by(EvaluationRun.started_at.desc()).limit(20)))
        return [{"id": r.id, "provider": r.provider, "model": r.model, "status": r.status, "summary": r.summary,
                 "started_at": r.started_at, "finished_at": r.finished_at} for r in rows]


@router.get("/evaluation/runs/{run_id}", tags=["evaluation"])
def evaluation_run(run_id: str, c: Container = Depends(container)):
    with session_scope(c.session_factory) as s:
        r = s.get(EvaluationRun, run_id)
        if r is None:
            raise _not_found("evaluation run", run_id)
        return {"id": r.id, "provider": r.provider, "model": r.model, "status": r.status, "summary": r.summary,
                "results": r.results, "started_at": r.started_at, "finished_at": r.finished_at}


@router.get("/scenarios", tags=["evaluation"])
def benchmark_scenarios():
    from app.evaluation.scenarios import SCENARIOS
    return [{"id": s.id, "name": s.name, "fault": s.fault, "service": s.service,
             "expected_root_cause": s.expected_root_cause, "expected_outcome": s.expected_outcome}
            for s in SCENARIOS]
