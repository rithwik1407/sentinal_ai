# Monitoring (optional, no Docker)

Sentinel exposes Prometheus metrics at `http://localhost:8000/metrics`. The dashboard already shows the
important numbers, so this is optional.

1. **Prometheus**: download the binary for your OS from https://prometheus.io/download/, then from the repo root:
   ```
   prometheus --config.file=monitoring/prometheus.yml
   ```
   Open http://localhost:9090.
2. **Grafana**: install from https://grafana.com/grafana/download (Windows installer available). Copy
   `monitoring/grafana/provisioning/*` into Grafana's `conf/provisioning/` folder and set the dashboards provider path
   (`monitoring/grafana/provisioning/dashboards/sentinel.yml`) to the full path of `monitoring/grafana/dashboards`.
   Restart Grafana and open the **Sentinel** dashboard. Or simply add Prometheus (`http://localhost:9090`) as a data
   source and import `monitoring/grafana/dashboards/sentinel.json`.

Metrics include tool calls, tool latency, retries, blocked calls, model calls, tokens and latency, approvals,
remediations, finished incidents, and the simulated services' error rate, p95 latency and CPU.
