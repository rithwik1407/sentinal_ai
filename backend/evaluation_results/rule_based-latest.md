## Benchmark run EVAL-A0E7F0

Provider: `rule_based` · 20 scenarios · 2026-12-16T20:57:29Z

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
