import { Loader2, Wifi, WifiOff } from "lucide-react";
import { useEffect, useMemo } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ApprovalCard } from "../components/incident";
import { Chip, Empty, Json, PageHeader, Spinner, StatusChip, causeLabel, fmtMs } from "../components/ui";
import { useIncidentStream } from "../hooks/useIncidentStream";
import { usePoll } from "../hooks/usePoll";
import { api, type TimelineEvent } from "../services/api";

interface Card { id: number; tool: string; args: unknown; reasoning?: string; done?: TimelineEvent; started: TimelineEvent | null }

export default function LiveExecution() {
  const { id } = useParams();
  const nav = useNavigate();
  const { data: incidents } = usePoll(() => api.incidents(), 5000);

  useEffect(() => {
    if (!id && incidents?.length) {
      const active = incidents.find((i) => !["resolved", "escalated", "failed"].includes(i.status));
      nav(`/live/${(active ?? incidents[0]).id}`, { replace: true });
    }
  }, [id, incidents, nav]);

  if (!id) return incidents && !incidents.length
    ? <div><PageHeader title="Live execution" /><div className="panel"><Empty>No incidents yet. Trigger a failure on the <Link className="text-accent2" to="/simulator">Simulator</Link>.</Empty></div></div>
    : <Spinner />;
  return <LiveView id={id} options={incidents ?? []} />;
}

