# Agent lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> planning: investigate
    planning --> investigating
    investigating --> investigating: tool call (validated, timed, retried)
    investigating --> diagnosing: conclude / limit reached
    diagnosing --> escalated: no safe fix
    diagnosing --> awaiting_approval: remediation proposed
    awaiting_approval --> escalated: rejected
    awaiting_approval --> remediating: approved (resume)
    remediating --> verifying
    verifying --> resolved: N consecutive healthy checks
    verifying --> investigating: not recovered, attempts left
    verifying --> failed: not recovered, no attempts left
    resolved --> [*]
    escalated --> [*]
    failed --> [*]
```

## One investigation step

```
planner.next_action(state)            -> Decision(tool_call | conclude | invalid)
runtime: is the tool registered?       -> else blocked ("not a registered tool")
runtime: is it an investigation tool?  -> else blocked (remediation must go through approval)
runtime: same tool + args already OK?  -> else blocked (repeated call)
executor: enabled? args valid?         -> else denied / invalid_arguments
executor: run with timeout, retry transient errors with backoff (0.2s, 0.4s, ...)
executor: output is a JSON object (and matches the output schema if declared)
runtime: record ToolCallRecord, finding summary, timeline events; save state
```

Blocked and invalid steps still use an iteration. After `max_consecutive_blocked_calls` blocked
steps in a row, or `max_iterations` steps, the runtime forces a conclusion from the evidence so far.

## What the model sees

Each call rebuilds the context from saved state (`app/agent/memory.py`):

* incident title, service, description, iteration budget
* the plan
* previous remediation attempts and why they did not work
* every tool call so far: the latest four with full (bounded) results, older ones summarised

The model is given the investigation tools plus `conclude_investigation` as function
declarations, with a required `reason` argument so every call carries a one-sentence explanation
that is shown in the dashboard. `conclude_investigation` restricts causes to a fixed taxonomy and
remediation tools to the registered ones.

## Root cause taxonomy

| Cause | Typical evidence | Automatic fix |
|---|---|---|
| `db_connection_exhaustion` | pool 100/100, clients waiting, `PoolTimeout` errors | `restart_service` |
| `high_cpu` | CPU > 85 %, event loop blocked | `restart_service` |
| `memory_exhaustion` | memory > 85 % or rising, OOM kills | `restart_service` |
| `bad_deployment` | release shortly before onset, new exception type | `rollback_deployment` |
| `cache_inconsistency` | cache version / checksum mismatch | `clear_application_cache` |
| `unhealthy_replica` | one replica failing readiness, connection resets | `restart_service` |
| `downstream_latency` | slow / timing-out calls to payments-gateway, normal CPU and DB | none: escalate |

## Failure handling

| Failure | Behaviour |
|---|---|
| Telemetry read fails transiently | retried with exponential backoff, counted as retries |
| Tool times out | treated as transient, retried, then recorded as `timeout` |
| Tool raises a bug | contained, recorded as `error`, the run continues |
| Model call fails | per-step fallback to the playbook (configurable), recorded as `llm_error` |
| Model returns text or a bad conclusion | recorded as `invalid_decision`, iteration consumed |
| Agent process crashes mid-run | incident marked `failed` with the error in the timeline |
| Server restarts while awaiting approval | state is in the database; approving resumes it in the new process |
| Approval clicked twice | second decision rejected (409); remediation runs once (idempotency key) |
