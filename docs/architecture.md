# Architecture

Sentinel is a single FastAPI service plus a React dashboard. The interesting part is the
**agent harness** inside the backend: the model only proposes the next step, and ordinary,
tested code decides whether that step is allowed, runs it, and records what happened.

```mermaid
flowchart LR
    subgraph UI[React dashboard]
      O[Overview] --- I[Incidents] --- L[Live execution] --- A[Approvals]
    end
    UI -- REST --> API
    UI -- SSE --> API

    subgraph Backend[FastAPI backend]
      API[API layer<br/>validation · auth hook · rate limit] --> SVC[Incident service]
      MON[Alert monitor] --> SVC
      SVC --> W[Agent worker pool]
      W --> RT[Agent runtime<br/>state machine]
      RT --> PL[Planner<br/>Gemini or playbook]
      RT --> EX[Tool executor]
      EX --> REG[Tool registry]
      EX --> AP[Approval gate]
      REG --> SIM[Simulated environment]
      RT --> REPO[(Repository)]
    end

    PL -- function calling --> GEM[Gemini API]
    REPO --> DB[(PostgreSQL / SQLite)]
    API -. rate limit .-> R[(Redis)]
    API -- /metrics --> P[Prometheus] --> G[Grafana]
```

## Components

| Component | File | Responsibility |
|---|---|---|
| Agent runtime | `app/agent/runtime.py` | State machine from alert to verified outcome. Enforces iteration limits, the incident time budget, repeated-call detection, phase permissions, remediation attempts and the approval pause. Persists state after every step. |
| Planner | `app/agent/planner.py` | `LLMPlanner` (Gemini, structured function calling) and `RuleBasedPlanner` (deterministic SRE playbook, used offline, in tests and as a per-step fallback). Both only return a `Decision`. |
| Executor | `app/agent/executor.py` | The only path to a tool function. Registration and enablement checks, phase category check, Pydantic input validation, approval check, idempotency keys for write tools, timeouts, retries with exponential backoff, output validation, timing. |
| Tool registry | `app/tools/registry.py` | Tools as data: name, description, input schema, function, timeout, permission (read/write), risk (low/medium/high), approval flag. Converts schemas to Gemini function declarations. |
| State | `app/agent/state.py` | `IncidentState`: phase, plan, findings, tool history, hypotheses, remediation plan, approvals, verification, token usage, report. |
| Memory | `app/agent/memory.py` | Rebuilds the model's context from state each turn. Last four results in full (bounded), older ones as one-line summaries. |
| Verification | `app/agent/verification.py` | Polls `get_service_health` through the executor until N consecutive healthy checks (status healthy, errors < 2 %, p95 < 500 ms), or gives up. |
| Approvals | `app/approvals/service.py` | Creates approval requests, records human decisions (atomic: a decision can only be made once), answers `is_approved` for the executor. |
| Simulator | `app/simulator/` | Three services, a shared Postgres pool and a cache, advancing in 1-second ticks with noise. Seven fault types change metrics, logs, replicas and deployments. Remediation only fixes a fault when it is the right fix. |
| Detection | `app/incidents/detection.py` | Turns threshold breaches into incidents (deduplicated per service). |
| Persistence | `app/incidents/repository.py`, `app/database/` | SQLAlchemy 2 models, Alembic migrations, short transactions safe across threads. |
| Observability | `app/observability/` | Prometheus metrics, JSON logs, OpenTelemetry spans (exported when `OTEL_EXPORTER_OTLP_ENDPOINT` is set). |
| Evaluation | `app/evaluation/` | 20-scenario benchmark run in isolated sandboxes with a virtual clock. |

## Safety boundaries

1. **No arbitrary execution.** The model can only name a registered tool. There is no shell tool,
   and unknown names are blocked and recorded.
2. **Phase permissions.** Only investigation tools can run while investigating. A remediation
   proposed mid-investigation is blocked; it has to come through the conclusion and the approval gate.
3. **Approval in code.** Every write tool has `requires_approval=True` (the registry refuses a
   high-risk write tool without it). The executor checks the approval record for the *exact* tool
   and arguments before running. The model has no tool that creates or decides approvals.
4. **Idempotency.** Each approved action carries a key (`incident:tool:service:attempt-n`). A second
   execution with the same key returns the stored result instead of acting again.
5. **Verification before "resolved".** A run can only end as `resolved` after recovery checks pass.
   A fix that does not hold sends the agent back to investigate, then to `failed` after the
   configured number of attempts.
6. **Bounded loops.** Max iterations per round, max consecutive blocked calls, incident time budget,
   per-tool timeouts and a cap on retries.

## Data flow of one incident

1. The alert monitor (or `POST /api/incidents`) creates an incident row with an empty state.
2. The worker runs `runtime.start` in a background thread.
3. Planning, then the investigation loop. Every tool call writes a `tool_calls` row and timeline events.
4. Conclusion: ranked hypotheses with evidence, and a remediation plan filtered against the registry.
5. Approval request → `awaiting_approval`. The run ends here, so nothing is held in memory.
6. A human approves through the API → `runtime.resume` (any process) → remediation → verification.
7. `generate_incident_report` produces JSON and Markdown; the incident ends `resolved`, `escalated` or `failed`.

## Why these choices

* **Custom runtime instead of LangGraph.** The loop is short and the safety rules are the point of
  the project; a plain state machine keeps them visible and testable. The runtime's `start`/`resume`
  entry points map directly onto LangGraph nodes if a graph framework is wanted later.
* **In-process worker.** A thread pool keeps local setup to `pip install` and `npm install`. All
  state is in the database, so the same entry points can run under RQ, Celery or Arq unchanged.
* **SSE instead of WebSockets.** Updates only flow server → browser. SSE is plain HTTP, reconnects
  on its own, and the server replays missed events from the database using `Last-Event-ID`.
* **SQLite by default, PostgreSQL when configured.** Same models and migrations; CI runs the tests on both.
* **One process, one port, no Docker.** The API also serves the built dashboard (`frontend/dist`) with a
  client-side-routing fallback, so `python run.py` locally and a single web service in the cloud run everything.
