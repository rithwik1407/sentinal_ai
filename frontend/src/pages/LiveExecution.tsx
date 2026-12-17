import { ArrowDown, Loader2, Play, Wifi, WifiOff } from "lucide-react";
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useFeedback } from "../components/feedback";
import { ApprovalCard, OutcomeBanner, ToolCard, VerificationChecklist, type ToolCardData } from "../components/incident";
import { Empty, PageSkeleton, StatusChip, causeLabel, fmtDuration, isTerminal } from "../components/ui";
import { useIncidentStream } from "../hooks/useIncidentStream";
import { usePoll } from "../hooks/usePoll";
import { api, type TimelineEvent, type VerificationCheck } from "../services/api";

export default function LiveExecution() {
  const { id } = useParams();
  const nav = useNavigate();
  const { data: incidents } = usePoll(() => api.incidents(), 5000);

  useEffect(() => {
    if (!id && incidents?.length) {
      const active = incidents.find((i) => !isTerminal(i.status));
      nav(`/live/${(active ?? incidents[0]).id}`, { replace: true });
    }
  }, [id, incidents, nav]);

  if (!id) return incidents && !incidents.length
    ? <div><h1 className="mb-4 text-xl font-semibold">Live execution</h1><div className="panel"><Empty>No incidents yet. When a check finds a problem, or you trigger a failure on the <Link className="text-accent2 underline-offset-2 hover:underline" to="/simulator">Simulator</Link>, it shows up here.</Empty></div></div>
    : <PageSkeleton />;
  return <LiveView key={id} id={id} options={incidents ?? []} />;
}

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!active) return;
    const t = window.setInterval(() => setNow(Date.now() / 1000), 500);
    return () => window.clearInterval(t);
  }, [active]);
  return now;
}

