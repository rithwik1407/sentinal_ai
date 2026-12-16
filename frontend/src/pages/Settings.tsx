import { Save } from "lucide-react";
import { useEffect, useState } from "react";
import { Chip, ErrorBanner, PageHeader, Spinner, timeAgo } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api, localStorageGet, localStorageSet, type RuntimeConfig } from "../services/api";

type NumKey = { [K in keyof RuntimeConfig]: RuntimeConfig[K] extends number ? K : never }[keyof RuntimeConfig];
const NUMBERS: [NumKey, string, number, number, number][] = [
  ["max_iterations", "Max iterations per investigation round", 1, 50, 1],
  ["max_tool_retries", "Max retries per tool call", 0, 5, 1],
  ["max_remediation_attempts", "Max remediation attempts", 1, 5, 1],
  ["max_consecutive_blocked_calls", "Blocked calls before forced conclusion", 1, 10, 1],
  ["verification_checks", "Consecutive healthy checks to verify", 1, 10, 1],
  ["verification_interval_seconds", "Seconds between checks", 0, 60, 0.5],
  ["verification_settle_seconds", "Settle time after a fix (s)", 0, 120, 1],
  ["incident_timeout_seconds", "Incident time budget (s)", 30, 7200, 30],
  ["sim_tool_failure_rate", "Simulated telemetry failure rate", 0, 0.5, 0.01],
];

export default function SettingsPage() {
  const { data, error, refresh } = usePoll(api.settings, 0);
  const { data: audit } = usePoll(api.audit, 5000);
  const [cfg, setCfg] = useState<RuntimeConfig | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [actor, setActor] = useState(localStorageGet("sentinel.actor") ?? "operator");

  useEffect(() => { if (data) setCfg(data.config); }, [data]);
  if (!data || !cfg) return error ? <ErrorBanner error={error} /> : <Spinner />;

  const save = async () => {
    setErr(null);
    try {
      await api.updateSettings(cfg);
      localStorageSet("sentinel.actor", actor);
      setMsg("Saved. New values apply to the next agent step.");
      refresh();
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  };
  const toggleTool = (t: string) => setCfg({ ...cfg, disabled_tools: cfg.disabled_tools.includes(t) ? cfg.disabled_tools.filter((x) => x !== t) : [...cfg.disabled_tools, t] });

  return (
    <div>
      <PageHeader title="Settings" sub="Agent limits, model provider, tool permissions and simulation. Changes are validated, persisted and audited."
        actions={<button className="btn-primary" onClick={save}><Save className="h-4 w-4" />Save changes</button>} />
      <ErrorBanner error={error || err} />
      {msg && <div className="mb-4 rounded-lg border border-ok/30 bg-ok/10 px-3 py-2 text-ok">{msg}</div>}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <div className="panel">
          <div className="panel-h">AI provider</div>
          <div className="space-y-3 p-4">
            <div className="flex flex-wrap items-center gap-2 text-muted">
              Effective planner: <Chip tone="violet">{data.effective_provider}</Chip>
              Gemini key: {data.gemini_key_configured ? <Chip tone="green">configured</Chip> : <Chip tone="amber">not set (GEMINI_API_KEY)</Chip>}
            </div>
            <label className="block"><div className="label mb-1">Provider</div>
              <select className="input" value={cfg.llm_provider} onChange={(e) => setCfg({ ...cfg, llm_provider: e.target.value as RuntimeConfig["llm_provider"] })}>
                <option value="auto">Auto (Gemini if a key is set, else rule-based)</option>
                <option value="gemini">Gemini</option>
                <option value="rule_based">Rule-based playbook (offline)</option>
              </select></label>
            <label className="block"><div className="label mb-1">Gemini model</div>
              <input className="input mono" value={cfg.gemini_model} onChange={(e) => setCfg({ ...cfg, gemini_model: e.target.value })} /></label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={cfg.llm_fallback_to_rule_based} onChange={(e) => setCfg({ ...cfg, llm_fallback_to_rule_based: e.target.checked })} />
              Fall back to the playbook for a step if a model call fails (recorded in the timeline)</label>
            <div className="text-[12px] text-dim">The API key is read from the environment only and is never stored or shown.</div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-h">Agent limits</div>
          <div className="grid grid-cols-1 gap-3 p-4 md:grid-cols-2">
            {NUMBERS.map(([k, label, min, max, step]) => (
              <label key={k}><div className="label mb-1">{label}</div>
                <input type="number" className="input mono" min={min} max={max} step={step} value={cfg[k]}
                  onChange={(e) => setCfg({ ...cfg, [k]: Number(e.target.value) })} /></label>
            ))}
          </div>
        </div>

        <div className="panel">
          <div className="panel-h">Tool permissions</div>
          <div className="grid grid-cols-1 gap-1.5 p-4 md:grid-cols-2">
            {data.tools.map((t) => (
              <label key={t} className="flex items-center gap-2"><input type="checkbox" checked={!cfg.disabled_tools.includes(t)} onChange={() => toggleTool(t)} /><span className="mono text-[12.5px]">{t}</span></label>
            ))}
          </div>
        </div>

        <div className="panel">
          <div className="panel-h">Automation and identity</div>
          <div className="space-y-3 p-4">
            <label className="flex items-center gap-2"><input type="checkbox" checked={cfg.auto_detect_incidents} onChange={(e) => setCfg({ ...cfg, auto_detect_incidents: e.target.checked })} />Open incidents automatically when alerts fire</label>
            <label className="flex items-center gap-2"><input type="checkbox" checked={cfg.auto_investigate} onChange={(e) => setCfg({ ...cfg, auto_investigate: e.target.checked })} />Start the agent automatically on new alerts</label>
            <label className="block"><div className="label mb-1">Your name in the audit log (X-Actor)</div>
              <input className="input" value={actor} onChange={(e) => setActor(e.target.value)} /></label>
            <div className="text-[12px] text-dim">Storage: {data.database} · Redis: {data.redis ? "connected" : "not configured (in-memory fallbacks)"}</div>
          </div>
        </div>
      </div>

      <div className="panel mt-4">
        <div className="panel-h">Audit log</div>
        <div className="max-h-[300px] overflow-auto">
          {audit?.map((a) => (
            <div key={a.id} className="flex gap-3 border-b border-line/60 px-4 py-2 text-[12.5px]">
              <span className="w-16 shrink-0 text-dim">{timeAgo(a.created_at)}</span>
              <span className="w-28 shrink-0">{a.actor}</span>
              <span className="mono w-40 shrink-0 text-accent2">{a.action}</span>
              <span className="mono w-28 shrink-0 text-muted">{a.target}</span>
              <span className="mono truncate text-dim">{JSON.stringify(a.details)}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
