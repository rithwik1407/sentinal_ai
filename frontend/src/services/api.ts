// Typed client for the Sentinel REST API.

export type Phase =
  | "queued" | "planning" | "investigating" | "diagnosing" | "awaiting_approval"
  | "remediating" | "verifying" | "resolved" | "escalated" | "failed";

export interface Incident {
  id: string; title: string; description: string; service: string; severity: string; source: string;
  status: Phase; root_cause: string | null; root_cause_confidence: number | null; tool_call_count: number;
  retry_count: number; prompt_tokens: number; completion_tokens: number; created_at: string; updated_at: string;
  resolved_at: string | null; current_step: string | null; progress: number;
}

export interface Hypothesis { cause: string; description: string; confidence: number; evidence: string[] }
export interface PlanStep { tool: string; args: Record<string, unknown>; reason: string }
export interface ToolCallRecord {
  iteration: number; tool: string; args: Record<string, unknown>; status: string; attempts: number;
  duration_ms: number; result: Record<string, unknown> | null; error: string | null; idempotent_replay: boolean;
  reasoning?: string | null;
}
export interface LLMUsage { calls: number; prompt_tokens: number; completion_tokens: number; latency_ms_total: number; last_latency_ms: number }
export interface Verification { passed: boolean; reason: string; checks: VerificationCheck[]; criteria: Record<string, unknown> }
export interface VerificationCheck { poll: number; passed: boolean; status: string; error_rate_pct?: number; p95_latency_ms?: number }

export interface IncidentState {
  incident_id: string; phase: Phase; iteration: number; current_step: string; plan: string[];
  tool_history: ToolCallRecord[]; hypotheses: Hypothesis[]; root_cause: string | null; initial_root_cause: string | null;
  summary: string | null; remediation_plan: PlanStep[]; attempted_remediations: Record<string, unknown>[];
  remediation_attempts: number; pending_approval_id: string | null; verification: Verification | null;
  notes: string[]; llm: LLMUsage; provider: string; blocked_calls: number; retries: number; llm_disabled?: boolean;
  started_at: number | null; finished_at: number | null;
}

export interface Approval {
  id: string; incident_id: string; tool: string; args: Record<string, unknown>; risk: string; reason: string;
  evidence: string[]; idempotency_key: string; status: "pending" | "approved" | "rejected"; decided_by: string | null;
  decision_note: string | null; requested_at: string; decided_at: string | null;
}

export interface IncidentDetail extends Incident {
  state: IncidentState; report: Report | null; approvals: Approval[]; running: boolean;
}

export interface TimelineEvent { id: number; incident_id: string; type: string; message: string; data: Record<string, any>; created_at: string }

export interface Report {
  incident_id: string; title: string; service: string; status: string; summary: string | null;
  root_cause: { cause: string; description: string; confidence: number; evidence: string[] } | null;
  evidence: string[]; actions: Record<string, any>[]; verification: Verification | null; markdown: string;
  metrics: Record<string, number | string | null>; notes: string[]; generated_at: string;
}

export interface ToolInfo {
  name: string; description: string; category: string; permission: string; risk: string; timeout_seconds: number;
  requires_approval: boolean; enabled: boolean; unavailable_reason?: string | null; input_schema: Record<string, any>;
  stats: { calls: number; success: number; failure: number; blocked: number; avg_duration_ms: number };
}

export interface ServiceHealth {
  service: string; status: string; version: string; uptime_seconds: number; error_rate_pct: number;
  p95_latency_ms: number; replicas: { name: string; status: string; detail: string }[];
}

export interface Metrics {
  incidents: {
    total: number; active: number; resolved: number; escalated: number; failed: number; awaiting_approval: number;
    avg_resolution_seconds: number | null; agent_success_rate: number | null; total_tool_calls: number;
    total_tokens: number; root_causes: Record<string, number>;
  };
  services: Record<string, ServiceHealth>;
  recent_activity: TimelineEvent[];
  latest_evaluation: { id: string; provider: string; summary: Record<string, any> } | null;
  tools: { total_calls: number; success: number; blocked: number };
  provider: string;
  target?: string;
}

export interface Integration { connected: boolean; url?: string | null; needs?: string }
export interface ComponentStatus { ok: boolean; error?: string | null; [k: string]: any }
export interface TargetStatus {
  name: string; label: string; services: string[];
  integrations?: Record<string, Integration>;
  check_interval_seconds?: number; deep_check_interval_seconds?: number;
  checked_at?: number | null; components?: Record<string, ComponentStatus>;
  open_alerts?: { service: string; title: string; severity: string }[];
}

export interface Sample { ts: number; rps: number; error_rate: number; p95_ms: number; cpu: number; mem: number; db_conns: number; status: string }
export interface SimState {
  now: number;
  services: Record<string, ServiceHealth & { cpu_pct: number; memory_pct: number; rps: number; series: Sample[] }>;
  database: { connections_in_use: number; max: number; waiting: number };
  cache: { stale_ratio: number; keys: number };
  active_faults: { id: string; type: string; label: string; service: string; intensity: number; started_seconds_ago: number }[];
  resolved_faults: { type: string; service: string; resolved_by: string }[];
}
export interface FaultScenario { fault_type: string; label: string; description: string; default_service: string; auto_fixable: boolean }
export interface LogEntry { ts: number; service: string; level: string; message: string }

