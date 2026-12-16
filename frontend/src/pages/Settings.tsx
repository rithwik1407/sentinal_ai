import { RotateCcw, Save } from "lucide-react";
import { useEffect, useId, useMemo, useState } from "react";
import { useFeedback } from "../components/feedback";
import { Chip, ErrorBanner, PageHeader, PageSkeleton, ScrollRegion, Switch, timeAgo } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api, localStorageGet, localStorageSet, type RuntimeConfig } from "../services/api";

type NumKey = { [K in keyof RuntimeConfig]: RuntimeConfig[K] extends number ? K : never }[keyof RuntimeConfig];
const NUMBERS: [NumKey, string, number, number, number][] = [
  ["max_iterations", "Max iterations per investigation round", 1, 50, 1],
  ["max_tool_retries", "Max retries per tool call", 0, 5, 1],
  ["max_remediation_attempts", "Max remediation attempts", 1, 5, 1],
  ["max_consecutive_blocked_calls", "Blocked calls before forced conclusion", 1, 10, 1],
  ["verification_checks", "Healthy checks in a row to verify", 1, 10, 1],
  ["verification_interval_seconds", "Seconds between checks", 0, 60, 0.5],
  ["verification_settle_seconds", "Settle time after a fix (s)", 0, 120, 1],
  ["incident_timeout_seconds", "Incident time budget (s)", 30, 7200, 30],
  ["sim_tool_failure_rate", "Simulated telemetry failure rate", 0, 0.5, 0.01],
];

function NumberField({ k, label, min, max, step, value, onChange }: { k: string; label: string; min: number; max: number; step: number; value: number; onChange: (v: number) => void }) {
  const id = useId();
  const invalid = Number.isNaN(value) || value < min || value > max;
  return (
    <div>
      <label htmlFor={id} className="label mb-1 block">{label}</label>
      <input id={id} name={k} type="number" inputMode="decimal" className={`input mono ${invalid ? "border-bad" : ""}`} min={min} max={max} step={step}
        value={Number.isNaN(value) ? "" : value} aria-invalid={invalid} aria-describedby={`${id}-r`} onChange={(e) => onChange(e.target.valueAsNumber)} />
      <p id={`${id}-r`} className={`mt-0.5 text-[11px] ${invalid ? "text-bad" : "text-dim"}`}>{invalid ? `Enter a value from ${min} to ${max}` : `${min} – ${max}`}</p>
    </div>
  );
}

