"""Composition root: wires settings, storage, simulator, tools, planner, runtime and workers.
Used by the FastAPI app, the tests and the evaluation harness (with different clocks/databases)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.agent.config import ConfigStore, RuntimeConfig
from app.agent.executor import RetryPolicy, ToolExecutor
from app.agent.planner import LLMPlanner, Planner, RuleBasedPlanner
from app.agent.runtime import AgentRuntime
from app.agent.worker import AgentWorker
from app.approvals.service import ApprovalService
from app.config import Settings
from app.database.models import AppSetting
from app.database.session import create_all, make_engine, make_session_factory, run_migrations, session_scope
from app.incidents.repository import IncidentRepository
from app.incidents.service import IncidentService
from app.llm.gemini import GeminiProvider
from app.observability.metrics import AgentMetrics
from app.simulator.clock import Clock, RealClock
from app.simulator.environment import SimulatedEnvironment
from app.targets import Target, build_target
from app.tools.registry import ToolRegistry

log = logging.getLogger("sentinel.container")
CONFIG_KEY = "runtime_config"


@dataclass
class Container:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    clock: Clock
    simulator: SimulatedEnvironment
    registry: ToolRegistry
    repo: IncidentRepository
    approvals: ApprovalService
    executor: ToolExecutor
    runtime: AgentRuntime
    worker: AgentWorker
    incidents: IncidentService
    metrics: AgentMetrics
    config: ConfigStore
    target: Target | None = None
    extras: dict[str, Any] = field(default_factory=dict)

    def make_planner(self, cfg: RuntimeConfig) -> Planner:
        return planner_for(cfg, self.settings, self.registry, self.target)


def provider_name(cfg: RuntimeConfig, settings: Settings) -> str:
    if cfg.llm_provider == "auto":
        return "gemini" if settings.gemini_api_key else "rule_based"
    return cfg.llm_provider


def make_gemini(cfg: RuntimeConfig, settings: Settings) -> GeminiProvider:
    return GeminiProvider(settings.gemini_api_key or "", cfg.gemini_model, settings.gemini_base_url,
                          timeout=cfg.llm_timeout_seconds, max_retries=settings.gemini_max_retries,
                          thinking_level=None if cfg.gemini_thinking_level == "off" else cfg.gemini_thinking_level,
                          fallback_models=cfg.gemini_fallback_models, max_rpm=settings.gemini_max_rpm,
                          max_quota_wait=settings.gemini_max_quota_wait_seconds)


def planner_for(cfg: RuntimeConfig, settings: Settings, registry: ToolRegistry, target: Target | None = None) -> Planner:
    playbook = target.playbook() if target is not None else RuleBasedPlanner()
    if provider_name(cfg, settings) == "gemini":
        if not settings.gemini_api_key:
            log.warning("llm_provider=gemini but GEMINI_API_KEY is not set; using the playbook")
            return playbook
        provider = make_gemini(cfg, settings)
        if target is None:
            return LLMPlanner(provider, registry)
        return LLMPlanner(provider, registry, target.root_causes, target.services, target.system_context)
    return playbook


def build_container(settings: Settings, *, database_url: str | None = None, clock: Clock | None = None,
                    simulator: SimulatedEnvironment | None = None, metrics: AgentMetrics | None = None,
                    auto_approve_actor: str | None = None, seconds_per_tool_call: float = 0.0,
                    migrate: bool | None = None, runtime_config: RuntimeConfig | None = None,
                    persist_config: bool = True, target: Target | str | None = None, transport=None) -> Container:
    url = database_url or settings.database_url
    engine = make_engine(url)
    if migrate if migrate is not None else settings.auto_migrate:
        run_migrations(url)
    else:
        create_all(engine)
    sf = make_session_factory(engine)

    explicit_sim = simulator is not None or clock is not None
    clock = clock or RealClock()
    base_cfg = runtime_config or RuntimeConfig.from_settings(settings)
    if persist_config and runtime_config is None:
        with session_scope(sf) as s:
            row = s.get(AppSetting, CONFIG_KEY)
            if row is not None:
                try:
                    base_cfg = RuntimeConfig.model_validate({**base_cfg.model_dump(), **row.value})
                except Exception:
                    log.warning("stored runtime config invalid; using defaults")

    simulator = simulator or SimulatedEnvironment(clock, seed=settings.sim_seed,
                                                  tool_failure_rate=base_cfg.sim_tool_failure_rate)
    # Tests, the benchmark and callers that pass their own simulator always use the simulator target.
    if not isinstance(target, Target):
        name = target if isinstance(target, str) else ("simulator" if explicit_sim else None)
        target = build_target(settings, simulator, name=name, transport=transport)
    registry = target.registry
    repo = IncidentRepository(sf)
    approvals = ApprovalService(repo)
    metrics = metrics or AgentMetrics()
    retry = RetryPolicy(base_cfg.max_tool_retries, settings.retry_base_delay_seconds, settings.retry_max_delay_seconds)
    executor = ToolExecutor(registry, retry=retry, sleep=clock.sleep, idempotency=repo, approvals=approvals,
                            on_result=metrics.tool_result)

    def persist(values: dict[str, Any]) -> None:
        if not persist_config:
            return
        with session_scope(sf) as s:
            row = s.get(AppSetting, CONFIG_KEY)
            if row is None:
                s.add(AppSetting(key=CONFIG_KEY, value=values))
            else:
                row.value = values

    config = ConfigStore(base_cfg, persist)

    def apply(cfg: RuntimeConfig) -> None:
        retry.max_retries = cfg.max_tool_retries
        simulator.tool_failure_rate = cfg.sim_tool_failure_rate
        for t in registry.all():
            t.enabled = t.unavailable_reason is None and t.name not in cfg.disabled_tools

    config.on_change(apply)

    runtime = AgentRuntime(registry=registry, executor=executor, repo=repo, approvals=approvals,
                           simulator=simulator, clock=clock, config=config.get,
                           planner_factory=lambda cfg: planner_for(cfg, settings, registry, target), metrics=metrics,
                           auto_approve_actor=auto_approve_actor, seconds_per_tool_call=seconds_per_tool_call,
                           target=target)
    worker = AgentWorker(runtime, settings.worker_threads)
    incidents = IncidentService(repo, worker)
    return Container(settings, engine, sf, clock, simulator, registry, repo, approvals, executor, runtime,
                     worker, incidents, metrics, config, target)
