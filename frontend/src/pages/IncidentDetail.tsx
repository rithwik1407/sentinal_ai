import { Download, Play, Radio } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApprovalCard, Hypotheses, ToolCallRow, VerificationPanel } from "../components/incident";
import { Empty, ErrorBanner, PageHeader, SeverityChip, Spinner, StatusChip, causeLabel, timeAgo } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

const DOT: Record<string, string> = {
  tool_completed: "bg-ok", tool_failed: "bg-bad", tool_blocked: "bg-warn", approval_requested: "bg-warn",
  approval_decided: "bg-accent", hypotheses: "bg-accent", verification_result: "bg-info", report_generated: "bg-ok",
  error: "bg-bad", llm_error: "bg-bad", remediation_executed: "bg-info", phase_changed: "bg-accent2",
};

export default function IncidentDetail() {
  const { id = "" } = useParams();
  const { data: inc, error, refresh } = usePoll(() => api.incident(id), 2500, [id]);
  const { data: events } = usePoll(() => api.timeline(id), 2500, [id]);
  const [starting, setStarting] = useState(false);

  if (!inc) return error ? <ErrorBanner error={error} /> : <Spinner />;
  const st = inc.state;
  const pending = inc.approvals.filter((a) => a.status === "pending");
  const decided = inc.approvals.filter((a) => a.status !== "pending");
  const calls = st.tool_history.filter((c) => c.tool !== "generate_incident_report");

  const start = async () => {
    setStarting(true);
    try { await api.investigate(id); await refresh(); } finally { setStarting(false); }
  };
  const download = () => {
    if (!inc.report) return;
    const blob = new Blob([inc.report.markdown], { type: "text/markdown" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${inc.id}-report.md`;
    a.click();
  };

  return (
    <div>
      <PageHeader
        title={`${inc.id} · ${inc.title}`}
        sub={`${inc.service} · opened ${timeAgo(inc.created_at)} by ${inc.source}${st.provider ? ` · planner: ${st.provider}` : ""}`}
        actions={<>
          <SeverityChip s={inc.severity} /><StatusChip status={inc.status} />
          {inc.status === "queued" && <button className="btn-primary" disabled={starting} onClick={start}><Play className="h-4 w-4" />Investigate</button>}
          <Link to={`/live/${inc.id}`} className="btn-ghost"><Radio className="h-4 w-4" />Live view</Link>
        </>} />
      <ErrorBanner error={error} />
      {inc.description && <p className="-mt-2 mb-4 text-muted">{inc.description}</p>}

      {pending.map((a) => <div key={a.id} className="mb-4"><ApprovalCard a={a} onDone={refresh} showIncident={false} /></div>)}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-5">
        <div className="space-y-4 xl:col-span-3">
          <div className="panel">
            <div className="panel-h">Root cause analysis {st.root_cause && <span className="font-normal text-muted">{causeLabel(st.root_cause)}{st.initial_root_cause && st.initial_root_cause !== st.root_cause ? ` (first diagnosis: ${causeLabel(st.initial_root_cause)})` : ""}</span>}</div>
            <div className="p-4">
              {st.summary && <p className="mb-3">{st.summary}</p>}
              {st.hypotheses.length ? <Hypotheses items={st.hypotheses} /> : <div className="text-muted">No hypotheses yet. The agent forms them after investigating.</div>}
            </div>
          </div>

          <div className="panel">
            <div className="panel-h">Remediation and verification</div>
            <div className="space-y-3 p-4">
              {st.remediation_plan.length ? st.remediation_plan.map((p, i) => (
                <div key={i} className="flex items-center gap-2"><span className="mono text-dim">{i + 1}</span><span className="mono">{p.tool}({JSON.stringify(p.args)})</span><span className="text-muted">— {p.reason}</span></div>
              )) : <div className="text-muted">No remediation planned{inc.status === "escalated" ? " (escalated to a human)" : ""}.</div>}
              {st.attempted_remediations.map((a, i) => (
                <div key={i} className="rounded-lg border border-line bg-panel2/50 px-3 py-2 text-[12.5px]">
                  Attempt {i + 1}: <span className="mono">{String(a.tool)}</span> · approved by {String(a.approved_by ?? "—")} · <span className={String(a.outcome).startsWith("resolved") ? "text-ok" : "text-warn"}>{String(a.outcome ?? "running")}</span>
                </div>
              ))}
              <VerificationPanel v={st.verification} />
              {decided.map((a) => <div key={a.id} className="text-[12px] text-dim">{a.id}: {a.tool} {a.status} by {a.decided_by}</div>)}
            </div>
          </div>

          <div className="panel">
            <div className="panel-h">Tool execution log <span className="font-normal text-muted">{calls.length} calls · {st.retries} retries · {st.blocked_calls} blocked</span></div>
            {calls.length ? calls.map((c, i) => <ToolCallRow key={i} c={c} index={i} />) : <Empty>No tool calls yet.</Empty>}
          </div>

          {inc.report && (
            <div className="panel">
              <div className="panel-h">Incident report <button className="btn-ghost" onClick={download}><Download className="h-3.5 w-3.5" />Markdown</button></div>
              <div className="grid grid-cols-2 gap-3 p-4 md:grid-cols-4">
                {Object.entries(inc.report.metrics).filter(([, v]) => v !== null).slice(0, 8).map(([k, v]) => (
                  <div key={k}><div className="label">{k.replace(/_/g, " ")}</div><div className="mono mt-0.5">{String(v)}</div></div>
                ))}
              </div>
              <pre className="mono max-h-[360px] overflow-auto border-t border-line p-4 text-[12px] whitespace-pre-wrap text-[#c3c8d2]">{inc.report.markdown}</pre>
            </div>
          )}
        </div>

        <div className="space-y-4 xl:col-span-2">
          <div className="panel">
            <div className="panel-h">Plan</div>
            <ol className="space-y-1.5 p-4">
              {st.plan.length ? st.plan.map((p, i) => <li key={i} className="flex gap-2"><span className="mono text-dim">{i + 1}.</span>{p}</li>) : <li className="text-muted">Not planned yet.</li>}
            </ol>
          </div>
          <div className="panel">
            <div className="panel-h">Agent reasoning</div>
            <div className="max-h-[260px] space-y-2 overflow-auto p-4 text-[12.5px]">
              {calls.filter((c) => c.reasoning).length ? calls.filter((c) => c.reasoning).map((c, i) => (
                <div key={i}><span className="mono text-accent2">{c.tool}</span> <span className="text-muted">— {c.reasoning}</span></div>
              )) : <div className="text-muted">No reasoning recorded yet.</div>}
              {st.notes.map((n, i) => <div key={`n${i}`} className="text-warn">Note: {n}</div>)}
            </div>
          </div>
          <div className="panel">
            <div className="panel-h">Timeline <span className="font-normal text-muted">{events?.length ?? 0} events</span></div>
            <div className="max-h-[640px] overflow-auto px-4 py-3">
              {(events ?? []).filter((e) => e.type !== "tool_started").map((e) => (
                <div key={e.id} className="relative flex gap-3 pb-3">
                  <div className="flex flex-col items-center"><span className={`mt-1.5 h-2 w-2 rounded-full ${DOT[e.type] ?? "bg-dim"}`} /><span className="mt-1 w-px flex-1 bg-line" /></div>
                  <div className="min-w-0">
                    <div className="text-[11px] text-dim">{new Date(e.created_at).toLocaleTimeString()} · {e.type.replace(/_/g, " ")}</div>
                    <div className="break-words text-[12.5px]">{e.message}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
