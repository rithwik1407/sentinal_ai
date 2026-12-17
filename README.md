# Sentinel: an autonomous AI SRE agent harness

Sentinel investigates production incidents the way an on-call engineer would. It reads metrics
and logs through registered tools, ranks root causes with evidence, proposes a fix, **waits for a
human to approve it**, applies it once, and only marks the incident resolved after the service is
**verified healthy**.

The core of the project is the harness around the model: a runtime, a tool registry, an executor
and an approval gate. **The model only proposes the next step; tested code decides whether it is
allowed and runs it.** It watches a **real app, [SquadSync](https://github.com/rithwik1407/squad_alert)** (API on Render, web app on
Vercel), and also ships a simulated environment for demos and the benchmark. Everything runs on a laptop
with one command: no Docker, no cloud infrastructure, no separate database server.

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

## Quick start (Windows, macOS, Linux, no Docker)

You need **Python 3.12+** and **Node.js 20+**. Then, from the repository folder:

```
python run.py
```

The first run creates a virtual environment, installs the Python and Node packages, builds the dashboard
and creates `backend/.env`. It then serves **the dashboard and the API together on http://localhost:8000**,
with data in a local SQLite file. Later runs start in a few seconds. Press Ctrl+C to stop.

Open the dashboard, go to **Simulator**, trigger *Database connection exhaustion* and watch
**Live execution**. Approve the restart when it asks.

| Command | What it does |
|---|---|
| `python run.py` | Install if needed, build if the dashboard changed, serve everything on :8000 (`--open` opens the browser) |
| `python run.py dev` | Hot reload while coding: API on :8000, dashboard dev server on :5173 |
| `python run.py test` | Lint, backend tests, dashboard type-check and build |
| `python run.py demo` | Drive several incidents through the running server |
| `python run.py eval` | 20-scenario benchmark (`--provider gemini` once your key is set) |
| `python run.py doctor` | Check Python, Node, ports and configuration |
| `python run.py setup --force` | Reinstall dependencies and rebuild |

On Windows use `py run.py` if `python` is not on your PATH. Use `--port 8080` if port 8000 is taken.

**Optional services.** Point `DATABASE_URL` in `backend/.env` at a PostgreSQL server and set `REDIS_URL` for
shared rate limiting; both are optional. Prometheus and Grafana configs for local installs are in
[monitoring/](monitoring/README.md).

## Watching SquadSync (the real app)

With `SQUADSYNC_API_URL` set in `backend/.env`, Sentinel stops using the simulator and watches the live
SquadSync deployment. Old simulated incidents are removed the first time it starts this way, and from
then on only real problems open incidents.

| What it checks | How often | Needs |
|---|---|---|
| API `/api/health`: reachable, MongoDB up, response time, cold start | every 60 s | `SQUADSYNC_API_URL` |
| Web app on Vercel and its `/api` proxy to Render | every 60 s | `SQUADSYNC_WEB_URL` |
| Redis, the match-alert queue, failed alerts and why, the alert worker, the Telegram webhook, recent error lines | every 5 min | `SQUADSYNC_OPS_KEY` (= `CRON_SECRET` on Render) |
| Render deploys (failed builds), suspension, logs, CPU and memory | every 5 min | `RENDER_API_KEY`, `RENDER_SERVICE_ID` |
| Vercel production deployments | every 5 min | `VERCEL_TOKEN`, `VERCEL_PROJECT_ID` |

The 60-second ping also keeps Render's free instance awake. A sleeping instance that answers on a second
try is shown as a cold start, not an incident.

**What it can fix**

| Problem | Fix | Approval |
|---|---|---|
| API asleep | `wake_squadsync_api` | automatic (low risk) |
| Telegram webhook missing or failing | `reregister_telegram_webhook` | automatic (low risk) |
| Alerts failed for a temporary reason | `retry_failed_alerts` | you approve |
| API crashed or stuck, alert worker stopped, MongoDB or Redis connection dropped, slow API | `restart_render_service` | you approve |
| A new deploy broke the API | `rollback_render_deploy` | you approve |
| A deploy failed for a temporary reason | `redeploy_render_service` | you approve |
| A new web release is broken | `rollback_vercel_deployment` | you approve |

