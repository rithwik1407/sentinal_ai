# Sentinel: an autonomous AI SRE agent harness

Sentinel investigates production incidents the way an on-call engineer would. It reads metrics
and logs through registered tools, ranks root causes with evidence, proposes a fix, **waits for a
human to approve it**, applies it once, and only marks the incident resolved after the service is
**verified healthy**.

The core of the project is the harness around the model: a runtime, a tool registry, an executor
and an approval gate. **The model only proposes the next step; tested code decides whether it is
allowed and runs it.** It works against a realistic simulated environment, so the whole system runs
on a laptop with no cloud infrastructure, and with no Docker if you prefer.

![Live execution](docs/screenshots/live-approval.png)

| Overview | Incident detail |
|---|---|
| ![Overview](docs/screenshots/overview.png) | ![Incident](docs/screenshots/incident-detail.png) |
| **Simulator** | **Evaluation** |
| ![Simulator](docs/screenshots/simulator.png) | ![Evaluation](docs/screenshots/evaluation.png) |

## What happens during an incident

1. A failure is injected in the simulator (or a user reports one). Metrics, logs, replicas and deployments change.
2. The alert monitor detects the threshold breach and opens an incident.
3. The planner writes an investigation plan.
4. The agent calls tools one at a time, for example `get_error_logs`, `get_database_status` and `inspect_recent_deployments`.
   Every call is schema-validated, time-limited, retried on transient errors and recorded.
5. It ranks hypotheses, each citing evidence such as "pool 100/100 in use, 57 waiting" or "PoolTimeout is 96 % of errors".
6. It proposes a remediation. Risky actions create an approval request and the run **pauses**.
7. A human approves or rejects it in the dashboard. Approval resumes the run, even in another process.
8. The fix runs exactly once (idempotency key), then the agent polls health until it passes three checks in a row.
9. If the fix did not hold, it re-investigates (for example, restarting did not help, so it rolls back the release).
10. A report is generated: timeline, evidence, root cause, actions, verification, tokens and tool calls.

## Architecture

```mermaid
flowchart LR
    UI[React dashboard] -- REST + SSE --> API[FastAPI]
    API --> RT[Agent runtime]
    MON[Alert monitor] --> RT
    RT --> PL[Planner: Gemini / playbook]
    RT --> EX[Executor]
    EX --> REG[Tool registry] --> SIM[Simulated environment]
    EX --> GATE[Approval gate]
    RT --> DB[(PostgreSQL / SQLite)]
    API --> PROM[Prometheus] --> GRAF[Grafana]
```

| Part | What it does |
|---|---|
| **Runtime** (`agent/runtime.py`) | State machine: plan → investigate → diagnose → approval → remediate → verify → report. Enforces iteration limits, timeouts, repeated-call blocking, phase permissions and remediation attempts. |
| **Planner** (`agent/planner.py`) | Gemini with structured function calling, or a deterministic SRE playbook (offline mode and per-step fallback). |
| **Executor** (`agent/executor.py`) | The only way to reach a tool: validation, approval check, idempotency, timeout, retries with exponential backoff, output validation. |
| **Tool registry** (`tools/`) | 12 tools with input schema, timeout, permission and risk level. |
| **Simulator** (`simulator/`) | 3 services, a shared DB pool and a cache, with 7 failure scenarios that change real state. |
| **Evaluation** (`evaluation/`) | 20 benchmark incidents with known root causes, including red herrings. |

Details: [docs/architecture.md](docs/architecture.md) · [docs/agent-lifecycle.md](docs/agent-lifecycle.md) · [docs/evaluation.md](docs/evaluation.md)

## Quick start without Docker (Windows, macOS, Linux)

You need Python 3.12+ and Node 20+. Storage is a local SQLite file; Redis is optional.

**Backend**

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
copy ..\.env.example .env         # macOS/Linux: cp ../.env.example .env
python -m app.main                # http://localhost:8000/docs
```

**Frontend** (second terminal)

```powershell
cd frontend
npm install
npm run dev                       # http://localhost:5173
```

Open the dashboard, go to **Simulator**, trigger *Database connection exhaustion* and watch
**Live execution**. Approve the restart when it asks.

To drive several incidents automatically: `python scripts/demo.py` (with the backend running).

## Quick start with Docker

```bash
cp .env.example .env              # add GEMINI_API_KEY if you have one
docker compose up --build
```

| Service | URL |
|---|---|
| Dashboard | http://localhost:3000 |
| API docs (OpenAPI) | http://localhost:8000/docs |
| Prometheus | http://localhost:9090 |
| Grafana (Sentinel dashboard provisioned) | http://localhost:3001 |

Compose runs PostgreSQL 16 and Redis 7; migrations run on start.

## Using Gemini

Set `GEMINI_API_KEY` in `.env` (from Google AI Studio). With `LLM_PROVIDER=auto` the planner
switches to Gemini automatically. The model is configurable (`GEMINI_MODEL`, or on the Settings page).
Without a key everything still works with the offline playbook.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/incidents` | Create an incident (`investigate: true` starts the agent) |
| GET | `/api/incidents` | List incidents (`?status=active`, `resolved`, …) |
| GET | `/api/incidents/{id}` | Incident with full state and approvals |
| POST | `/api/incidents/{id}/investigate` | Start the agent |
| GET | `/api/incidents/{id}/execution` | Phase, plan, hypotheses, tool calls, token usage |
| GET | `/api/incidents/{id}/timeline` | Timeline events (`?after=<id>`) |
| GET | `/api/incidents/{id}/stream` | Live events (Server-Sent Events, supports `Last-Event-ID`) |
| GET | `/api/approvals` | Approval requests (`?status=pending`) |
| POST | `/api/approvals/{id}/approve` | Approve (header `X-Actor` is recorded) |
| POST | `/api/approvals/{id}/reject` | Reject |
| GET | `/api/tools` | Tool registry with usage statistics |
| GET | `/api/metrics` | Dashboard metrics |
| POST | `/api/simulator/trigger` | Inject a failure |
| POST | `/api/simulator/reset` | Restore the environment |
| GET | `/api/reports/{id}` | Report (`?format=markdown`) |
| GET/PUT | `/api/settings` | Runtime configuration (validated, persisted, audited) |
| POST | `/api/evaluation/run` | Run the benchmark |
| GET | `/metrics` | Prometheus metrics |

