import { RotateCcw, Zap } from "lucide-react";
import { useState } from "react";
import { ConfirmDialog, useFeedback } from "../components/feedback";
import { Chip, ErrorBanner, HealthDot, MiniChart, PageHeader, PageSkeleton, ScrollRegion } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

const SERVICES = ["orders-api", "payments-api", "checkout-api"];
const LEVEL_COLOR: Record<string, string> = { ERROR: "text-bad", WARN: "text-warn", INFO: "text-dim" };

export default function Simulator() {
  const { data: m } = usePoll(api.metrics, 0);
  if (m?.target && m.target !== "simulator") {
    return (
      <div>
        <PageHeader title="Simulator" sub="Off while Sentinel watches a real system." />
        <div className="panel p-4 text-muted">Sentinel is watching your live deployment, so fake failures are turned off and only real problems open incidents.
          To demo the simulator again, set <span className="mono">SENTINEL_TARGET=simulator</span> in backend/.env and restart.</div>
      </div>
    );
  }
  return <SimulatorPage />;
}

function SimulatorPage() {
  const { toast, announce } = useFeedback();
  const { data: sim, error, refresh } = usePoll(api.simState, 2000);
  const { data: scenarios } = usePoll(api.simScenarios, 0);
  const [svc, setSvc] = useState("orders-api");
  const [level, setLevel] = useState("");
  const { data: logs } = usePoll(() => api.simLogs(svc, level || undefined), 2000, [svc, level]);
  const [choice, setChoice] = useState<Record<string, { service: string; intensity: number }>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);

  const trigger = async (fault: string, label: string, defaultService: string) => {
    const c = choice[fault] ?? { service: defaultService, intensity: 1 };
    setBusy(fault);
    try {
      await api.trigger(fault, c.service, c.intensity);
      const msg = `${label} triggered on ${c.service}. An incident opens when an alert threshold is crossed.`;
      toast(msg);
      announce(msg);
      setSvc(c.service);
      refresh();
    } catch (e) { toast(e instanceof Error ? e.message : String(e), "error"); } finally { setBusy(null); }
  };
  const reset = async () => {
    setBusy("reset");
    try { await api.reset(); toast("Environment restored to a healthy baseline."); setConfirmReset(false); refresh(); }
    catch (e) { toast(e instanceof Error ? e.message : String(e), "error"); } finally { setBusy(null); }
  };

  if (!sim) return error ? <ErrorBanner error={error} /> : <PageSkeleton />;
  const s = sim.services[svc];

  return (
    <div>
      <PageHeader title="Incident simulator" sub="Trigger a failure. Metrics, logs and health change for real; the agent only sees what its tools return."
        actions={<button type="button" className="btn-ghost" disabled={!!busy} onClick={() => setConfirmReset(true)}><RotateCcw aria-hidden className="h-4 w-4" />Restore environment</button>} />
      <ErrorBanner error={error} />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[340px_minmax(0,1fr)]">
        <section aria-labelledby="scen-h">
          <h2 id="scen-h" className="sr-only">Failure scenarios</h2>
          <ul className="space-y-[7px]">
            {scenarios?.map((f) => {
              const active = sim.active_faults.find((a) => a.type === f.fault_type);
              const c = choice[f.fault_type] ?? { service: f.default_service, intensity: 1 };
              const set = (patch: Partial<typeof c>) => setChoice({ ...choice, [f.fault_type]: { ...c, ...patch } });
              return (
                <li key={f.fault_type} className={`panel px-[13px] py-[10px] transition-colors duration-300 ${active ? "border-[#7f2d32] bg-[#1a1012]" : "hover:border-line2"}`}>
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="font-medium">{f.label}</h3>
                    {active ? <Chip tone="red">● ACTIVE · {active.service}</Chip> : !f.auto_fixable && <Chip title="No tool can fix this automatically">needs human</Chip>}
                  </div>
                  <p className="mt-1 text-[12px] text-muted">{f.description}</p>
                  <div className="mt-2.5 flex flex-wrap items-center gap-2">
                    <select aria-label={`Service for ${f.label}`} className="input w-[136px]" value={c.service} onChange={(e) => set({ service: e.target.value })}>
                      {SERVICES.map((x) => <option key={x}>{x}</option>)}
                    </select>
                    <input type="range" min={0.3} max={1} step={0.1} value={c.intensity} aria-label={`Intensity for ${f.label}`}
                      aria-valuetext={`${Math.round(c.intensity * 100)} percent`} className="w-20 accent-[#8b7cf6]" onChange={(e) => set({ intensity: Number(e.target.value) })} />
                    <span aria-hidden className="mono w-8 text-[11px] text-dim">{c.intensity.toFixed(1)}</span>
                    <button type="button" className="btn-primary ml-auto" disabled={!!busy} onClick={() => trigger(f.fault_type, f.label, f.default_service)}
                      aria-label={`Trigger ${f.label}`}><Zap aria-hidden className="h-3.5 w-3.5" />{busy === f.fault_type ? "…" : "Trigger"}</button>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>

        <div className="min-w-0 space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <div role="group" aria-label="Service to inspect" className="flex flex-wrap gap-2">
              {SERVICES.map((x) => (
                <button type="button" key={x} aria-pressed={svc === x} onClick={() => setSvc(x)}
                  className={`flex items-center gap-2 rounded-lg border px-3 py-2 transition-colors duration-150 ${svc === x ? "border-accent bg-panel2" : "border-line bg-panel hover:bg-panel2"}`}>
                  <HealthDot status={sim.services[x].status} />{x}<span className="text-[11px] text-dim">{sim.services[x].status}</span>
                </button>
              ))}
            </div>
            <div className="ml-auto flex flex-wrap items-center gap-4 text-[12px] text-muted">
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
            ] as const).map(([label, key, thr, max, unit, cur]) => {
              const bad = Number(String(cur).replace(/[^\d.]/g, "")) > thr;
              return (
                <section key={key} aria-label={`${svc} ${label}`} className="panel px-[14px] py-3">
                  <div className="flex items-baseline justify-between"><span className="text-muted">{label}</span><span className={`text-[18px] font-semibold transition-colors duration-300 ${bad ? "text-bad" : "text-ok"}`}>{cur}</span></div>
                  <div className="mt-1.5 h-24"><MiniChart data={s.series as never} dataKey={key} threshold={thr} max={max} unit={unit} label={`${svc} ${label}`} /></div>
                </section>
              );
            })}
          </div>

          <section aria-labelledby="logs-h" className="panel">
            <div className="panel-h">
              <h2 id="logs-h">Live logs · {svc}</h2>
              <span className="flex items-center gap-3 font-normal">
                {logs && Object.entries(logs.by_level).map(([k, v]) => <span key={k} className={`text-[11.5px] ${LEVEL_COLOR[k]}`}>{k} {v}</span>)}
                <select aria-label="Log level" className="input w-[120px]" value={level} onChange={(e) => setLevel(e.target.value)}>
                  <option value="">All levels</option><option>ERROR</option><option>WARN</option><option>INFO</option>
                </select>
              </span>
            </div>
            <ScrollRegion label={`Log lines for ${svc}, newest first`} className="mono h-[330px] px-[14px] py-2 text-[11.5px] leading-[1.75]">
              {logs?.entries.slice().reverse().map((l, i) => (
                <div key={`${l.ts}-${i}`} className="whitespace-nowrap">
                  <span className="text-dim">{new Date(l.ts * 1000).toLocaleTimeString()}</span>{" "}
                  <span className={`inline-block w-12 ${LEVEL_COLOR[l.level]}`}>{l.level}</span>
                  <span className={l.level === "INFO" ? "text-muted" : "text-fg"}>{l.message}</span>
                </div>
              ))}
            </ScrollRegion>
          </section>

          {sim.resolved_faults.length > 0 && (
            <section aria-labelledby="gt-h" className="panel p-3 text-[12px] text-muted">
              <h2 id="gt-h" className="label mb-1">Recently resolved faults (ground truth)</h2>
              <ul>{sim.resolved_faults.slice().reverse().map((f, i) => <li key={i}>{f.type.replace(/_/g, " ")} on {f.service}, fixed by <span className="mono">{f.resolved_by}</span></li>)}</ul>
            </section>
          )}
        </div>
      </div>

      <ConfirmDialog open={confirmReset} busy={busy === "reset"} onClose={() => setConfirmReset(false)} onConfirm={reset}
        title="Restore the environment?" confirmLabel="Restore" tone="danger">
        All active faults are cleared and services return to a healthy baseline. Open incidents stay as they are.
      </ConfirmDialog>
    </div>
  );
}