Problems a restart cannot fix are escalated with the exact next step: wrong `MONGODB_URI` or Atlas
network access, the Upstash request limit, an expired Telegram/WhatsApp/Firebase credential, a failed
build, a broken Vercel proxy or a suspended service. If a fix's key is missing, Sentinel says which
setting would let it act instead of guessing.

The ops checks need SquadSync's `/api/ops` endpoints (`server/src/routes/ops.ts` in squad_alert).
Set `SENTINEL_TARGET=simulator` to go back to the demo environment; the benchmark always uses the simulator.

## Deploy to the cloud (no Docker)

`render.yaml` is a [Render](https://render.com) Blueprint: one Python web service that builds the dashboard and
serves dashboard + API on a single URL, plus managed PostgreSQL and Key Value (Redis). In Render choose
**New → Blueprint**, select this repository, and enter `GEMINI_API_KEY` when asked (or leave it empty).
Migrations run automatically on start. Any platform that runs a Python web app works the same way:
build with `pip install -r backend/requirements.txt && cd frontend && npm ci && npm run build`, start with
`cd backend && uvicorn app.main:app --host 0.0.0.0 --port $PORT`.

## Using Gemini

Set `GEMINI_API_KEY` in `.env` (from Google AI Studio). With `LLM_PROVIDER=auto` the planner
switches to Gemini automatically. The model is configurable (`GEMINI_MODEL`, or on the Settings page).
Without a key everything still works with the offline playbook.

### If Gemini is slow or failing

Run `python run.py doctor`: it sends one tiny request with your key and tells you whether the key is
invalid, the model is unavailable, the quota is used up, or the network is blocked. In the dashboard,
**Settings → Test connection** does the same through the running server.

Sentinel is built so a slow or broken model never stalls an incident:

* short thinking (`GEMINI_THINKING_LEVEL=low`) and Gemini 3's default temperature, for fast answers;
* a per-call timeout (`GEMINI_TIMEOUT_SECONDS=25`); a slow model is not retried, the fallback model
  (`GEMINI_FALLBACK_MODELS`) is tried instead;
* if the model still fails, the rule-based playbook finishes that incident (`LLM_MAX_CONSECUTIVE_FAILURES=1`),
  and Live execution shows a notice saying so;
* Live execution shows "model is thinking… Ns" while a request is in flight;
* free-tier limits: on a per-minute limit Sentinel waits the few seconds Google asks for; a used-up daily
  quota switches to the fallback model. One incident makes about 10 model calls, so on a free key you can
  also set `GEMINI_MAX_RPM` (see your limits at https://aistudio.google.com/rate-limit). Daily quotas reset
  at midnight Pacific time.

Settings saved on the Settings page are stored in the database and take priority over `.env`.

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
python run.py test                                 # or all of the above (SQLite) in one command
```

85 tests cover tool registration, execution, invalid arguments, timeouts, retries and backoff,
iteration limits, blocked and hallucinated tool calls, approval and rejection, idempotent
remediation, state persistence across processes, incident detection, root-cause identification for
every fault type, recovery verification (including a wrong fix that must not be reported as
resolved), the Gemini client (mocked HTTP), the API, SSE, rate limiting and API-key auth. CI runs
them on SQLite, PostgreSQL and Redis, builds the frontend, runs the benchmark, and runs `python run.py` on
Windows, macOS and Linux to smoke-test the single-port server. No containers are used anywhere.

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
monitoring/       Prometheus config, Grafana provisioning + dashboard (local installs)
docs/             architecture, agent lifecycle, evaluation, screenshots
run.py            one-command launcher: setup, start, dev, test, demo, eval, doctor
render.yaml       cloud deployment without Docker (Render Blueprint)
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
> and benchmarks itself. FastAPI · Gemini · PostgreSQL · Redis · React · Prometheus.

Topics: `ai-agents` `sre` `llm` `gemini` `fastapi` `react` `observability` `incident-response` `agent-harness` `function-calling`
