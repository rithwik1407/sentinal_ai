import { Check, CircleAlert, CircleCheck, CircleX, ShieldAlert, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type Approval, type Hypothesis, type ToolCallRecord, type Verification } from "../services/api";
import { Chip, Collapsible, ConfidenceBar, Json, RiskChip, causeLabel, fmtMs, timeAgo } from "./ui";

export function ToolStatus({ c }: { c: Pick<ToolCallRecord, "status" | "duration_ms" | "attempts" | "idempotent_replay"> }) {
  if (c.status === "success")
    return <Chip tone="green">✓ {fmtMs(c.duration_ms)}{c.attempts > 1 ? ` · ${c.attempts - 1} retr${c.attempts > 2 ? "ies" : "y"}` : ""}{c.idempotent_replay ? " · replay" : ""}</Chip>;
  if (c.status === "blocked") return <Chip tone="amber">blocked</Chip>;
  if (c.status === "denied") return <Chip tone="red">denied</Chip>;
  return <Chip tone="red">{c.status.replace("_", " ")}</Chip>;
}

export function ToolCallRow({ c, index }: { c: ToolCallRecord; index: number }) {
  return (
    <div className="border-b border-line/60 px-4 py-2.5">
      <Collapsible head={
        <div className="flex items-center gap-2">
          <span className="mono w-6 text-[11px] text-dim">#{index + 1}</span>
          <span className={`mono font-medium ${c.status === "blocked" ? "text-warn" : ""}`}>{c.tool}</span>
          <span className="mono truncate text-[11.5px] text-dim">{JSON.stringify(c.args)}</span>
          <span className="flex-1" />
          <ToolStatus c={c} />
        </div>
      }>
        {c.reasoning && <div className="mb-2 text-[12.5px] text-muted">Why: {c.reasoning}</div>}
        {c.error && <div className="mb-2 text-[12.5px] text-bad">{c.error}</div>}
        {c.result && <Json value={c.result} />}
      </Collapsible>
    </div>
  );
}

export function Hypotheses({ items }: { items: Hypothesis[] }) {
  return (
    <div className="space-y-2.5">
      {items.map((h, i) => (
        <div key={i} className={`rounded-lg border p-3 ${i === 0 ? "border-bad/30 bg-bad/5" : "border-line"}`}>
          <div className="flex items-center justify-between">
            <span className="font-medium">H{i + 1} · {causeLabel(h.cause)}</span>
            <span className={`mono ${i === 0 ? "text-bad" : "text-muted"}`}>{h.confidence.toFixed(2)}</span>
          </div>
          <div className="mt-2"><ConfidenceBar value={h.confidence} tone={i === 0 ? "bad" : "dim"} /></div>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {h.evidence.map((e, j) => <span key={j} className="rounded-md border border-line2 bg-panel2 px-2 py-0.5 text-[11.5px] text-[#c3c8d2]">{e}</span>)}
          </div>
        </div>
      ))}
    </div>
  );
}

export function VerificationPanel({ v }: { v: Verification | null }) {
  if (!v) return <div className="text-muted">Not verified yet. An incident is only marked resolved after consecutive healthy checks.</div>;
  return (
    <div>
      <div className={`mb-2 flex items-center gap-2 font-medium ${v.passed ? "text-ok" : "text-bad"}`}>
        {v.passed ? <CircleCheck className="h-4 w-4" /> : <CircleX className="h-4 w-4" />}{v.passed ? "Recovery verified" : "Not recovered"}: {v.reason}
      </div>
      <div className="flex flex-wrap gap-1.5">
        {v.checks.map((c) => (
          <span key={c.poll} className={`rounded-md px-2 py-1 text-[11.5px] ${c.passed ? "bg-ok/10 text-ok" : "bg-bad/10 text-bad"}`}>
            #{c.poll} {c.status} · {c.error_rate_pct ?? "?"}% · {c.p95_latency_ms !== undefined ? Math.round(c.p95_latency_ms) : "?"}ms
          </span>
        ))}
      </div>
    </div>
  );
}

export function ApprovalCard({ a, onDone, showIncident = true }: { a: Approval; onDone?: () => void; showIncident?: boolean }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const decide = async (approve: boolean) => {
    setBusy(true);
    setErr(null);
    try {
      await (approve ? api.approve(a.id, note || undefined) : api.reject(a.id, note || undefined));
      onDone?.();
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };
  const pending = a.status === "pending";
  return (
    <div className={`panel ${pending ? "border-warn/40" : a.status === "approved" ? "border-ok/30" : "border-bad/30"}`}>
      <div className="panel-h">
        <span className="flex items-center gap-2"><ShieldAlert className="h-4 w-4 text-warn" />{a.id}{showIncident && <> · <Link className="mono text-muted hover:text-accent2" to={`/incidents/${a.incident_id}`}>{a.incident_id}</Link></>}</span>
        <Chip tone={pending ? "amber" : a.status === "approved" ? "green" : "red"}>{a.status.toUpperCase()}</Chip>
      </div>
      <div className="grid grid-cols-[140px_1fr] gap-y-2.5 px-4 py-3.5">
        <span className="text-muted">Action</span><span className="mono font-semibold">{a.tool}</span>
        <span className="text-muted">Arguments</span><span className="mono">{JSON.stringify(a.args)}</span>
        <span className="text-muted">Risk</span><span><RiskChip r={a.risk} /></span>
        <span className="text-muted">Why</span><span>{a.reason}</span>
        <span className="text-muted">Evidence</span>
        <span className="flex flex-wrap gap-1.5">{a.evidence.length ? a.evidence.map((e, i) => <span key={i} className="rounded-md bg-panel2 px-2 py-0.5 text-[11.5px]">{e}</span>) : "—"}</span>
        <span className="text-muted">Idempotency key</span><span className="mono text-[11.5px] text-dim">{a.idempotency_key}</span>
        <span className="text-muted">Requested</span><span className="text-muted">{timeAgo(a.requested_at)}</span>
      </div>
      <div className="flex items-center gap-2 border-t border-line px-4 py-3">
        {pending ? (
          <>
            <input className="input max-w-[320px]" placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
            <button className="btn-primary" disabled={busy} onClick={() => decide(true)}><Check className="h-4 w-4" />Approve</button>
            <button className="btn-bad" disabled={busy} onClick={() => decide(false)}><X className="h-4 w-4" />Reject</button>
          </>
        ) : (
          <span className="flex items-center gap-1.5 text-muted"><CircleAlert className="h-4 w-4" />{a.status} by {a.decided_by} {timeAgo(a.decided_at)}{a.decision_note ? ` — “${a.decision_note}”` : ""}</span>
        )}
        {err && <span className="text-[12.5px] text-bad">{err}</span>}
      </div>
    </div>
  );
}
