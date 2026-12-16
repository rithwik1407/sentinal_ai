import { AlertTriangle, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Area, AreaChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export const PHASE_STYLE: Record<string, string> = {
  queued: "bg-line text-muted",
  planning: "bg-accent/15 text-accent2",
  investigating: "bg-accent/15 text-accent2",
  diagnosing: "bg-warn/15 text-warn",
  awaiting_approval: "bg-warn/15 text-warn",
  remediating: "bg-info/15 text-info",
  verifying: "bg-info/15 text-info",
  resolved: "bg-ok/15 text-ok",
  escalated: "bg-warn/10 text-warn",
  failed: "bg-bad/15 text-bad",
};
const ACTIVE = new Set(["planning", "investigating", "diagnosing", "remediating", "verifying"]);

export function StatusChip({ status }: { status: string }) {
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide ${PHASE_STYLE[status] ?? "bg-line text-muted"}`}>
      {ACTIVE.has(status) && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" />}
      {status.replace("_", " ")}
    </span>
  );
}

export function Chip({ children, tone = "gray" }: { children: ReactNode; tone?: "gray" | "red" | "green" | "amber" | "violet" | "blue" }) {
  const t = {
    gray: "bg-line text-muted", red: "bg-bad/15 text-bad", green: "bg-ok/15 text-ok", amber: "bg-warn/15 text-warn",
    violet: "bg-accent/15 text-accent2", blue: "bg-info/15 text-info",
  }[tone];
  return <span className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-semibold ${t}`}>{children}</span>;
}

export const SeverityChip = ({ s }: { s: string }) => <Chip tone={s === "SEV-1" ? "red" : s === "SEV-2" ? "amber" : "gray"}>{s}</Chip>;
export const RiskChip = ({ r }: { r: string }) => <Chip tone={r === "high" ? "red" : r === "medium" ? "amber" : "gray"}>{r.toUpperCase()}</Chip>;

export function HealthDot({ status }: { status: string }) {
  const c = status === "healthy" ? "bg-ok" : status === "degraded" || status === "restarting" ? "bg-warn" : "bg-bad";
  return <span className={`inline-block h-2 w-2 rounded-full ${c}`} />;
}

export function PageHeader({ title, sub, actions }: { title: string; sub?: string; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex items-end justify-between gap-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {sub && <p className="mt-1 text-muted">{sub}</p>}
      </div>
      <div className="flex items-center gap-2">{actions}</div>
    </div>
  );
}

export function Stat({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: string; tone?: "ok" | "bad" | "warn" }) {
  const c = tone === "ok" ? "text-ok" : tone === "bad" ? "text-bad" : tone === "warn" ? "text-warn" : "text-fg";
  return (
    <div className="panel px-4 py-3.5">
      <div className="text-[12px] text-muted">{label}</div>
      <div className={`mt-1.5 text-2xl font-semibold tracking-tight ${c}`}>{value}</div>
      {hint && <div className="mt-0.5 text-[11px] text-dim">{hint}</div>}
    </div>
  );
}

export function Spinner({ label }: { label?: string }) {
  return <div className="flex items-center gap-2 p-6 text-muted"><Loader2 className="h-4 w-4 animate-spin" />{label ?? "Loading"}</div>;
}

export function ErrorBanner({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <div className="mb-4 flex items-center gap-2 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-bad">
      <AlertTriangle className="h-4 w-4" /> {error}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="px-4 py-10 text-center text-muted">{children}</div>;
}

export function Json({ value, max = 320 }: { value: unknown; max?: number }) {
  return (
    <pre className="mono overflow-auto rounded-lg bg-bg/70 p-3 text-[11.5px] leading-relaxed text-[#c3c8d2]" style={{ maxHeight: max }}>
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

export function Collapsible({ head, children, defaultOpen = false }: { head: ReactNode; children: ReactNode; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div>
      <button className="flex w-full items-center gap-2 text-left" onClick={() => setOpen((o) => !o)}>
        {open ? <ChevronDown className="h-3.5 w-3.5 text-dim" /> : <ChevronRight className="h-3.5 w-3.5 text-dim" />}
        <div className="min-w-0 flex-1">{head}</div>
      </button>
      {open && <div className="mt-2 pl-5">{children}</div>}
    </div>
  );
}

export function ConfidenceBar({ value, tone = "accent" }: { value: number; tone?: "accent" | "bad" | "dim" }) {
  const c = tone === "bad" ? "bg-bad" : tone === "dim" ? "bg-dim" : "bg-accent";
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-line">
      <div className={`h-full rounded-full ${c} transition-all`} style={{ width: `${Math.round(value * 100)}%` }} />
    </div>
  );
}

export function MiniChart({ data, dataKey, threshold, max, color, unit = "" }: {
  data: Record<string, number>[]; dataKey: string; threshold?: number; max?: number; color?: string; unit?: string;
}) {
  const last = data.length ? data[data.length - 1][dataKey] : 0;
  const bad = threshold !== undefined && last > threshold;
  const col = color ?? (bad ? "#f87171" : "#34d399");
  const id = `g-${dataKey}-${col.slice(1)}`;
  return (
    <ResponsiveContainer width="100%" height="100%">
      <AreaChart data={data} margin={{ top: 4, right: 2, left: 2, bottom: 0 }}>
        <defs>
          <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={col} stopOpacity={0.3} />
            <stop offset="100%" stopColor={col} stopOpacity={0} />
          </linearGradient>
        </defs>
        <XAxis dataKey="ts" hide />
        <YAxis hide domain={[0, max ?? "auto"]} />
        {threshold !== undefined && <ReferenceLine y={threshold} stroke="#fbbf24" strokeDasharray="4 4" strokeOpacity={0.5} />}
        <Tooltip
          contentStyle={{ background: "#111318", border: "1px solid #2a2f3a", borderRadius: 8, fontSize: 12 }}
          labelFormatter={(v) => new Date(Number(v) * 1000).toLocaleTimeString()}
          formatter={(v: number) => [`${v}${unit}`, dataKey]}
        />
        <Area type="monotone" dataKey={dataKey} stroke={col} strokeWidth={1.8} fill={`url(#${id})`} isAnimationActive={false} />
      </AreaChart>
    </ResponsiveContainer>
  );
}

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return "—";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return `${Math.max(0, Math.floor(s))}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function fmtDuration(sec: number | null | undefined): string {
  if (sec === null || sec === undefined) return "—";
  if (sec < 60) return `${Math.round(sec)}s`;
  const m = Math.floor(sec / 60);
  return `${m}m ${Math.round(sec % 60)}s`;
}

export const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`);

export const CAUSE_LABEL: Record<string, string> = {
  db_connection_exhaustion: "DB connection exhaustion",
  high_cpu: "CPU saturation",
  memory_exhaustion: "Memory exhaustion",
  bad_deployment: "Bad deployment",
  cache_inconsistency: "Cache inconsistency",
  unhealthy_replica: "Unhealthy replica",
  downstream_latency: "Slow downstream dependency",
  unknown: "Unknown",
};
export const causeLabel = (c: string | null | undefined) => (c ? CAUSE_LABEL[c] ?? c : "—");

export const fmtMs = (ms: number) => (ms < 10 ? `${ms.toFixed(1)} ms` : `${Math.round(ms)} ms`);