export interface RuntimeConfig {
  llm_provider: "auto" | "gemini" | "rule_based"; gemini_model: string; llm_fallback_to_rule_based: boolean;
  gemini_fallback_models: string[]; gemini_thinking_level: "off" | "minimal" | "low" | "medium" | "high";
  llm_timeout_seconds: number; llm_max_consecutive_failures: number;
  max_iterations: number; max_tool_retries: number; max_remediation_attempts: number;
  max_consecutive_blocked_calls: number; verification_checks: number; verification_interval_seconds: number;
  verification_settle_seconds: number; incident_timeout_seconds: number; auto_detect_incidents: boolean;
  auto_investigate: boolean; auto_approve_low_risk: boolean; sim_tool_failure_rate: number; disabled_tools: string[];
}
export interface SettingsInfo {
  config: RuntimeConfig; effective_provider: string; target?: { name: string; label: string; services: string[] }; gemini_key_configured: boolean; gemini_key_hint: string | null; database: string; redis: boolean; tools: string[];
}
export interface LlmTest {
  ok: boolean; provider: string; configured_model: string; model?: string; latency_ms?: number; reply?: string;
  error?: string; note?: string | null; thinking_level: string; fallback_models: string[];
}
export interface AuditEntry { id: number; actor: string; action: string; target: string; details: Record<string, unknown>; created_at: string }

export interface EvalResult {
  scenario_id: string; name: string; expected_root_cause: string; predicted_root_cause: string | null;
  root_cause_correct: boolean; first_diagnosis_correct: boolean; expected_outcome: string; outcome: string;
  outcome_correct: boolean; investigation_success: boolean; remediation_success: boolean | null;
  tool_selection_recall: number; tool_calls: number; retries: number; remediation_attempts: number;
  prompt_tokens: number; completion_tokens: number; avg_llm_latency_ms: number | null;
  resolution_seconds: number | null; error: string | null;
}
export interface EvalRun {
  id: string; provider: string; model: string | null; status: string; summary: Record<string, any>;
  results?: EvalResult[]; started_at: string; finished_at: string | null;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";
const KEY = import.meta.env.VITE_API_KEY as string | undefined;

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "X-Actor": localStorageGet("sentinel.actor") ?? "operator" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (KEY) headers["X-API-Key"] = KEY;
  const res = await fetch(`${BASE}${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.errors ?? j.detail);
    } catch { /* not json */ }
    throw new ApiError(res.status, msg);
  }
  const ct = res.headers.get("content-type") ?? "";
  return (ct.includes("application/json") ? res.json() : res.text()) as Promise<T>;
}

export function localStorageGet(k: string): string | null {
  try { return window.localStorage.getItem(k); } catch { return null; }
}
export function localStorageSet(k: string, v: string) {
  try { window.localStorage.setItem(k, v); } catch { /* storage unavailable */ }
}

export const api = {
  incidents: (status?: string) => request<Incident[]>("GET", `/api/incidents${status ? `?status=${status}` : ""}`),
  incident: (id: string) => request<IncidentDetail>("GET", `/api/incidents/${id}`),
  createIncident: (b: { title: string; service: string; description: string; severity: string; investigate: boolean }) =>
    request<Incident>("POST", "/api/incidents", b),
  investigate: (id: string) => request<{ submitted: boolean }>("POST", `/api/incidents/${id}/investigate`),
  timeline: (id: string, after = 0) => request<TimelineEvent[]>("GET", `/api/incidents/${id}/timeline?after=${after}`),
  approvals: (status?: string) => request<Approval[]>("GET", `/api/approvals${status ? `?status=${status}` : ""}`),
  approve: (id: string, note?: string) => request<Approval>("POST", `/api/approvals/${id}/approve`, { note }),
  reject: (id: string, note?: string) => request<Approval>("POST", `/api/approvals/${id}/reject`, { note }),
  tools: () => request<ToolInfo[]>("GET", "/api/tools"),
  metrics: () => request<Metrics>("GET", "/api/metrics"),
  target: () => request<TargetStatus>("GET", "/api/target"),
  targetCheck: () => request<TargetStatus & { opened_incidents: number }>("POST", "/api/target/check"),
  simState: () => request<SimState>("GET", "/api/simulator/state"),
  simScenarios: () => request<FaultScenario[]>("GET", "/api/simulator/scenarios"),
  simLogs: (service: string, level?: string) =>
    request<{ entries: LogEntry[]; by_level: Record<string, number> }>("GET", `/api/simulator/logs?service=${service}${level ? `&level=${level}` : ""}&limit=120`),
  trigger: (fault_type: string, service: string, intensity: number) =>
    request<{ id: string }>("POST", "/api/simulator/trigger", { fault_type, service, intensity }),
  reset: () => request<{ status: string }>("POST", "/api/simulator/reset"),
  report: (id: string) => request<Report>("GET", `/api/reports/${id}`),
  settings: () => request<SettingsInfo>("GET", "/api/settings"),
  updateSettings: (patch: Partial<RuntimeConfig>) => request<SettingsInfo>("PUT", "/api/settings", patch),
  testLlm: () => request<LlmTest>("POST", "/api/settings/test-llm"),
  audit: () => request<AuditEntry[]>("GET", "/api/audit?limit=60"),
  evalRuns: () => request<EvalRun[]>("GET", "/api/evaluation/runs"),
  evalRun: (id: string) => request<EvalRun>("GET", `/api/evaluation/runs/${id}`),
  startEval: (provider?: string) => request<{ id: string }>("POST", "/api/evaluation/run", { provider }),
  streamUrl: (id: string) => `${BASE}/api/incidents/${id}/stream`,
};