export default function SettingsPage() {
  const { toast } = useFeedback();
  const ids = { provider: useId(), model: useId(), actor: useId() };
  const { data, error, refresh } = usePoll(api.settings, 0);
  const { data: audit } = usePoll(api.audit, 5000);
  const [cfg, setCfg] = useState<RuntimeConfig | null>(null);
  const [actor, setActor] = useState(localStorageGet("sentinel.actor") ?? "operator");
  const [saving, setSaving] = useState(false);

  useEffect(() => { if (data) setCfg(data.config); }, [data]);
  const dirty = useMemo(() => !!data && !!cfg && JSON.stringify(data.config) !== JSON.stringify(cfg), [data, cfg]);
  const invalid = !!cfg && NUMBERS.some(([k, , min, max]) => Number.isNaN(cfg[k]) || cfg[k] < min || cfg[k] > max);
  if (!data || !cfg) return error ? <ErrorBanner error={error} /> : <PageSkeleton />;

  const save = async () => {
    setSaving(true);
    try {
      await api.updateSettings(cfg);
      localStorageSet("sentinel.actor", actor);
      toast("Settings saved. New values apply from the agent's next step.");
      refresh();
    } catch (e) { toast(e instanceof Error ? e.message : String(e), "error"); } finally { setSaving(false); }
  };
  const toggleTool = (t: string, on: boolean) => setCfg({ ...cfg, disabled_tools: on ? cfg.disabled_tools.filter((x) => x !== t) : [...cfg.disabled_tools, t] });

  return (
    <div>
      <PageHeader title="Settings" sub="Model provider, agent limits, tool permissions and simulation. Changes are validated, saved and audited."
        badge={dirty ? <Chip tone="amber">Unsaved changes</Chip> : undefined}
        actions={<>
          {dirty && <button type="button" className="btn-ghost animate-fade-in" onClick={() => setCfg(data.config)}><RotateCcw aria-hidden className="h-4 w-4" />Discard</button>}
          <button type="button" className="btn-primary" onClick={save} disabled={!dirty || invalid || saving}><Save aria-hidden className="h-4 w-4" />{saving ? "Saving…" : "Save changes"}</button>
        </>} />
      <ErrorBanner error={error} />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <section aria-labelledby="ai-h" className="panel">
          <h2 id="ai-h" className="panel-h">AI provider</h2>
          <div className="space-y-3.5 p-4">
            <p className="flex flex-wrap items-center gap-2 text-muted">
              Active planner: <Chip tone="violet">{data.effective_provider}</Chip>
              Gemini key: {data.gemini_key_configured ? <Chip tone="green">configured</Chip> : <Chip tone="amber">not set (GEMINI_API_KEY)</Chip>}
            </p>
            <div><label htmlFor={ids.provider} className="label mb-1 block">Provider</label>
              <select id={ids.provider} className="input" value={cfg.llm_provider} onChange={(e) => setCfg({ ...cfg, llm_provider: e.target.value as RuntimeConfig["llm_provider"] })}>
                <option value="auto">Auto (Gemini if a key is set, else rule-based)</option>
                <option value="gemini">Gemini</option>
                <option value="rule_based">Rule-based playbook (offline)</option>
              </select></div>
            <div><label htmlFor={ids.model} className="label mb-1 block">Gemini model</label>
              <input id={ids.model} className="input mono" value={cfg.gemini_model} onChange={(e) => setCfg({ ...cfg, gemini_model: e.target.value })} /></div>
            <Switch checked={cfg.llm_fallback_to_rule_based} onChange={(v) => setCfg({ ...cfg, llm_fallback_to_rule_based: v })}
              label="Fall back to the playbook if a model call fails" description="Recorded in the timeline whenever it happens." />
            <p className="text-[12px] text-dim">The API key is read from the environment only. It is never stored or shown here.</p>
          </div>
        </section>

        <section aria-labelledby="lim-h" className="panel">
          <h2 id="lim-h" className="panel-h">Agent limits</h2>
          <div className="grid grid-cols-1 gap-3 p-4 md:grid-cols-2">
            {NUMBERS.map(([k, label, min, max, step]) => (
              <NumberField key={k} k={k} label={label} min={min} max={max} step={step} value={cfg[k]} onChange={(v) => setCfg({ ...cfg, [k]: v })} />
            ))}
          </div>
        </section>

        <section aria-labelledby="perm-h" className="panel">
          <h2 id="perm-h" className="panel-h">Tool permissions</h2>
          <div className="grid grid-cols-1 gap-3 p-4 md:grid-cols-2">
            {data.tools.map((t) => (
              <Switch key={t} checked={!cfg.disabled_tools.includes(t)} onChange={(on) => toggleTool(t, on)} label={t} />
            ))}
          </div>
        </section>

        <section aria-labelledby="auto-h" className="panel">
          <h2 id="auto-h" className="panel-h">Automation and identity</h2>
          <div className="space-y-3.5 p-4">
            <Switch checked={cfg.auto_detect_incidents} onChange={(v) => setCfg({ ...cfg, auto_detect_incidents: v })} label="Open incidents automatically when alerts fire" />
            <Switch checked={cfg.auto_investigate} onChange={(v) => setCfg({ ...cfg, auto_investigate: v })} label="Start the agent automatically on new alerts" />
            <div><label htmlFor={ids.actor} className="label mb-1 block">Your name in the audit log</label>
              <input id={ids.actor} className="input" value={actor} onChange={(e) => setActor(e.target.value)} onBlur={() => localStorageSet("sentinel.actor", actor)} />
              <p className="mt-0.5 text-[11px] text-dim">Sent as the X-Actor header on approvals and changes.</p></div>
            <p className="text-[12px] text-dim">Storage: {data.database} · Redis: {data.redis ? "connected" : "not configured (in-memory fallbacks)"}</p>
          </div>
        </section>
      </div>

      <section aria-labelledby="audit-h" className="panel mt-4">
        <h2 id="audit-h" className="panel-h">Audit log</h2>
        <ScrollRegion label="Audit log entries" className="max-h-[300px]">
          <ol>{audit?.map((a) => (
            <li key={a.id} className="flex gap-3 border-b border-line/60 px-4 py-2 text-[12.5px]">
              <span className="w-16 shrink-0 text-dim">{timeAgo(a.created_at)}</span>
              <span className="w-28 shrink-0 truncate">{a.actor}</span>
              <span className="mono w-40 shrink-0 text-accent2">{a.action}</span>
              <span className="mono hidden w-28 shrink-0 text-muted sm:block">{a.target}</span>
              <span className="mono truncate text-dim">{JSON.stringify(a.details)}</span>
            </li>
          ))}</ol>
        </ScrollRegion>
      </section>
    </div>
  );
}
