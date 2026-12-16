import { Check, CircleCheck, CircleX, Loader2, ShieldAlert, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type Approval, type Hypothesis, type Verification, type VerificationCheck } from "../services/api";
import { ConfirmDialog, useFeedback } from "./feedback";
import { Chip, Collapsible, ConfidenceBar, Json, RiskChip, causeLabel, fmtMs, timeAgo } from "./ui";

/* ------------------------------------------------------------- tool cards */
export interface ToolCardData {
  key: string | number; index: number; tool: string; args: unknown; risk?: string;
  state: "running" | "success" | "failed" | "blocked" | "retrying";
  durationMs?: number; retries?: number; summary?: string | null; error?: string | null;
  reasoning?: string | null; result?: unknown; retryErrors?: string[]; elapsed?: number;
}

export function ToolStatusChip({ c }: { c: Pick<ToolCardData, "state" | "durationMs" | "retries" | "elapsed"> }) {
  if (c.state === "running")
    return <Chip tone="violet"><Loader2 aria-hidden className="h-3 w-3 animate-spin" />running{c.elapsed !== undefined ? ` ${c.elapsed.toFixed(1)}s` : ""}</Chip>;
  if (c.state === "retrying") return <Chip tone="amber">timeout · retrying</Chip>;
  if (c.state === "blocked") return <Chip tone="amber"><span aria-hidden>⛔</span> blocked</Chip>;
  if (c.state === "failed") return <Chip tone="red">failed</Chip>;
  return <Chip tone="green"><span aria-hidden>✓</span><span className="sr-only">succeeded in</span> {fmtMs(c.durationMs ?? 0)}{c.retries ? ` · ${c.retries} retr${c.retries > 1 ? "ies" : "y"}` : ""}</Chip>;
}

export function ToolCard({ c, expandable = false, animate = true }: { c: ToolCardData; expandable?: boolean; animate?: boolean }) {
  const border = c.state === "blocked" ? "border-[#4a3a12]" : c.state === "failed" ? "border-bad/40" : c.state === "running" ? "border-accent/50" : "";
  const head = (
    <div className="flex flex-wrap items-center gap-2">
      <span className="mono text-[11px] text-dim">#{c.index}</span>
      <span className={`mono font-semibold ${c.state === "blocked" ? "text-warn" : ""}`}>{c.tool}</span>
      {c.risk && <Chip>{c.risk === "low" ? "read" : c.risk === "high" ? "high-risk" : c.risk}</Chip>}
      <span className="flex-1" />
      <ToolStatusChip c={c} />
    </div>
  );
  return (
    <article aria-label={`Tool call ${c.index}: ${c.tool}, ${c.state}`} className={`panel px-[13px] py-[11px] ${border} ${animate ? "animate-fade-up" : ""}`}>
      {expandable && (c.result || c.error) ? <Collapsible head={head}><Body c={c} /></Collapsible> : head}
      <div className="mono mt-1.5 truncate text-[11.5px] text-dim">{JSON.stringify(c.args)}</div>
      {c.reasoning && c.reasoning !== "verification" && <div className="mt-1 text-[12px] text-dim">Why: {c.reasoning}</div>}
      {(c.summary || c.error) && c.state !== "running" && (
        <div className={`mt-1.5 text-[12.5px] ${c.state === "blocked" ? "text-warn" : c.state === "failed" ? "text-bad" : "text-soft"}`}>→ {c.state === "success" ? c.summary : c.error ?? c.summary}</div>
      )}
      {!!c.retryErrors?.length && <div className="mt-1 text-[11.5px] text-warn">Retried after: {c.retryErrors.join("; ")}</div>}
    </article>
  );
}

function Body({ c }: { c: ToolCardData }) {
  return <>{c.error && <div className="mb-2 text-[12.5px] text-bad">{c.error}</div>}{!!c.result && <Json value={c.result} label={`Result of ${c.tool}`} />}</>;
}

