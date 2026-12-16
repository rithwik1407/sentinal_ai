import { FlaskConical, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Chip, Empty, ErrorBanner, PageHeader, Spinner, Stat, causeLabel, fmtDuration, pct } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api, type EvalRun } from "../services/api";

export default function Evaluation() {
  const { data: runs, error, refresh } = usePoll(api.evalRuns, 2500);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<EvalRun | null>(null);
  const [provider, setProvider] = useState("auto");
  const [err, setErr] = useState<string | null>(null);

  const current = selected ?? runs?.[0]?.id ?? null;
  useEffect(() => {
    if (!current) return;
    let alive = true;
    const load = () => api.evalRun(current).then((d) => alive && setDetail(d)).catch(() => undefined);
    load();
    const t = window.setInterval(load, 2500);
    return () => { alive = false; window.clearInterval(t); };
  }, [current]);

  const start = async () => {
    setErr(null);
    try { const r = await api.startEval(provider); setSelected(r.id); refresh(); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  };

  const s = detail?.summary ?? {};
  const running = detail?.status === "running";

  return (
    <div>
      <PageHeader title="Evaluation" sub="20 benchmark incidents with known root causes, run in isolated sandboxes. Every run is reported, including failures."
        actions={<>
          <select className="input w-[150px]" value={provider} onChange={(e) => setProvider(e.target.value)}>
            <option value="auto">Auto provider</option><option value="gemini">Gemini</option><option value="rule_based">Rule-based</option>
          </select>
          <button className="btn-primary" onClick={start} disabled={runs?.some((r) => r.status === "running")}><FlaskConical className="h-4 w-4" />Run benchmark</button>
        </>} />
      <ErrorBanner error={error || err} />
      {!runs ? <Spinner /> : !runs.length ? <div className="panel"><Empty>No benchmark runs yet. Start one to measure the agent.</Empty></div> : (
        <>
          <div className="mb-4 flex flex-wrap gap-2">
            {runs.map((r) => (
              <button key={r.id} onClick={() => setSelected(r.id)} className={`rounded-lg border px-3 py-1.5 text-[12px] ${current === r.id ? "border-accent bg-panel2" : "border-line bg-panel"}`}>
                <span className="mono">{r.id}</span> · {r.provider} · <span className={r.status === "done" ? "text-ok" : r.status === "error" ? "text-bad" : "text-warn"}>{r.status}</span>
              </button>
            ))}
          </div>
          {detail && (
            <>
              {running && <div className="mb-3 flex items-center gap-2 text-accent2"><Loader2 className="h-4 w-4 animate-spin" />Running… {detail.results?.length ?? 0}/{s.total ?? 20} scenarios</div>}
              {detail.status === "error" && <ErrorBanner error={String(s.error)} />}
              {detail.status === "done" && (
                <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
                  <Stat label="Investigation success" value={pct(s.investigation_success_rate)} tone={s.investigation_success_rate >= 0.8 ? "ok" : "warn"} />
                  <Stat label="Root cause accuracy" value={pct(s.root_cause_accuracy)} />
                  <Stat label="Right first time" value={pct(s.first_diagnosis_accuracy)} />
                  <Stat label="Tool selection" value={pct(s.tool_selection_accuracy)} />
                  <Stat label="Remediation success" value={pct(s.remediation_success_rate)} />
                  <Stat label="Avg resolution" value={fmtDuration(s.avg_resolution_seconds)} hint="simulated time" />
                  <Stat label="Avg tool calls" value={s.avg_tool_calls ?? "—"} hint={`${s.total_retries} retries total`} />
                  <Stat label="Tokens" value={((s.total_prompt_tokens ?? 0) + (s.total_completion_tokens ?? 0)).toLocaleString()}
                    hint={s.estimated_cost_usd !== null && s.estimated_cost_usd !== undefined ? `$${s.estimated_cost_usd}` : s.avg_llm_latency_ms ? `${s.avg_llm_latency_ms} ms avg latency` : "no model calls"} />
                </div>
              )}
              <div className="panel overflow-hidden">
                <table className="w-full">
                  <thead><tr>{["#", "Scenario", "Expected", "Predicted", "Outcome", "Calls", "Retries", "Tokens", "Result"].map((h) => <th key={h} className="th">{h}</th>)}</tr></thead>
                  <tbody>
                    {(detail.results ?? []).map((r) => (
                      <tr key={r.scenario_id} className={r.investigation_success ? "" : "bg-bad/5"}>
                        <td className="td mono">{r.scenario_id}</td>
                        <td className="td">{r.name}{r.error && <div className="text-[11px] text-bad">{r.error.split("\n")[0]}</div>}</td>
                        <td className="td text-muted">{causeLabel(r.expected_root_cause)}</td>
                        <td className={`td ${r.root_cause_correct ? "" : "text-bad"}`}>{causeLabel(r.predicted_root_cause)}{!r.first_diagnosis_correct && r.root_cause_correct && <div className="text-[11px] text-warn">wrong at first, corrected</div>}</td>
                        <td className="td">{r.outcome} <span className="text-dim">/ {r.expected_outcome}</span></td>
                        <td className="td mono">{r.tool_calls}</td>
                        <td className="td mono">{r.retries}</td>
                        <td className="td mono">{r.prompt_tokens + r.completion_tokens}</td>
                        <td className="td">{r.investigation_success ? <Chip tone="green">pass</Chip> : <Chip tone="red">fail</Chip>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