function LiveView({ id, options }: { id: string; options: { id: string; title: string; status: string }[] }) {
  const nav = useNavigate();
  const selectId = useId();
  const { announce, toast } = useFeedback();
  const { events, status } = useIncidentStream(id);
  const { data: inc, refresh } = usePoll(() => api.incident(id), 2000, [id]);
  const { data: settings } = usePoll(api.settings, 0);
  const maxIter = settings?.config.max_iterations ?? 12;
  const required = settings?.config.verification_checks ?? 3;

  const view = useMemo(() => {
    const cards: ToolCardData[] = [];
    let phase = "", lastLatency = 0;
    let thinking: { since: number; what: string; model: string } | null = null;
    let modelOff: string | null = null;
    const reasoning: TimelineEvent[] = [], checks: VerificationCheck[] = [], errors: TimelineEvent[] = [];
    for (const e of events) {
      const d = e.data;
      if (e.type === "phase_changed") phase = d.phase;
      if (e.type === "llm_request") thinking = { since: new Date(e.created_at).getTime(), what: d.what, model: d.model };
      if (["llm_decision", "llm_error", "tool_started", "tool_blocked", "invalid_decision", "plan_created", "hypotheses"].includes(e.type)) thinking = null;
      if (e.type === "llm_error" && d.model_disabled) modelOff = d.error;
      if (e.type === "tool_started" && d.tool !== "generate_incident_report")
        cards.push({ key: e.id, index: cards.length + 1, tool: d.tool, args: d.args, reasoning: d.reasoning, state: "running", elapsed: 0, risk: d.tool?.startsWith("get_") || d.tool?.startsWith("inspect") ? "low" : "high", startedAt: new Date(e.created_at).getTime() } as ToolCardData & { startedAt: number });
      if ((e.type === "tool_completed" || e.type === "tool_failed") && d.tool !== "generate_incident_report") {
        const open = [...cards].reverse().find((c) => c.state === "running" && c.tool === d.tool);
        const patch: Partial<ToolCardData> = { state: e.type === "tool_completed" ? "success" : "failed", durationMs: d.duration_ms, retries: d.retries, summary: d.summary, error: d.error, result: d.result, retryErrors: d.retry_errors };
        if (open) Object.assign(open, patch);
        if (e.type === "tool_failed") errors.push(e);
      }
      if (e.type === "tool_blocked")
        cards.push({ key: e.id, index: cards.length + 1, tool: d.tool, args: d.args, state: "blocked", error: d.reason, risk: "low" });
      if (e.type === "llm_decision") { reasoning.push(e); lastLatency = d.latency_ms ?? lastLatency; }
      if (["error", "invalid_decision", "remediation_failed"].includes(e.type) || (e.type === "llm_error" && !d.model_disabled)) errors.push(e);
      if (e.type === "verification_check") checks.push(d as VerificationCheck);
    }
    return { cards, phase, reasoning, checks, errors, lastLatency, thinking, modelOff };
  }, [events]);

  // Screen-reader announcements for the moments that matter (not every tool call).
  const announced = useRef(0);
  useEffect(() => {
    for (const e of events) {
      if (e.id <= announced.current) continue;
      announced.current = e.id;
      if (status !== "live" || Date.now() - new Date(e.created_at).getTime() > 15000) continue;
      if (e.type === "phase_changed") announce(`Agent ${String(e.data.phase).replace(/_/g, " ")}: ${e.data.step}`);
      if (e.type === "approval_requested") { announce(e.message); toast("Approval needed: " + e.message.replace("Approval required: ", ""), "info"); }
      if (e.type === "verification_result") announce(e.message);
    }
  }, [events, status, announce, toast]);

  const st = inc?.state;
  const phase = view.phase || inc?.status || "queued";
  const running = !isTerminal(phase) && phase !== "queued" && phase !== "awaiting_approval";
  const now = useNow(!isTerminal(phase));
  const elapsed = st?.started_at ? (st.finished_at ?? now) - st.started_at : null;
  const pending = inc?.approvals.filter((a) => a.status === "pending") ?? [];
  const current = [...view.cards].reverse().find((c) => c.state === "running");
  const completed = view.cards.filter((c) => c.state === "success").length;
  const investigationDone = view.cards.filter((c) => c.state === "success" && !["restart_service", "rollback_deployment", "clear_application_cache"].includes(c.tool)).length;
  const verifying = phase === "verifying";

  // Smooth auto-scroll of the tool stream, unless the user has scrolled up to read.
  const streamRef = useRef<HTMLDivElement>(null);
  const [stuck, setStuck] = useState(true);
  const [unseen, setUnseen] = useState(false);
  useLayoutEffect(() => {
    const el = streamRef.current;
    if (!el) return;
    if (stuck) el.scrollTo({ top: el.scrollHeight, behavior: view.cards.length > 1 ? "smooth" : "auto" });
    else setUnseen(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view.cards.length]);
  const onScroll = () => {
    const el = streamRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    setStuck(atBottom);
    if (atBottom) setUnseen(false);
  };

  const start = async () => {
    try { await api.investigate(id); toast("Agent started."); refresh(); } catch (e) { toast(e instanceof Error ? e.message : String(e), "error"); }
  };

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-3 animate-fade-in">
        <h1 className="text-xl font-semibold tracking-tight">{inc ? `${inc.id} · ${inc.title}` : id}</h1>
        <StatusChip status={phase} />
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <label htmlFor={selectId} className="sr-only">Incident to watch</label>
          <select id={selectId} className="input w-[300px] max-w-full" value={id} onChange={(e) => nav(`/live/${e.target.value}`)}>
            {options.map((o) => <option key={o.id} value={o.id}>{o.id} · {o.status.replace(/_/g, " ")} · {o.title.slice(0, 36)}</option>)}
          </select>
          <span role="status" className={`flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11.5px] ${status === "error" ? "border-bad/40 text-bad" : "border-line2 text-muted"}`}>
            {status === "error" ? <WifiOff aria-hidden className="h-3.5 w-3.5" /> : <Wifi aria-hidden className="h-3.5 w-3.5" />}
            {status === "live" ? "SSE connected" : status === "ended" ? "Run finished" : status === "error" ? "Reconnecting…" : "Connecting…"}
          </span>
        </div>
      </div>

      {view.modelOff && (
        <div role="status" className="mb-4 rounded-xl border border-[#4a3a12] bg-warn/5 px-4 py-3 animate-fade-in">
          <div className="font-semibold text-warn">The model was unavailable, so the rule-based playbook took over this incident</div>
          <div className="mt-0.5 text-muted">{view.modelOff.replace(/\.$/, "")}. Use <Link className="text-accent2 underline underline-offset-2" to="/settings">Settings → Test connection</Link> to check the key and model.</div>
        </div>
      )}
      {inc?.status === "queued" && <div className="mb-4"><button type="button" className="btn-primary" onClick={start}><Play aria-hidden className="h-4 w-4" />Start agent</button></div>}
      {pending.map((a) => <div key={a.id} className="mb-4"><ApprovalCard a={a} onDone={refresh} showIncident={false} /></div>)}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[228px_minmax(0,1fr)] xl:grid-cols-[228px_minmax(0,1fr)_280px]">
        {/* Left: plan and guardrails */}
        <div className="order-2 space-y-3 lg:order-none">
          <section aria-labelledby="plan-h" className="panel">
            <h2 id="plan-h" className="panel-h">Plan</h2>
            <ol className="px-[14px] py-1.5">
              {(st?.plan ?? []).map((p, i) => {
                const s = isTerminal(phase) || i < investigationDone ? "done" : i === investigationDone && running ? "run" : "todo";
                return (
                  <li key={i} className={`flex items-center gap-2.5 py-2 transition-colors duration-300 ${s === "done" ? "text-fg" : s === "run" ? "text-soft" : "text-dim"}`}>
                    <span aria-hidden className={`inline-flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full border-[1.5px] text-[11px] font-bold transition-all duration-300 ${s === "done" ? "border-ok bg-ok text-[#06140e]" : s === "run" ? "animate-spin border-accent border-t-transparent" : "border-[#3a404c]"}`}>{s === "done" ? "✓" : ""}</span>
                    {p}<span className="sr-only">{s === "done" ? " (done)" : s === "run" ? " (in progress)" : ""}</span>
                  </li>
                );
              })}
              {!st?.plan.length && <li className="py-2 text-muted">Waiting for plan…</li>}
            </ol>
          </section>
          <section aria-labelledby="guard-h" className="panel px-[14px] py-3">
            <h2 id="guard-h" className="label">Guardrails</h2>
            <ul className="mt-2 text-[12px] leading-[1.9]">
              {["Registered tools only", "Schema-checked args", `Max ${maxIter} iterations`, "Repeat calls blocked", "Approval for risky actions", "No shell access"].map((g) => <li key={g}><span aria-hidden className="text-ok">✓ </span>{g}</li>)}
            </ul>
          </section>
        </div>

        {/* Middle: live tool stream */}
        <section aria-labelledby="stream-h" className="relative order-1 min-w-0 lg:order-none">
          {isTerminal(phase) && <div className="mb-3"><OutcomeBanner status={phase} detail={elapsed ? `${fmtDuration(elapsed)} total` : undefined} /></div>}
          <h2 id="stream-h" className="sr-only">Tool calls</h2>
          <div ref={streamRef} onScroll={onScroll} role="log" aria-label="Tool calls, oldest first" tabIndex={0}
            className="max-h-[640px] space-y-[9px] overflow-auto scroll-smooth pr-1">
            {view.cards.length === 0 && <div className="panel"><Empty>{status === "connecting" ? "Connecting…" : "No tool calls yet."}</Empty></div>}
            {view.cards.map((c) => {
              const started = (c as ToolCardData & { startedAt?: number }).startedAt;
              return <ToolCard key={c.key} c={{ ...c, elapsed: c.state === "running" && started ? Math.max(0, now - started / 1000) : undefined }} expandable />;
            })}
          </div>
          {unseen && !stuck && (
            <button type="button" onClick={() => { streamRef.current?.scrollTo({ top: streamRef.current.scrollHeight, behavior: "smooth" }); setUnseen(false); }}
              className="btn-primary absolute bottom-3 left-1/2 -translate-x-1/2 shadow-lg shadow-black/40 animate-fade-up"><ArrowDown aria-hidden className="h-4 w-4" />New activity</button>
          )}
        </section>

        {/* Right: state, reasoning, verification */}
        <div className="order-3 space-y-3 lg:order-none lg:col-span-2 xl:col-span-1">
          <section aria-labelledby="state-h" className="panel py-1">
            <h2 id="state-h" className="sr-only">Agent state</h2>
            <dl>
              {([
                ["Step", `${Math.min(st?.iteration ?? 0, maxIter)} / ${maxIter}`],
                ["Tool being called", current?.tool ?? (view.thinking ? "— (model thinking)" : "—")],
                ["Tool calls", `${completed}${(st?.blocked_calls ?? 0) ? ` (+${st?.blocked_calls} blocked)` : ""}`],
                ["Retries", String(st?.retries ?? 0)],
                ["Tokens", ((st?.llm.prompt_tokens ?? 0) + (st?.llm.completion_tokens ?? 0)).toLocaleString()],
                ["Model latency", view.lastLatency || st?.llm.last_latency_ms ? `${Math.round(view.lastLatency || st!.llm.last_latency_ms)} ms` : "—"],
                ["Elapsed", elapsed !== null ? `${elapsed.toFixed(1)} s` : "—"],
                ["Planner", st?.llm_disabled ? "playbook (model unavailable)" : st?.provider ?? "—"],
              ] as const).map(([k, v]) => (
                <div key={k} className="flex items-center justify-between gap-3 border-b border-line/70 px-[14px] py-[9px] last:border-0">
                  <dt className="text-muted">{k}</dt><dd className="mono truncate text-right">{v}</dd>
                </div>
              ))}
            </dl>
          </section>
          <section aria-labelledby="reason-h" className="panel px-[14px] py-[13px]">
            <h2 id="reason-h" className="label">Agent reasoning</h2>
            <div className="mt-2 space-y-2 text-[13px] leading-[1.55]">
              {(view.reasoning.length ? view.reasoning.slice(-3).map((e) => <p key={e.id} className="animate-fade-in">{e.message}</p>)
                : view.cards.filter((c) => c.reasoning && c.reasoning !== "verification").slice(-2).map((c) => <p key={c.key} className="animate-fade-in"><span className="mono text-accent2">{c.tool}</span>: {c.reasoning}</p>))}
              {view.thinking && !isTerminal(phase) && (
                <p role="status" className="flex items-center gap-2 rounded-md bg-accent/10 px-2 py-1.5 text-accent2 animate-fade-in">
                  <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" />
                  {view.thinking.model} is thinking ({view.thinking.what}) · {Math.max(0, now - view.thinking.since / 1000).toFixed(1)}s
                </p>
              )}
              {!view.cards.length && !view.thinking && <p className="text-muted">Waiting for the first step…</p>}
              {st?.hypotheses[0] && <p className="rounded-md bg-bad/10 px-2 py-1.5 text-bad">Top hypothesis: {causeLabel(st.hypotheses[0].cause)} ({Math.round(st.hypotheses[0].confidence * 100)}%)</p>}
            </div>
          </section>
          {(verifying || view.checks.length > 0 || st?.verification) && (
            <section aria-labelledby="verify-h" className="panel animate-fade-up">
              <h2 id="verify-h" className="panel-h">Verification <span className="text-[11px] font-normal text-dim">no "resolved" without proof</span></h2>
              <div className="px-[14px] py-1.5"><VerificationChecklist v={st?.verification ?? null} verifying={verifying} required={required} liveChecks={view.checks} /></div>
            </section>
          )}
          {view.errors.length > 0 && (
            <section aria-labelledby="err-h" className="panel">
              <h2 id="err-h" className="panel-h">Errors <span className="font-normal text-muted">{view.errors.length}</span></h2>
              <ul className="max-h-[180px] space-y-1.5 overflow-auto p-3 text-[12px]">{view.errors.map((e) => <li key={e.id} className="text-bad">{e.message}</li>)}</ul>
            </section>
          )}
          {running && <p className="flex items-center gap-2 text-[12px] text-dim"><Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" />Updating live</p>}
        </div>
      </div>
    </div>
  );
}
