import { FlaskConical } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { useFeedback } from "../components/feedback";
import { Chip, Empty, ErrorBanner, PageHeader, PageSkeleton, ProgressBar, Stat, causeLabel, fmtDuration, pct } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api, type EvalRun } from "../services/api";

export default function Evaluation() {
  const { toast, announce } = useFeedback();
  const providerId = useId();
  const { data: runs, error, refresh } = usePoll(api.evalRuns, 2500);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<EvalRun | null>(null);
  const [provider, setProvider] = useState("auto");

  const current = selected ?? runs?.[0]?.id ?? null;
  useEffect(() => {
    if (!current) return;
    let alive = true;
    let prev = "";
    const load = () => api.evalRun(current).then((d) => {
      if (!alive) return;
      if (prev === "running" && d.status === "done") announce(`Benchmark ${d.id} finished: root cause accuracy ${pct(d.summary.root_cause_accuracy)}.`);
      prev = d.status;
      setDetail(d);
    }).catch(() => undefined);
    load();
    const t = window.setInterval(load, 2500);
    return () => { alive = false; window.clearInterval(t); };
  }, [current, announce]);

  const start = async () => {
    try { const r = await api.startEval(provider); setSelected(r.id); toast(`Benchmark ${r.id} started.`); refresh(); }
    catch (e) { toast(e instanceof Error ? e.message : String(e), "error"); }
  };

  const s = detail?.summary ?? {};
  const running = detail?.status === "running";
  const done = detail?.results?.length ?? 0;
  const total = s.total ?? 20;

  return (
    <div>
      <PageHeader title="Evaluation" sub="20 benchmark incidents with known root causes, each in an isolated sandbox. Every run is reported, including failures."
        actions={<>
          <label htmlFor={providerId} className="sr-only">Planner to evaluate</label>
          <select id={providerId} className="input w-[170px]" value={provider} onChange={(e) => setProvider(e.target.value)}>
            <option value="auto">Auto provider</option><option value="gemini">Gemini</option><option value="rule_based">Rule-based playbook</option>
          </select>
          <button type="button" className="btn-primary" onClick={start} disabled={runs?.some((r) => r.status === "running")}><FlaskConical aria-hidden className="h-4 w-4" />Run benchmark</button>
        </>} />
      <ErrorBanner error={error} />
      {!runs ? <PageSkeleton /> : !runs.length ? <div className="panel"><Empty>No benchmark runs yet. Start one to measure the agent.</Empty></div> : (
        <>
          <div role="group" aria-label="Benchmark runs" className="mb-4 flex flex-wrap gap-2">
            {runs.map((r) => (
              <button type="button" key={r.id} aria-pressed={current === r.id} onClick={() => setSelected(r.id)}
                className={`rounded-lg border px-3 py-1.5 text-[12px] transition-colors ${current === r.id ? "border-accent bg-panel2" : "border-line bg-panel hover:bg-panel2"}`}>
                <span className="mono">{r.id}</span> · {r.provider} · <span className={r.status === "done" ? "text-ok" : r.status === "error" ? "text-bad" : "text-warn"}>{r.status}</span>
              </button>
            ))}
          </div>
          {detail && (
            <>
              {running && (
                <div className="panel mb-4 p-4 animate-fade-in">
                  <div className="mb-2 flex justify-between text-accent2"><span>Running scenarios…</span><span className="mono">{done}/{total}</span></div>
                  <ProgressBar value={done / total} label="Benchmark progress" />
                </div>
              )}
              {detail.status === "error" && <ErrorBanner error={String(s.error)} />}
              {detail.status === "done" && (
                <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
                  <Stat label="Investigation success" numeric={s.investigation_success_rate * 100} format={(n) => `${Math.round(n)}%`} tone={s.investigation_success_rate >= 0.8 ? "ok" : "warn"} />
                  <Stat label="Root cause accuracy" numeric={s.root_cause_accuracy * 100} format={(n) => `${Math.round(n)}%`} />
                  <Stat label="Right first time" numeric={(s.first_diagnosis_accuracy ?? 0) * 100} format={(n) => `${Math.round(n)}%`} />
                  <Stat label="Tool selection" numeric={s.tool_selection_accuracy * 100} format={(n) => `${Math.round(n)}%`} />
                  <Stat label="Remediation success" value={pct(s.remediation_success_rate)} />
                  <Stat label="Avg resolution" value={fmtDuration(s.avg_resolution_seconds)} hint="simulated time" />
                  <Stat label="Avg tool calls" value={s.avg_tool_calls ?? "—"} hint={`${s.total_retries} retries total`} />
                  <Stat label="Tokens" numeric={(s.total_prompt_tokens ?? 0) + (s.total_completion_tokens ?? 0)} format={(n) => Math.round(n).toLocaleString()}
                    hint={s.estimated_cost_usd !== null && s.estimated_cost_usd !== undefined ? `$${s.estimated_cost_usd}` : s.avg_llm_latency_ms ? `${s.avg_llm_latency_ms} ms avg latency` : "no model calls"} />
                </div>
              )}
              <div className="panel overflow-x-auto">
                <table className="w-full">
                  <caption className="sr-only">Results per scenario for {detail.id}</caption>
                  <thead><tr>{["#", "Scenario", "Expected", "Predicted", "Outcome", "Calls", "Retries", "Tokens", "Result"].map((h) => <th key={h} scope="col" className="th">{h}</th>)}</tr></thead>
                  <tbody>
                    {(detail.results ?? []).map((r) => (
                      <tr key={r.scenario_id} className={`row-hover animate-fade-in ${r.investigation_success ? "" : "bg-bad/5"}`}>
                        <td className="td mono">{r.scenario_id}</td>
                        <th scope="row" className="td text-left font-normal">{r.name}{r.error && <div className="text-[11px] text-bad">{r.error.split("\n")[0]}</div>}</th>
                        <td className="td text-muted">{causeLabel(r.expected_root_cause)}</td>
                        <td className={`td ${r.root_cause_correct ? "" : "text-bad"}`}>{causeLabel(r.predicted_root_cause)}{!r.first_diagnosis_correct && r.root_cause_correct && <div className="text-[11px] text-warn">wrong at first, then corrected</div>}</td>
                        <td className="td whitespace-nowrap">{r.outcome} <span className="text-dim">/ {r.expected_outcome}</span></td>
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
