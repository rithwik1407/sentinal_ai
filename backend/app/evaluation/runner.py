"""Benchmark runner.

Each scenario runs in its own sandbox: a fresh in-memory database, a seeded simulator and a
virtual clock (so time-dependent behaviour is real but the run is fast). The fault is injected,
an incident is opened from the alert (or a user report), and the full agent loop runs, including
the approval gate. In the benchmark, approvals are granted by an actor named
"evaluation-harness" so the run can complete unattended; that actor is recorded in the results.

Every run is reported, including failures and crashes. Nothing is filtered.
"""

from __future__ import annotations

import json
import logging
import time
import traceback
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.agent.config import RuntimeConfig
from app.config import Settings
from app.container import build_container, provider_name
from app.evaluation.scenarios import SCENARIOS, Scenario
from app.incidents.detection import evaluate as evaluate_alerts
from app.observability.metrics import AgentMetrics
from app.simulator.clock import VirtualClock
from app.simulator.environment import SimulatedEnvironment

log = logging.getLogger("sentinel.evaluation")


@dataclass
class ScenarioResult:
    scenario_id: str
    name: str
    expected_root_cause: str
    predicted_root_cause: str | None
    root_cause_correct: bool
    first_diagnosis_correct: bool
    expected_outcome: str
    outcome: str
    outcome_correct: bool
    investigation_success: bool
    remediation_success: bool | None
    tool_selection_recall: float
    tools_missing: list[str]
    tool_calls: int
    blocked_calls: int
    retries: int
    remediation_attempts: int
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    avg_llm_latency_ms: float | None
    resolution_seconds: float | None
    wall_seconds: float
    confidence: float | None
    error: str | None = None


def run_scenario(sc: Scenario, settings: Settings, cfg: RuntimeConfig, seed: int) -> ScenarioResult:
    started = time.perf_counter()
    clock = VirtualClock()
    sim = SimulatedEnvironment(clock, seed=seed, tool_failure_rate=cfg.sim_tool_failure_rate)
    c = build_container(settings, database_url="sqlite://", clock=clock, simulator=sim, migrate=False,
                        metrics=AgentMetrics.noop(), auto_approve_actor="evaluation-harness",
                        seconds_per_tool_call=2.0, runtime_config=cfg, persist_config=False)
    try:
        sim.trigger(sc.fault, sc.service, sc.intensity, sc.params)
        clock.advance(sc.warmup_seconds)
        alerts = [a for a in evaluate_alerts(sim) if a.service == sc.service]
        if alerts:
            title, description, severity = alerts[0].title, alerts[0].description, alerts[0].severity
        else:
            title = f"{sc.service}: user-reported problem"
            description, severity = sc.report or "Users report errors.", "SEV-3"
        inc = c.incidents.create(title=title, service=sc.service, description=description, severity=severity,
                                 source="benchmark")
        c.runtime.start(inc.id)
        st = c.repo.load_state(inc.id)
        called = {t.tool for t in st.tool_history if t.status == "success"}
        missing = sorted(sc.required_tools - called)
        predicted = st.root_cause
        rc_ok = predicted == sc.expected_root_cause
        outcome = st.phase.value
        outcome_ok = outcome == sc.expected_outcome
        remediation_success = None
        if sc.expected_outcome == "resolved":
            remediation_success = outcome == "resolved" and not sim.ground_truth()
        resolution = (st.finished_at - st.started_at) if st.finished_at and st.started_at else None
        return ScenarioResult(
            sc.id, sc.name, sc.expected_root_cause, predicted, rc_ok,
            st.initial_root_cause == sc.expected_root_cause, sc.expected_outcome, outcome, outcome_ok,
            rc_ok and outcome_ok, remediation_success,
            round(1 - len(missing) / len(sc.required_tools), 3) if sc.required_tools else 1.0, missing,
            len([t for t in st.tool_history if t.status != "blocked"]), st.blocked_calls, st.retries,
            st.remediation_attempts, st.llm.calls, st.llm.prompt_tokens, st.llm.completion_tokens,
            round(st.llm.latency_ms_total / st.llm.calls, 1) if st.llm.calls else None,
            round(resolution, 1) if resolution is not None else None,
            round(time.perf_counter() - started, 2),
            st.hypotheses[0].confidence if st.hypotheses else None)
    except Exception as exc:  # a crash is a failed run, not a skipped one
        log.exception("scenario %s crashed", sc.id)
        return ScenarioResult(sc.id, sc.name, sc.expected_root_cause, None, False, False, sc.expected_outcome, "crashed",
                              False, False, False if sc.expected_outcome == "resolved" else None, 0.0,
                              sorted(sc.required_tools), 0, 0, 0, 0, 0, 0, 0, None, None,
                              round(time.perf_counter() - started, 2), None,
                              error=f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}")
    finally:
        c.worker.shutdown()
        c.engine.dispose()