Full interactive docs at `/docs`. When `API_KEY` is set, POST/PUT endpoints require `X-API-Key`.

## Evaluation

```bash
cd backend
python -m app.evaluation --provider rule_based   # or --provider gemini
```

Offline playbook baseline on the 20 scenarios: 100 % final root-cause accuracy, 95 % right on the
first diagnosis (it misreads the connection-leaking release in S04 as a database problem, then
verification catches the failed fix and it recovers). That baseline was written alongside the
simulator, so treat it as an end-to-end check rather than a measure of intelligence. The Gemini
run is the meaningful number; see [docs/evaluation.md](docs/evaluation.md).

## Tests

```bash
cd backend
pytest                      # unit + API tests on SQLite
TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/sentinel_test \
TEST_REDIS_URL=redis://localhost:6379/0 pytest   # also runs the PostgreSQL/Redis integration tests
cd ../frontend && npm run build                    # type-check and build
```

85 tests cover tool registration, execution, invalid arguments, timeouts, retries and backoff,
iteration limits, blocked and hallucinated tool calls, approval and rejection, idempotent
remediation, state persistence across processes, incident detection, root-cause identification for
every fault type, recovery verification (including a wrong fix that must not be reported as
resolved), the Gemini client (mocked HTTP), the API, SSE, rate limiting and API-key auth. CI runs
them on SQLite, PostgreSQL and Redis, builds the frontend, runs the benchmark, builds the Docker
images and smoke-tests the stack.

## Dashboard: interaction and accessibility

The dashboard is built to WCAG 2.1 AA and checked with [axe-core](https://github.com/dequelabs/axe-core) on every page, including
the approval dialog and a 390 px phone viewport: **0 violations** (down from 218 before the accessibility pass).

* **Keyboard first.** "Skip to content" link, visible focus rings, focus moves to the page on navigation, and every control
  (including the collapsible tool results and the scrollable logs) can be reached and used without a mouse.
  Approving a remediation works end to end with Tab and Enter.
* **Safe, smooth controls.** Approve, reject and "restore environment" open a native modal dialog (focus trapped, Esc
  closes, focus returns to the button). Results appear as dismissable toasts. Settings track unsaved changes, validate
  ranges inline, and offer Discard.
* **Screen readers.** Landmarks and headings for every section, labelled forms and switches, tables with captions and
  header scope, charts with text summaries, progress bars and confidence meters with values, and a polite live region
  that announces phase changes, approval requests and verification results (not every tool call).
* **Motion.** Tool calls slide in, plan and verification checks fill in as they pass, numbers count up, and the tool
  stream auto-scrolls unless you have scrolled up to read (then a "New activity" button appears). All of it switches off
  when the system asks for reduced motion.
* **Contrast and layout.** Every text colour passes 4.5:1 on its background. The layout collapses to one column with a
  slide-out menu on phones.

## Reliability and security

* No shell or arbitrary command execution; only registered tools.
* Risky tools require an approval record that matches the exact tool and arguments, checked in the executor.
* Idempotency keys on every write action; approvals can be decided once.
* Iteration limits, incident time budget, per-tool timeouts, bounded retries, repeated-call blocking.
* "Resolved" only after verified recovery.
* Audit log for approvals, settings changes and simulator actions.
* Secrets only from environment variables; Pydantic validation on every input; rate limiting
  (Redis-backed when available); API-key hook ready for a real identity provider.

## Project structure

```
backend/app/
  agent/          runtime, planner, executor, state, memory, verification, report, worker, config
  tools/          registry + health, logs, metrics, database, remediation, reporting tools
  llm/            provider interface + Gemini client
  simulator/      simulated environment, faults, clocks
  incidents/      repository, service, alert detection
  approvals/      approval workflow
  evaluation/     benchmark scenarios + runner (python -m app.evaluation)
  api/            routes, schemas, rate limiting
  database/       SQLAlchemy models, sessions
  observability/  Prometheus metrics, JSON logging, OpenTelemetry
backend/alembic/  migrations
frontend/src/     pages, components, hooks (polling, SSE), API client
monitoring/       Prometheus config, Grafana provisioning + dashboard
docs/             architecture, agent lifecycle, evaluation, screenshots
scripts/demo.py   drives several incidents through the API
```

## Limitations

* The environment is simulated. Pointing Sentinel at real systems means writing tools that read real
  metrics and logs (Prometheus, Loki, Kubernetes) behind the same registry interface.
* The offline playbook is tuned to the simulator; see the note under Evaluation.
* The worker is an in-process thread pool. State is in the database, so it can move to a queue
  (RQ, Celery, Arq) using the same `start`/`resume` entry points.
* Authentication is a single API key plus an `X-Actor` header; swap in OAuth/OIDC for real use.

## GitHub description

> Autonomous AI SRE agent harness: investigates simulated production incidents with tool calling,
> ranks root causes with evidence, gates risky fixes behind human approval, verifies recovery,
> and benchmarks itself. FastAPI · Gemini · PostgreSQL · Redis · React · Prometheus · Docker.

Topics: `ai-agents` `sre` `llm` `gemini` `fastapi` `react` `observability` `incident-response` `agent-harness` `function-calling`