function LiveView({ id, options }: { id: string; options: { id: string; title: string; status: string }[] }) {
  const nav = useNavigate();
  const { events, status } = useIncidentStream(id);
  const { data: inc, refresh } = usePoll(() => api.incident(id), 2000, [id]);

  const view = useMemo(() => {
    const cards: Card[] = [];
    let phase = "queued", step = "", tokens = 0, prompt = 0, completion = 0, lastLatency = 0, llmCalls = 0, retries = 0;
    const errors: TimelineEvent[] = [], reasoning: TimelineEvent[] = [], checks: TimelineEvent[] = [];
    for (const e of events) {
      const d = e.data;
      if (e.type === "phase_changed") { phase = d.phase; step = d.step; }
      if (e.type === "tool_started") cards.push({ id: e.id, tool: d.tool, args: d.args, reasoning: d.reasoning, started: e });
      if (e.type === "tool_completed" || e.type === "tool_failed") {
        const open = [...cards].reverse().find((c) => !c.done && c.tool === d.tool);
        if (open) open.done = e; else cards.push({ id: e.id, tool: d.tool, args: d.args, done: e, started: null });
        retries += d.retries ?? 0;
        if (e.type === "tool_failed") errors.push(e);
      }
      if (e.type === "tool_blocked") cards.push({ id: e.id, tool: d.tool, args: d.args, done: e, started: null });
      if (e.type === "llm_decision") {
        llmCalls += 1; prompt += d.prompt_tokens ?? 0; completion += d.completion_tokens ?? 0; lastLatency = d.latency_ms ?? 0;
        reasoning.push(e);
      }
      if (e.type === "llm_error" || e.type === "error" || e.type === "invalid_decision") errors.push(e);
      if (e.type === "verification_check") checks.push(e);
    }
    tokens = prompt + completion;
    const current = [...cards].reverse().find((c) => !c.done);
    return { cards, phase, step, tokens, prompt, completion, lastLatency, llmCalls, retries, errors, reasoning, checks, current };
  }, [events]);

  const st = inc?.state;
  const pending = inc?.approvals.filter((a) => a.status === "pending") ?? [];
  const phase = view.phase !== "queued" ? view.phase : inc?.status ?? "queued";

  return (
    <div>
      <PageHeader title="Live execution" sub="Every step of the agent, streamed over Server-Sent Events as it happens."
        actions={<>
          <select className="input w-[340px]" value={id} onChange={(e) => nav(`/live/${e.target.value}`)}>
            {options.map((o) => <option key={o.id} value={o.id}>{o.id} · {o.status} · {o.title.slice(0, 40)}</option>)}
          </select>
          <span className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11.5px] ${status === "error" ? "border-bad/40 text-bad" : "border-line2 text-muted"}`}>
            {status === "error" ? <WifiOff className="h-3.5 w-3.5" /> : <Wifi className="h-3.5 w-3.5" />}SSE {status}
          </span>
        </>} />

      <div className="mb-4 flex items-center gap-3">
        <h2 className="text-[16px] font-semibold">{inc ? `${inc.id} · ${inc.title}` : id}</h2>
        <StatusChip status={phase} />
        {inc?.status === "queued" && <button className="btn-primary" onClick={async () => { await api.investigate(id); refresh(); }}>Start agent</button>}
        <Link to={`/incidents/${id}`} className="ml-auto text-muted hover:text-fg">Incident details →</Link>
      </div>

      {pending.map((a) => <div key={a.id} className="mb-4"><ApprovalCard a={a} onDone={refresh} showIncident={false} /></div>)}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[240px_1fr_290px]">
        <div className="space-y-4">
          <div className="panel">
            <div className="panel-h">Plan</div>
            <div className="p-3">
              {(st?.plan ?? []).map((p, i) => {
                const doneCount = view.cards.filter((c) => c.done && c.done.type === "tool_completed").length;
                const state = phase === "resolved" || phase === "escalated" || i < doneCount ? "done" : i === doneCount && view.current ? "run" : "todo";
                return (
                  <div key={i} className={`flex items-center gap-2.5 py-1.5 ${state === "todo" ? "text-dim" : ""}`}>
                    <span className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border text-[10px] ${state === "done" ? "border-ok bg-ok text-bg" : state === "run" ? "border-accent" : "border-line2"}`}>
                      {state === "done" ? "✓" : state === "run" ? <Loader2 className="h-3 w-3 animate-spin text-accent" /> : ""}
                    </span>{p}
                  </div>
                );
              })}
              {!st?.plan.length && <div className="text-muted">Waiting for plan…</div>}
            </div>
          </div>
          <div className="panel p-3 text-[12px] leading-6 text-muted">
            <div className="label mb-1">Guardrails</div>
            ✓ Registered tools only<br />✓ Schema-checked arguments<br />✓ Iteration limit enforced<br />✓ Repeat calls blocked<br />✓ Approval for risky actions<br />✓ No shell access
          </div>
        </div>

        <div className="min-w-0 space-y-2.5">
          {view.cards.length === 0 && <div className="panel"><Empty>{status === "connecting" ? "Connecting…" : "No tool calls yet."}</Empty></div>}
          {[...view.cards].reverse().slice(0, 30).map((c, idx) => {
            const d = c.done?.data;
            const blocked = c.done?.type === "tool_blocked";
            const failed = c.done?.type === "tool_failed";
            return (
              <div key={c.id} className={`panel px-4 py-3 ${blocked ? "border-warn/40" : failed ? "border-bad/40" : !c.done ? "border-accent/50" : ""}`}>
                <div className="flex items-center gap-2">
                  <span className="mono text-[11px] text-dim">#{view.cards.length - idx}</span>
                  <span className={`mono font-semibold ${blocked ? "text-warn" : ""}`}>{c.tool}</span>
                  <span className="flex-1" />
                  {!c.done ? <Chip tone="violet"><Loader2 className="h-3 w-3 animate-spin" />running</Chip>
                    : blocked ? <Chip tone="amber">⛔ blocked</Chip>
                    : failed ? <Chip tone="red">{d?.status}</Chip>
                    : <Chip tone="green">✓ {fmtMs(d?.duration_ms ?? 0)}{d?.retries ? ` · ${d.retries} retr${d.retries > 1 ? "ies" : "y"}` : ""}</Chip>}
                </div>
                <div className="mono mt-1.5 truncate text-[11.5px] text-muted">{JSON.stringify(c.args)}</div>
                {c.reasoning && c.reasoning !== "verification" && <div className="mt-1 text-[12px] text-dim">Why: {c.reasoning}</div>}
                {d && <div className={`mt-1.5 text-[12.5px] ${blocked ? "text-warn" : failed ? "text-bad" : "text-[#c3c8d2]"}`}>→ {blocked ? d.reason : d.summary ?? d.error}</div>}
                {d && d.retry_errors?.length > 0 && <div className="mt-1 text-[11.5px] text-warn">Retried after: {d.retry_errors.join("; ")}</div>}
                {d?.result && idx === 0 && <div className="mt-2"><Json value={d.result} max={200} /></div>}
              </div>
            );
          })}
        </div>

        <div className="space-y-4">
          <div className="panel">
            {[
              ["State", <StatusChip key="s" status={phase} />],
              ["Current step", <span key="c" className="text-right">{view.step || st?.current_step || "—"}</span>],
              ["Tool being called", <span key="t" className="mono">{view.current?.tool ?? "—"}</span>],
              ["Iteration", <span key="i" className="mono">{st?.iteration ?? 0}</span>],
              ["Tool calls", <span key="tc" className="mono">{view.cards.filter((c) => c.done?.type === "tool_completed").length}</span>],
              ["Retries", <span key="r" className="mono">{view.retries}</span>],
              ["Blocked", <span key="b" className="mono">{view.cards.filter((c) => c.done?.type === "tool_blocked").length}</span>],
              ["Tokens", <span key="tk" className="mono">{(st?.llm.prompt_tokens ?? 0) + (st?.llm.completion_tokens ?? 0) || view.tokens}</span>],
              ["Model latency", <span key="l" className="mono">{view.lastLatency ? `${Math.round(view.lastLatency)} ms` : st?.llm.last_latency_ms ? `${Math.round(st.llm.last_latency_ms)} ms` : "—"}</span>],
              ["Planner", <span key="p" className="mono text-[11.5px]">{st?.provider ?? "—"}</span>],
            ].map(([k, v], i) => (
              <div key={i} className="flex items-center justify-between gap-3 border-b border-line/70 px-4 py-2 last:border-0"><span className="text-muted">{k}</span>{v}</div>
            ))}
          </div>
          <div className="panel">
            <div className="panel-h">Reasoning</div>
            <div className="max-h-[220px] space-y-2 overflow-auto p-3 text-[12.5px]">
              {view.reasoning.length ? view.reasoning.slice(-8).map((e) => <div key={e.id} className="text-muted">{e.message}</div>)
                : view.cards.filter((c) => c.reasoning && c.reasoning !== "verification").slice(-6).map((c) => <div key={c.id} className="text-muted"><span className="mono text-accent2">{c.tool}</span> — {c.reasoning}</div>)}
              {st?.hypotheses[0] && <div className="rounded-md bg-bad/10 px-2 py-1.5 text-bad">Top hypothesis: {causeLabel(st.hypotheses[0].cause)} ({Math.round(st.hypotheses[0].confidence * 100)}%)</div>}
            </div>
          </div>
          {view.checks.length > 0 && (
            <div className="panel">
              <div className="panel-h">Verification</div>
              <div className="space-y-1 p-3 text-[12px]">{view.checks.map((e) => <div key={e.id} className={e.data.passed ? "text-ok" : "text-warn"}>{e.message}</div>)}</div>
            </div>
          )}
          <div className="panel">
            <div className="panel-h">Errors <span className="font-normal text-muted">{view.errors.length}</span></div>
            <div className="max-h-[180px] space-y-1.5 overflow-auto p-3 text-[12px]">
              {view.errors.length ? view.errors.map((e) => <div key={e.id} className="text-bad">{e.message}</div>) : <div className="text-muted">None</div>}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
