import { RotateCcw, Zap } from "lucide-react";
import { useState } from "react";
import { Chip, ErrorBanner, HealthDot, MiniChart, PageHeader, Spinner } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

const SERVICES = ["orders-api", "payments-api", "checkout-api"];
const LEVEL_COLOR: Record<string, string> = { ERROR: "text-bad", WARN: "text-warn", INFO: "text-dim" };

export default function Simulator() {
  const { data: sim, error, refresh } = usePoll(api.simState, 2000);
  const { data: scenarios } = usePoll(api.simScenarios, 0);
  const [svc, setSvc] = useState("orders-api");
  const [level, setLevel] = useState("");
  const { data: logs } = usePoll(() => api.simLogs(svc, level || undefined), 2000, [svc, level]);
  const [choice, setChoice] = useState<Record<string, { service: string; intensity: number }>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const trigger = async (fault: string, defaultService: string) => {
    const c = choice[fault] ?? { service: defaultService, intensity: 1 };
    setBusy(true);
    try {
      await api.trigger(fault, c.service, c.intensity);
      setMsg(`Triggered ${fault} on ${c.service}. The alert monitor opens an incident when thresholds are crossed.`);
      setSvc(c.service);
      refresh();
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const reset = async () => {
    setBusy(true);
    try { await api.reset(); setMsg("Environment restored to a healthy baseline."); refresh(); } finally { setBusy(false); }
  };

  if (!sim) return error ? <ErrorBanner error={error} /> : <Spinner />;
  const s = sim.services[svc];

  return (
    <div>
      <PageHeader title="Incident simulator" sub="Inject failures into the simulated production environment. Metrics, logs and health change for real; the agent only sees what the tools return."
        actions={<button className="btn-ghost" disabled={busy} onClick={reset}><RotateCcw className="h-4 w-4" />Restore environment</button>} />
      <ErrorBanner error={error} />
      {msg && <div className="mb-4 rounded-lg border border-accent/30 bg-accent/10 px-3 py-2 text-accent2">{msg}</div>}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[360px_1fr]">
        <div className="space-y-2">
          {scenarios?.map((f) => {
            const active = sim.active_faults.find((a) => a.type === f.fault_type);
            const c = choice[f.fault_type] ?? { service: f.default_service, intensity: 1 };
            return (
              <div key={f.fault_type} className={`panel p-3 ${active ? "border-bad/50 bg-bad/5" : ""}`}>
                <div className="flex items-center justify-between">
                  <span className="font-medium">{f.label}</span>
                  {active ? <Chip tone="red">● ACTIVE on {active.service}</Chip> : !f.auto_fixable && <Chip>needs human</Chip>}
                </div>
                <p className="mt-1 text-[12px] text-muted">{f.description}</p>
                <div className="mt-2 flex items-center gap-2">
                  <select className="input w-[140px]" value={c.service} onChange={(e) => setChoice({ ...choice, [f.fault_type]: { ...c, service: e.target.value } })}>
                    {SERVICES.map((x) => <option key={x}>{x}</option>)}
                  </select>
                  <input type="range" min={0.3} max={1} step={0.1} value={c.intensity} className="w-20 accent-[#8b7cf6]"
                    onChange={(e) => setChoice({ ...choice, [f.fault_type]: { ...c, intensity: Number(e.target.value) } })} />
                  <span className="mono w-8 text-[11px] text-dim">{c.intensity.toFixed(1)}</span>
                  <button className="btn-primary ml-auto" disabled={busy} onClick={() => trigger(f.fault_type, f.default_service)}><Zap className="h-3.5 w-3.5" />Trigger</button>
                </div>
              </div>
            );
          })}
        </div>

        <div className="min-w-0 space-y-4">
          <div className="flex flex-wrap gap-2">
            {SERVICES.map((x) => (
              <button key={x} onClick={() => setSvc(x)} className={`flex items-center gap-2 rounded-lg border px-3 py-2 ${svc === x ? "border-accent bg-panel2" : "border-line bg-panel hover:bg-panel2"}`}>
                <HealthDot status={sim.services[x].status} />{x}<span className="text-[11px] text-dim">{sim.services[x].status}</span>
              </button>
            ))}
            <div className="ml-auto flex items-center gap-4 text-[12px] text-muted">
              <span>DB pool <span className={sim.database.connections_in_use >= 95 ? "text-bad" : "text-fg"}>{sim.database.connections_in_use}/{sim.database.max}</span>{sim.database.waiting ? <span className="text-bad"> · {sim.database.waiting} waiting</span> : ""}</span>
              <span>Cache stale <span className={sim.cache.stale_ratio > 0.05 ? "text-bad" : "text-fg"}>{(sim.cache.stale_ratio * 100).toFixed(1)}%</span></span>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3 2xl:grid-cols-4">
            {([
              ["Error rate (5xx)", "error_rate", 5, 50, "%", `${s.error_rate_pct}%`],
              ["p95 latency", "p95_ms", 500, 3200, " ms", `${Math.round(s.p95_latency_ms)} ms`],
              ["CPU", "cpu", 85, 100, "%", `${s.cpu_pct}%`],
              ["Memory", "mem", 90, 100, "%", `${s.memory_pct}%`],
            ] as const).map(([label, key, thr, max, unit, cur]) => (
              <div key={key} className="panel p-3">
                <div className="flex items-baseline justify-between"><span className="text-muted">{label}</span><span className="text-[17px] font-semibold">{cur}</span></div>
                <div className="mt-2 h-24"><MiniChart data={s.series as never} dataKey={key} threshold={thr} max={max} unit={unit} /></div>
              </div>
            ))}
          </div>

          <div className="panel">
            <div className="panel-h">
              <span>Logs · {svc}</span>
              <span className="flex items-center gap-2 font-normal">
                {logs && Object.entries(logs.by_level).map(([k, v]) => <span key={k} className={`text-[11.5px] ${LEVEL_COLOR[k]}`}>{k} {v}</span>)}
                <select className="input w-[110px]" value={level} onChange={(e) => setLevel(e.target.value)}>
                  <option value="">All levels</option><option>ERROR</option><option>WARN</option><option>INFO</option>
                </select>
              </span>
            </div>
            <div className="mono h-[330px] overflow-auto px-4 py-2 text-[11.5px] leading-[1.8]">
              {logs?.entries.slice().reverse().map((l, i) => (
                <div key={i} className="whitespace-nowrap">
                  <span className="text-dim">{new Date(l.ts * 1000).toLocaleTimeString()}</span>{" "}
                  <span className={`inline-block w-12 ${LEVEL_COLOR[l.level]}`}>{l.level}</span>
                  <span className={l.level === "INFO" ? "text-muted" : "text-fg"}>{l.message}</span>
                </div>
              ))}
            </div>
          </div>

          {sim.resolved_faults.length > 0 && (
            <div className="panel p-3 text-[12px] text-muted">
              <div className="label mb-1">Recently resolved faults (ground truth)</div>
              {sim.resolved_faults.slice().reverse().map((f, i) => <div key={i}>{f.type} on {f.service} — fixed by <span className="mono">{f.resolved_by}</span></div>)}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
