import { Download, Play, Radio } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useFeedback } from "../components/feedback";
import { ApprovalCard, Hypotheses, OutcomeBanner, ToolCard, VerificationChecklist } from "../components/incident";
import { Chip, Empty, ErrorBanner, PageHeader, PageSkeleton, RiskChip, ScrollRegion, SeverityChip, StatusChip, causeLabel, fmtDuration, timeAgo } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

const DOT: Record<string, string> = {
  tool_completed: "bg-ok", tool_failed: "bg-bad", tool_blocked: "bg-warn", approval_requested: "bg-warn",
  approval_decided: "bg-accent", hypotheses: "bg-accent", verification_result: "bg-info", report_generated: "bg-ok",
  error: "bg-bad", llm_error: "bg-bad", remediation_executed: "bg-info", phase_changed: "bg-accent2",
};
const RISK: Record<string, string> = { restart_service: "high", rollback_deployment: "high", clear_application_cache: "medium" };

export default function IncidentDetail() {
  const { id = "" } = useParams();
  const { toast } = useFeedback();
  const { data: inc, error, refresh } = usePoll(() => api.incident(id), 2500, [id]);
  const { data: events } = usePoll(() => api.timeline(id), 2500, [id]);
  const { data: settings } = usePoll(api.settings, 0);
  const [starting, setStarting] = useState(false);

  if (!inc) return error ? <ErrorBanner error={error} /> : <PageSkeleton />;
  const st = inc.state;
  const pending = inc.approvals.filter((a) => a.status === "pending");
  const calls = st.tool_history.filter((c) => c.tool !== "generate_incident_report");
  const duration = st.started_at && st.finished_at ? st.finished_at - st.started_at : null;

  const start = async () => {
    setStarting(true);
    try { await api.investigate(id); toast("Agent started. Follow it in Live execution."); await refresh(); }
    catch (e) { toast(e instanceof Error ? e.message : String(e), "error"); }
    finally { setStarting(false); }
  };
  const download = () => {
    if (!inc.report) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([inc.report.markdown], { type: "text/markdown" }));
    a.download = `${inc.id}-report.md`;
    a.click();
    toast("Report downloaded.");
  };

  return (
    <div>
      <PageHeader
        title={`${inc.id} · ${inc.title}`}
        badge={<><SeverityChip s={inc.severity} /><StatusChip status={inc.status} /></>}
        sub={`${inc.service} · opened ${timeAgo(inc.created_at)} by ${inc.source}${st.provider ? ` · planner: ${st.provider}` : ""}${inc.description ? ` · ${inc.description}` : ""}`}
        actions={<>
          {inc.status === "queued" && <button type="button" className="btn-primary" disabled={starting} onClick={start}><Play aria-hidden className="h-4 w-4" />Investigate</button>}
          <Link to={`/live/${inc.id}`} className="btn-ghost"><Radio aria-hidden className="h-4 w-4" />Live view</Link>
        </>} />
      <ErrorBanner error={error} />

      {pending.map((a) => <div key={a.id} className="mb-4"><ApprovalCard a={a} onDone={refresh} showIncident={false} /></div>)}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <section aria-labelledby="rca-h" className="panel">
            <div className="panel-h">
              <h2 id="rca-h">Root cause analysis</h2>
              {st.initial_root_cause && st.root_cause && st.initial_root_cause !== st.root_cause &&
                <Chip tone="amber">first diagnosis: {causeLabel(st.initial_root_cause)}</Chip>}
            </div>
            <div className="p-4">
              {st.summary && <p className="mb-3 text-soft">{st.summary}</p>}
              {st.hypotheses.length ? <Hypotheses items={st.hypotheses} /> : <p className="text-muted">No hypotheses yet. Each one must cite evidence the tools collected.</p>}
            </div>
          </section>

          <section aria-labelledby="tools-h" className="panel">
            <h2 id="tools-h" className="panel-h">Tool execution log <span className="font-normal text-muted">{calls.length} calls · {st.retries} retries · {st.blocked_calls} blocked</span></h2>
            <ScrollRegion label="Tool execution log" className="max-h-[560px] space-y-[9px] p-3">
              {calls.length ? calls.map((c, i) => (
                <ToolCard key={i} animate={false} expandable c={{
                  key: i, index: i + 1, tool: c.tool, args: c.args, risk: RISK[c.tool] ?? "low",
                  state: c.status === "success" ? "success" : c.status === "blocked" ? "blocked" : "failed",
                  durationMs: c.duration_ms, retries: Math.max(0, c.attempts - 1), error: c.error, reasoning: c.reasoning,
                  result: c.result, summary: c.result ? summarizeResult(c.result) : null,
                }} />
              )) : <Empty>No tool calls yet.</Empty>}
            </ScrollRegion>
          </section>

          {inc.report && (
            <section aria-labelledby="report-h" className="panel animate-fade-up">
              <div className="panel-h"><h2 id="report-h">Incident report</h2><button type="button" className="btn-ghost" onClick={download}><Download aria-hidden className="h-3.5 w-3.5" />Download Markdown</button></div>
              <dl className="grid grid-cols-2 gap-3 p-4 md:grid-cols-4">
                {Object.entries(inc.report.metrics).filter(([, v]) => v !== null).slice(0, 8).map(([k, v]) => (
                  <div key={k}><dt className="label">{k.replace(/_/g, " ")}</dt><dd className="mono mt-0.5">{String(v)}</dd></div>
                ))}
              </dl>
              <ScrollRegion label="Report in Markdown" className="max-h-[360px] border-t border-line p-4">
                <pre className="mono whitespace-pre-wrap text-[12px] text-soft">{inc.report.markdown}</pre>
              </ScrollRegion>
            </section>
          )}
        </div>

        <div className="space-y-4 xl:col-span-2">
          <section aria-labelledby="plan-h" className="panel">
            <h2 id="plan-h" className="panel-h">Remediation plan</h2>
            <ol className="px-[14px] py-1.5">
              {st.remediation_plan.length ? st.remediation_plan.map((p, i) => (
                <li key={i} className="flex flex-wrap items-center gap-2.5 border-b border-line/70 py-[11px] last:border-0">
                  <span className="mono text-dim">{i + 1}</span>
                  <span className="mono flex-1">{p.tool}({String(p.args.service ?? "")})</span>
                  <RiskChip r={RISK[p.tool] ?? "low"} />
                </li>
              )) : <li className="py-3 text-muted">{inc.status === "escalated" ? "No safe automatic fix, so it was escalated to a human." : "Not proposed yet."}</li>}
            </ol>
            {pending.length > 0 && <div className="mx-[14px] mb-3 rounded-[9px] border border-[#4a3a12] p-3"><span className="font-semibold text-warn">Step 1 needs human approval</span><div className="text-muted">Runtime paused · state saved</div></div>}
          </section>

          {st.attempted_remediations.length > 0 && (
            <section aria-labelledby="att-h" className="panel">
              <h2 id="att-h" className="panel-h">Actions taken</h2>
              <ul className="space-y-2 p-3">
                {st.attempted_remediations.map((a, i) => (
                  <li key={i} className="rounded-lg border border-line bg-panel2/50 px-3 py-2 text-[12.5px]">
                    <span className="mono">{String(a.tool)}</span> · approved by {String(a.approved_by ?? "—")}
                    <div className={String(a.outcome).startsWith("resolved") ? "text-ok" : "text-warn"}>{String(a.outcome ?? "running")}</div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section aria-labelledby="ver-h" className="panel">
            <h2 id="ver-h" className="panel-h">Verification <span className="text-[11px] font-normal text-dim">no "resolved" without proof</span></h2>
            <div className="space-y-3 px-[14px] py-2">
              <VerificationChecklist v={st.verification} verifying={inc.status === "verifying"} required={settings?.config.verification_checks ?? 3} />
              <OutcomeBanner status={inc.status} detail={inc.status === "resolved" ? `${fmtDuration(duration)} total` : st.notes[st.notes.length - 1]} />
            </div>
          </section>

          <section aria-labelledby="tl-h" className="panel">
            <h2 id="tl-h" className="panel-h">Timeline <span className="font-normal text-muted">{events?.length ?? 0} events</span></h2>
            <ScrollRegion label="Incident timeline" className="max-h-[560px] px-4 py-3">
              <ol>
                {(events ?? []).filter((e) => e.type !== "tool_started").map((e) => (
                  <li key={e.id} className="flex gap-3 pb-3">
                    <div aria-hidden className="flex flex-col items-center"><span className={`mt-1.5 h-2 w-2 rounded-full ${DOT[e.type] ?? "bg-dim"}`} /><span className="mt-1 w-px flex-1 bg-line" /></div>
                    <div className="min-w-0">
                      <div className="text-[11px] text-dim"><time dateTime={e.created_at}>{new Date(e.created_at).toLocaleTimeString()}</time> · {e.type.replace(/_/g, " ")}</div>
                      <div className="break-words text-[12.5px]">{e.message}</div>
                    </div>
                  </li>
                ))}
              </ol>
            </ScrollRegion>
          </section>
        </div>
      </div>
    </div>
  );
}

function summarizeResult(r: Record<string, unknown>): string {
  const keys = Object.keys(r).filter((k) => typeof r[k] !== "object").slice(0, 4);
  return keys.map((k) => `${k.replace(/_/g, " ")} ${r[k]}`).join(" · ");
}