/* ------------------------------------------------------------- hypotheses */
export function Hypotheses({ items }: { items: Hypothesis[] }) {
  return (
    <ol className="space-y-2.5" aria-label="Root cause hypotheses, most likely first">
      {items.map((h, i) => (
        <li key={i} className={`rounded-[9px] border p-[15px] animate-fade-up ${i === 0 ? "border-[#5a2a2e]" : "border-line"}`} style={{ animationDelay: `${i * 80}ms` }}>
          <div className="flex items-center justify-between gap-3">
            <span className="text-[14px] font-semibold">H{i + 1} · {causeLabel(h.cause)}</span>
            <span className={`mono ${i === 0 ? "text-bad" : "text-muted"}`}>{h.confidence.toFixed(2)}</span>
          </div>
          <div className="mt-2.5"><ConfidenceBar value={h.confidence} tone={i === 0 ? "bad" : "dim"} label={`Confidence for ${causeLabel(h.cause)}`} /></div>
          <ul className="mt-1.5 flex flex-wrap" aria-label="Evidence">
            {h.evidence.map((e, j) => <li key={j} className="mr-1.5 mt-1.5 rounded-[5px] border border-line2 bg-panel2 px-2 py-[3px] text-[11.5px] text-soft">{e}</li>)}
          </ul>
        </li>
      ))}
    </ol>
  );
}

/* ----------------------------------------------------------- verification */
export function VerificationChecklist({ v, verifying, required = 3, liveChecks }: {
  v: Verification | null; verifying: boolean; required?: number; liveChecks?: VerificationCheck[];
}) {
  const checks = v?.checks ?? liveChecks ?? [];
  const last = checks[checks.length - 1];
  let streak = 0;
  for (let i = checks.length - 1; i >= 0 && checks[i].passed; i--) streak++;
  const rows: [string, boolean][] = [
    ["5xx rate below 2%", !!last && (last.error_rate_pct ?? 100) < 2],
    ["p95 latency below 500 ms", !!last && (last.p95_latency_ms ?? 1e9) < 500],
    ["Service status healthy", last?.status === "healthy"],
    [`${required} healthy checks in a row${checks.length ? ` (${Math.min(streak, required)}/${required})` : ""}`, v?.passed === true || streak >= required],
  ];
  if (!checks.length && !verifying && !v) return <p className="text-muted">Not verified yet. The incident is only marked resolved after {required} healthy checks in a row.</p>;
  return (
    <ul aria-label="Recovery checks">
      {rows.map(([label, ok]) => {
        const running = verifying && !ok;
        return (
          <li key={label} className={`flex items-center gap-2.5 py-2.5 transition-colors duration-300 ${ok ? "text-fg" : running ? "text-soft" : "text-dim"}`}>
            <span aria-hidden className={`inline-flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full border-[1.5px] text-[11px] font-bold transition-all duration-300 ${ok ? "border-ok bg-ok text-[#06140e] animate-pop" : running ? "border-accent border-t-transparent animate-spin" : "border-[#3a404c]"}`}>{ok ? "✓" : ""}</span>
            {label}<span className="sr-only">{ok ? ": passed" : running ? ": checking" : ": not passed"}</span>
          </li>
        );
      })}
    </ul>
  );
}

export function OutcomeBanner({ status, detail }: { status: string; detail?: string }) {
  if (status === "resolved")
    return (
      <div role="status" className="rounded-[9px] border border-[#1f5a43] bg-[#0d1a15] p-4 text-center animate-pop">
        <div className="flex items-center justify-center gap-2 text-[18px] font-bold text-ok"><CircleCheck aria-hidden className="h-5 w-5" />Incident resolved</div>
        <div className="mt-1 text-muted">Verified with live metrics{detail ? ` · ${detail}` : ""}</div>
      </div>
    );
  if (status === "escalated" || status === "failed")
    return (
      <div role="status" className={`rounded-[9px] border p-4 text-center animate-pop ${status === "failed" ? "border-bad/40 bg-bad/5" : "border-[#4a3a12] bg-warn/5"}`}>
        <div className={`flex items-center justify-center gap-2 text-[16px] font-bold ${status === "failed" ? "text-bad" : "text-warn"}`}><CircleX aria-hidden className="h-5 w-5" />Incident {status}</div>
        <div className="mt-1 text-muted">{detail ?? "Handed over to on-call."}</div>
      </div>
    );
  return null;
}

