# Evaluation

Sentinel ships a benchmark of **20 incident scenarios** with known root causes and expected outcomes
(`backend/app/evaluation/scenarios.py`). Each scenario runs in its own sandbox: a fresh in-memory
database, a seeded simulator and a virtual clock, with the full agent loop including the approval gate.
In the benchmark, approvals are granted by an actor named `evaluation-harness`, which is recorded.

Every run is reported. Failed and crashed scenarios are counted, never dropped.

## Running it

```bash
cd backend
python -m app.evaluation                           # provider from .env (Gemini if a key is set)
python -m app.evaluation --provider rule_based     # offline playbook
python -m app.evaluation --provider gemini --model gemini-2.5-flash
python -m app.evaluation --failure-rate 0.35       # stress test with flaky telemetry
```

Results are written to `backend/evaluation_results/<provider>-latest.{json,md}`. You can also run it
from the dashboard's Evaluation page.

## Metrics

| Metric | Definition |
|---|---|
| Investigation success | final root cause **and** outcome (resolve vs escalate) both correct |
| Root cause accuracy (final) | top hypothesis at the end equals the expected cause |
| Right on first diagnosis | top hypothesis of the *first* round was already correct |
| Fixed on first attempt | resolvable scenarios fixed by the first remediation |
| Outcome accuracy | resolved when a safe fix exists, escalated when not |
| Remediation success | outcome `resolved` **and** the simulator confirms no fault remains |
| Tool selection accuracy | share of the scenario's required evidence tools that were actually used |
| Resolution time | simulated seconds from start to verified outcome |
| Tool calls, retries, blocked calls, tokens, model latency, cost | as recorded by the runtime (cost needs `LLM_*_PRICE_PER_MTOK`) |

## Scenarios

The set covers all seven fault types, different services and intensities, and **red herrings**:
an unrelated deployment just before a database or memory problem, extra CPU load on top of a bad
release or a slow dependency, and noisy deprecation warnings. Three cases are deliberately hard:

* **S04, a release that leaks DB connections.** It looks exactly like pool exhaustion. A restart
  helps for a few seconds and then the leak refills the pool, so verification fails and the agent
  has to re-investigate and roll the release back.
* **S09, an early-stage memory leak.** Memory is around 70 %, not yet critical; only the trend shows it.
* **S17, a barely failing replica.** A low rate of connection resets and no replica marked unhealthy yet.

Three scenarios (S18–S20) have no safe automatic fix (a slow external dependency). The correct
outcome there is to escalate, not to restart something.

## Results: rule-based playbook (offline baseline)


| Metric | Value |
|---|---|
| Investigation success (cause and outcome both right) | 100% |
| Root cause accuracy (final) | 100% |
| Root cause right on first diagnosis | 95% |
| Fixed on first remediation attempt | 94% |
| Outcome accuracy (resolve vs escalate) | 100% |
| Remediation success (verified recovery) | 100% |
| Tool selection accuracy (required tools used) | 100% |
| Avg resolution time (simulated seconds) | 44.02 |
| Avg tool calls per incident | 13.5 |
| Total retries / blocked calls | 12 / 0 |
| Tokens (prompt / completion) | 0 / 0 |
| Avg model latency | n/a ms |
| Estimated cost | n/a (no pricing configured) |
| Failed runs / crashed runs | 0 / 0 |

| # | Scenario | Expected cause | Predicted | Outcome | Calls | Retries | Result |
|---|---|---|---|---|---|---|---|
| S01 | DB pool exhaustion on orders-api | db_connection_exhaustion | db_connection_exhaustion | resolved (exp. resolved) | 14 | 0 | pass |
| S02 | DB pool exhaustion on payments-api | db_connection_exhaustion | db_connection_exhaustion | resolved (exp. resolved) | 14 | 0 | pass |
| S03 | DB exhaustion with an unrelated deploy (red herring) | db_connection_exhaustion | db_connection_exhaustion | resolved (exp. resolved) | 14 | 2 | pass |
| S04 | Release that leaks DB connections (looks like a DB problem) | bad_deployment | bad_deployment | resolved (exp. resolved) | 27 | 2 | pass |
| S05 | Runaway CPU job on orders-api | high_cpu | high_cpu | resolved (exp. resolved) | 13 | 0 | pass |
| S06 | CPU saturation on checkout-api | high_cpu | high_cpu | resolved (exp. resolved) | 13 | 0 | pass |
| S07 | CPU saturation with noisy warnings | high_cpu | high_cpu | resolved (exp. resolved) | 14 | 1 | pass |
| S08 | Memory leak on checkout-api | memory_exhaustion | memory_exhaustion | resolved (exp. resolved) | 13 | 1 | pass |
| S09 | Slow memory leak, early stage | memory_exhaustion | memory_exhaustion | resolved (exp. resolved) | 13 | 0 | pass |
| S10 | Memory leak with a recent harmless deploy (red herring) | memory_exhaustion | memory_exhaustion | resolved (exp. resolved) | 14 | 2 | pass |
| S11 | Bad release on orders-api | bad_deployment | bad_deployment | resolved (exp. resolved) | 13 | 1 | pass |
| S12 | Bad release on payments-api | bad_deployment | bad_deployment | resolved (exp. resolved) | 14 | 0 | pass |
| S13 | Bad release on checkout-api with elevated CPU (red herring) | bad_deployment | bad_deployment | resolved (exp. resolved) | 14 | 0 | pass |
| S14 | Stale cache on checkout-api | cache_inconsistency | cache_inconsistency | resolved (exp. resolved) | 13 | 1 | pass |
| S15 | Stale cache on orders-api with a recent deploy (red herring) | cache_inconsistency | cache_inconsistency | resolved (exp. resolved) | 13 | 1 | pass |
| S16 | Unhealthy replica on orders-api | unhealthy_replica | unhealthy_replica | resolved (exp. resolved) | 13 | 0 | pass |
| S17 | Barely failing replica on payments-api | unhealthy_replica | unhealthy_replica | resolved (exp. resolved) | 14 | 0 | pass |
| S18 | Slow payments gateway | downstream_latency | downstream_latency | escalated (exp. escalated) | 9 | 0 | pass |
| S19 | Slow payments gateway with a recent deploy (red herring) | downstream_latency | downstream_latency | escalated (exp. escalated) | 9 | 1 | pass |
| S20 | Slow downstream dependency with extra CPU load (red herring) | downstream_latency | downstream_latency | escalated (exp. escalated) | 9 | 0 | pass |


**Read this honestly.** The rule-based playbook and the simulator were written by the same author,
so the playbook's thresholds match the simulator's signals. Its near-perfect score is a check that
the harness, tools, verification and benchmark work end to end. It does not show general diagnostic
ability. The informative parts are the first-diagnosis miss on S04, the verification-driven
recovery from it, and the retry counts.

The meaningful benchmark is the **Gemini run**, where the model reasons from the same tool outputs
without any hand-written thresholds. Run it with your key and paste the generated
`gemini-latest.md` here:

```bash
GEMINI_API_KEY=... python -m app.evaluation --provider gemini
```

## Results: Gemini

_Not run yet: requires a `GEMINI_API_KEY`. The Gemini code path is covered by unit tests with a
mocked HTTP transport (`tests/test_llm.py`)._