def summarize(results: list[ScenarioResult], settings: Settings, cfg: RuntimeConfig) -> dict[str, Any]:
    n = len(results)

    def rate(xs: list[bool]) -> float | None:
        return round(sum(xs) / len(xs), 3) if xs else None

    def avg(xs: list[float]) -> float | None:
        xs = [x for x in xs if x is not None]
        return round(sum(xs) / len(xs), 2) if xs else None

    prompt = sum(r.prompt_tokens for r in results)
    completion = sum(r.completion_tokens for r in results)
    cost = None
    if settings.llm_input_price_per_mtok is not None and settings.llm_output_price_per_mtok is not None:
        cost = round(prompt / 1e6 * settings.llm_input_price_per_mtok
                     + completion / 1e6 * settings.llm_output_price_per_mtok, 4)
    resolved = [r for r in results if r.outcome == "resolved"]
    return {
        "scenarios": n,
        "provider": provider_name(cfg, settings),
        "model": cfg.gemini_model if provider_name(cfg, settings) == "gemini" else None,
        "investigation_success_rate": rate([r.investigation_success for r in results]),
        "root_cause_accuracy": rate([r.root_cause_correct for r in results]),
        "first_diagnosis_accuracy": rate([r.first_diagnosis_correct for r in results]),
        "first_attempt_fix_rate": rate([r.remediation_attempts == 1 and r.outcome == "resolved"
                                        for r in results if r.expected_outcome == "resolved"]),
        "outcome_accuracy": rate([r.outcome_correct for r in results]),
        "remediation_success_rate": rate([r.remediation_success for r in results if r.remediation_success is not None]),
        "tool_selection_accuracy": avg([r.tool_selection_recall for r in results]),
        "avg_resolution_seconds": avg([r.resolution_seconds for r in resolved]),
        "avg_tool_calls": avg([r.tool_calls for r in results]),
        "total_retries": sum(r.retries for r in results),
        "avg_retries": avg([r.retries for r in results]),
        "total_blocked_calls": sum(r.blocked_calls for r in results),
        "total_prompt_tokens": prompt,
        "total_completion_tokens": completion,
        "avg_llm_latency_ms": avg([r.avg_llm_latency_ms for r in results]),
        "estimated_cost_usd": cost,
        "crashed_runs": len([r for r in results if r.error]),
        "failed_runs": len([r for r in results if not r.investigation_success]),
    }


def run_benchmark(settings: Settings | None = None, cfg: RuntimeConfig | None = None,
                  scenario_ids: list[str] | None = None, base_seed: int = 1000,
                  progress=None) -> dict[str, Any]:
    settings = settings or Settings()
    cfg = cfg or RuntimeConfig.from_settings(settings)
    chosen = [s for s in SCENARIOS if not scenario_ids or s.id in scenario_ids]
    started = datetime.now(UTC)
    results: list[ScenarioResult] = []
    for i, sc in enumerate(chosen):
        r = run_scenario(sc, settings, cfg, base_seed + i)
        results.append(r)
        if progress:
            progress(i + 1, len(chosen), r)
    return {"id": "EVAL-" + uuid.uuid4().hex[:6].upper(), "started_at": started.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "summary": summarize(results, settings, cfg), "results": [asdict(r) for r in results]}


def to_markdown(run: dict[str, Any]) -> str:
    s = run["summary"]

    def pct(v):
        return "n/a" if v is None else f"{v * 100:.0f}%"

    lines = [f"## Benchmark run {run['id']}", "",
             f"Provider: `{s['provider']}`" + (f" (`{s['model']}`)" if s.get("model") else "")
             + f" · {s['scenarios']} scenarios · {run['finished_at'][:19]}Z", "",
             "| Metric | Value |", "|---|---|",
             f"| Investigation success (cause and outcome both right) | {pct(s['investigation_success_rate'])} |",
             f"| Root cause accuracy (final) | {pct(s['root_cause_accuracy'])} |",
             f"| Root cause right on first diagnosis | {pct(s['first_diagnosis_accuracy'])} |",
             f"| Fixed on first remediation attempt | {pct(s['first_attempt_fix_rate'])} |",
             f"| Outcome accuracy (resolve vs escalate) | {pct(s['outcome_accuracy'])} |",
             f"| Remediation success (verified recovery) | {pct(s['remediation_success_rate'])} |",
             f"| Tool selection accuracy (required tools used) | {pct(s['tool_selection_accuracy'])} |",
             f"| Avg resolution time (simulated seconds) | {s['avg_resolution_seconds']} |",
             f"| Avg tool calls per incident | {s['avg_tool_calls']} |",
             f"| Total retries / blocked calls | {s['total_retries']} / {s['total_blocked_calls']} |",
             f"| Tokens (prompt / completion) | {s['total_prompt_tokens']} / {s['total_completion_tokens']} |",
             f"| Avg model latency | {s['avg_llm_latency_ms'] or 'n/a'} ms |",
             f"| Estimated cost | {('$' + str(s['estimated_cost_usd'])) if s['estimated_cost_usd'] is not None else 'n/a (no pricing configured)'} |",
             f"| Failed runs / crashed runs | {s['failed_runs']} / {s['crashed_runs']} |", "",
             "| # | Scenario | Expected cause | Predicted | Outcome | Calls | Retries | Result |",
             "|---|---|---|---|---|---|---|---|"]
    for r in run["results"]:
        mark = "pass" if r["investigation_success"] else "**FAIL**"
        lines.append(f"| {r['scenario_id']} | {r['name']} | {r['expected_root_cause']} | {r['predicted_root_cause']} | "
                     f"{r['outcome']} (exp. {r['expected_outcome']}) | {r['tool_calls']} | {r['retries']} | {mark} |")
    return "\n".join(lines)


def save(run: dict[str, Any], directory: Path) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    jp = directory / f"{run['summary']['provider']}-latest.json"
    mp = directory / f"{run['summary']['provider']}-latest.md"
    jp.write_text(json.dumps(run, indent=2))
    mp.write_text(to_markdown(run) + "\n")
    return jp, mp