/* ---------------------------------------------------------------- approval */
export function ApprovalCard({ a, onDone, showIncident = true }: { a: Approval; onDone?: () => void; showIncident?: boolean }) {
  const { toast, announce } = useFeedback();
  const [confirm, setConfirm] = useState<null | "approve" | "reject">(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const target = String(a.args.service ?? "");

  const decide = async () => {
    if (!confirm) return;
    setBusy(true);
    try {
      await (confirm === "approve" ? api.approve(a.id, note || undefined) : api.reject(a.id, note || undefined));
      const msg = confirm === "approve" ? `Approved ${a.tool} on ${target}. The agent is resuming.` : `Rejected ${a.tool}. The incident is escalated to on-call.`;
      toast(msg, confirm === "approve" ? "success" : "info");
      announce(msg);
      setConfirm(null);
      setNote("");
      onDone?.();
    } catch (e) {
      toast(e instanceof Error ? e.message : String(e), "error");
    } finally {
      setBusy(false);
    }
  };

  const pending = a.status === "pending";
  return (
    <section aria-labelledby={`apr-${a.id}`} className={`panel animate-fade-up ${pending ? "border-[#5a4a1a]" : a.status === "approved" ? "border-[#1f5a43]" : "border-bad/30"}`}>
      <div className="panel-h">
        <h2 id={`apr-${a.id}`} className="flex flex-wrap items-center gap-2 font-medium">
          <ShieldAlert aria-hidden className="h-4 w-4 text-warn" />
          {pending ? "Pending" : "Decided"} · {showIncident ? <Link className="mono hover:text-accent2" to={`/incidents/${a.incident_id}`}>{a.incident_id}</Link> : <span className="mono">{a.incident_id}</span>}
        </h2>
        <Chip tone={pending ? "amber" : a.status === "approved" ? "green" : "red"}>{pending ? "AWAITING APPROVAL" : a.status.toUpperCase()}</Chip>
      </div>
      <dl className="grid grid-cols-[120px_1fr] gap-y-[11px] px-[18px] py-4 sm:grid-cols-[150px_1fr]">
        <dt className="text-muted">Action</dt><dd className="mono font-semibold">{a.tool}</dd>
        <dt className="text-muted">Target</dt><dd className="mono">{target || JSON.stringify(a.args)}</dd>
        <dt className="text-muted">Risk</dt><dd><RiskChip r={a.risk} /></dd>
        <dt className="text-muted">Why</dt><dd>{a.reason}</dd>
        {a.evidence.length > 0 && <><dt className="text-muted">Evidence</dt>
          <dd><ul className="flex flex-wrap gap-1.5">{a.evidence.map((e, i) => <li key={i} className="rounded-md bg-panel2 px-2 py-0.5 text-[11.5px] text-soft">{e}</li>)}</ul></dd></>}
        <dt className="text-muted">Idempotency key</dt><dd className="mono break-all text-dim">{a.idempotency_key}</dd>
      </dl>
      <div className="flex flex-wrap items-center gap-2.5 px-[18px] pb-[18px]">
        {pending ? (<>
          <button type="button" className="btn-primary px-[18px] py-[9px]" onClick={() => setConfirm("approve")}><Check aria-hidden className="h-4 w-4" />Approve</button>
          <button type="button" className="btn-bad px-[18px] py-[9px]" onClick={() => setConfirm("reject")}><X aria-hidden className="h-4 w-4" />Reject</button>
          <span className="text-[12px] text-dim">Requested {timeAgo(a.requested_at)}</span>
        </>) : (
          <span className={`btn pointer-events-none ${a.status === "approved" ? "bg-ok/15 text-ok" : "bg-bad/10 text-bad"}`}>
            {a.status === "approved" ? "✓ Approved" : "✕ Rejected"} by {a.decided_by} · {timeAgo(a.decided_at)}{a.decision_note ? ` · “${a.decision_note}”` : ""}
          </span>
        )}
      </div>
      <ConfirmDialog open={confirm !== null} busy={busy} onClose={() => setConfirm(null)} onConfirm={decide}
        tone={confirm === "reject" ? "danger" : "primary"}
        title={confirm === "approve" ? `Run ${a.tool} on ${target}?` : `Reject ${a.tool}?`}
        confirmLabel={confirm === "approve" ? "Approve and run" : "Reject"}
        extra={<label className="block"><span className="label mb-1 block">Note for the audit log (optional)</span>
          <input className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder={confirm === "approve" ? "e.g. checked with the team" : "e.g. not during peak traffic"} /></label>}>
        {confirm === "approve"
          ? <>This is a <b className="text-fg">{a.risk}-risk</b> action. It runs once (idempotency key <span className="mono text-soft">{a.idempotency_key}</span>), then the agent verifies recovery.</>
          : <>Nothing will be executed. The incident will be escalated to the on-call engineer.</>}
      </ConfirmDialog>
    </section>
  );
}
