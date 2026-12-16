"""Prometheus metrics. Exposed at GET /metrics."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

from app.agent.executor import ExecutionResult


class AgentMetrics:
    def __init__(self, registry: CollectorRegistry | None = None, enabled: bool = True) -> None:
        self.enabled = enabled
        if not enabled:
            return
        r = registry or CollectorRegistry()
        self.registry = r
        self.tool_calls = Counter("sentinel_tool_calls_total", "Tool executions", ["tool", "status"], registry=r)
        self.tool_duration = Histogram("sentinel_tool_duration_seconds", "Tool execution time", ["tool"],
                                       buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10), registry=r)
        self.tool_retries = Counter("sentinel_tool_retries_total", "Tool retries", ["tool"], registry=r)
        self.tool_blocked_total = Counter("sentinel_tool_blocked_total", "Calls blocked by the runtime",
                                          ["tool"], registry=r)
        self.llm_calls = Counter("sentinel_llm_calls_total", "Model calls", ["provider"], registry=r)
        self.llm_errors = Counter("sentinel_llm_errors_total", "Failed model calls", registry=r)
        self.llm_latency = Histogram("sentinel_llm_latency_seconds", "Model latency", ["provider"],
                                     buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 16, 32), registry=r)
        self.llm_tokens = Counter("sentinel_llm_tokens_total", "Tokens", ["provider", "kind"], registry=r)
        self.incidents = Counter("sentinel_incidents_finished_total", "Finished incidents", ["outcome"], registry=r)
        self.incident_duration = Histogram("sentinel_incident_duration_seconds", "Alert to outcome",
                                           buckets=(10, 30, 60, 120, 300, 600, 1200), registry=r)
        self.approvals = Counter("sentinel_approvals_requested_total", "Approval requests", ["risk"], registry=r)
        self.remediations = Counter("sentinel_remediations_total", "Remediation executions",
                                    ["tool", "status"], registry=r)
        self.active_incidents = Gauge("sentinel_active_incidents", "Open incidents", registry=r)
        self.service_error_rate = Gauge("sentinel_sim_error_rate_pct", "Simulated error rate", ["service"], registry=r)
        self.service_p95 = Gauge("sentinel_sim_p95_ms", "Simulated p95 latency", ["service"], registry=r)
        self.service_cpu = Gauge("sentinel_sim_cpu_pct", "Simulated CPU", ["service"], registry=r)

    @classmethod
    def noop(cls) -> AgentMetrics:
        return cls(enabled=False)

    def tool_result(self, res: ExecutionResult) -> None:
        if not self.enabled:
            return
        self.tool_calls.labels(res.tool, res.status).inc()
        self.tool_duration.labels(res.tool).observe(res.duration_ms / 1000)
        if res.retries:
            self.tool_retries.labels(res.tool).inc(res.retries)

    def tool_blocked(self, tool: str) -> None:
        if self.enabled:
            self.tool_blocked_total.labels(tool).inc()

    def llm_call(self, provider: str, latency_s: float, prompt: int, completion: int) -> None:
        if not self.enabled:
            return
        self.llm_calls.labels(provider).inc()
        self.llm_latency.labels(provider).observe(latency_s)
        self.llm_tokens.labels(provider, "prompt").inc(prompt)
        self.llm_tokens.labels(provider, "completion").inc(completion)

    def llm_error(self) -> None:
        if self.enabled:
            self.llm_errors.inc()

    def approval_requested(self, risk: str) -> None:
        if self.enabled:
            self.approvals.labels(risk).inc()

    def remediation(self, tool: str, status: str) -> None:
        if self.enabled:
            self.remediations.labels(tool, status).inc()

    def incident_finished(self, outcome: str, duration_s: float) -> None:
        if self.enabled:
            self.incidents.labels(outcome).inc()
            self.incident_duration.observe(max(0.0, duration_s))
