import { AlertTriangle, ChevronRight, Loader2 } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Area, AreaChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

export const PHASE_STYLE: Record<string, string> = {
  queued: "bg-line text-muted",
  planning: "bg-accent/15 text-accent2",
  investigating: "bg-accent/15 text-accent2",
  diagnosing: "bg-warn/15 text-warn",
  awaiting_approval: "bg-warn/15 text-warn",
  remediating: "bg-accent/15 text-accent2",
  verifying: "bg-info/15 text-info",
  resolved: "bg-ok/15 text-ok",
  escalated: "bg-warn/10 text-warn",
  failed: "bg-bad/15 text-bad",
};
const ACTIVE = new Set(["planning", "investigating", "diagnosing", "remediating", "verifying"]);
export const isActivePhase = (s: string) => ACTIVE.has(s);
export const isTerminal = (s: string) => s === "resolved" || s === "escalated" || s === "failed";

export function StatusChip({ status }: { status: string }) {
  const label = status.replace(/_/g, " ");
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide transition-colors duration-300 ${PHASE_STYLE[status] ?? "bg-line text-muted"}`}>
      {ACTIVE.has(status) && <span aria-hidden className="h-1.5 w-1.5 animate-pulse rounded-full bg-current" />}
      {status === "resolved" && <span aria-hidden>✓</span>}
      {label}
    </span>
  );
}

type Tone = "gray" | "red" | "green" | "amber" | "violet" | "blue";
const TONE: Record<Tone, string> = {
  gray: "bg-line text-muted", red: "bg-bad/15 text-bad", green: "bg-ok/15 text-ok", amber: "bg-warn/15 text-warn",
  violet: "bg-accent/15 text-accent2", blue: "bg-info/15 text-info",
};
export function Chip({ children, tone = "gray", title }: { children: ReactNode; tone?: Tone; title?: string }) {
  return <span title={title} className={`inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-0.5 text-[11px] font-semibold ${TONE[tone]}`}>{children}</span>;
}

export const SeverityChip = ({ s }: { s: string }) => <Chip tone={s === "SEV-1" ? "red" : s === "SEV-2" ? "amber" : "gray"}>{s}</Chip>;
export const RiskChip = ({ r }: { r: string }) => (
  <Chip tone={r === "high" ? "red" : r === "medium" ? "amber" : "gray"}><span className="sr-only">Risk: </span>{r.toUpperCase()}{r !== "low" ? " RISK" : ""}</Chip>
);

export function HealthDot({ status }: { status: string }) {
  const c = status === "healthy" ? "bg-ok" : status === "degraded" || status === "restarting" ? "bg-warn" : "bg-bad";
  return (
    <span className="relative inline-flex h-2 w-2" aria-hidden>
      {status !== "healthy" && <span className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-60 ${c}`} />}
      <span className={`relative inline-flex h-2 w-2 rounded-full ${c}`} />
    </span>
  );
}

export function PageHeader({ title, sub, actions, badge }: { title: string; sub?: string; actions?: ReactNode; badge?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-4 animate-fade-in">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
          {badge}
        </div>
        {sub && <p className="mt-1 max-w-3xl text-muted">{sub}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

/** Animated number that counts up when it changes (instant when reduced motion is requested). */
export function CountUp({ value, format = (n) => String(Math.round(n)) }: { value: number; format?: (n: number) => string }) {
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduce || from.current === value) { setShown(value); from.current = value; return; }
    const start = performance.now(), a = from.current, dur = 600;
    let raf = 0;
    const tick = (t: number) => {
      const k = Math.min(1, (t - start) / dur), e = 1 - Math.pow(1 - k, 3);
      setShown(a + (value - a) * e);
      if (k < 1) raf = requestAnimationFrame(tick); else from.current = value;
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value]);
  return <span aria-hidden>{format(shown)}</span>;
}

export function Stat({ label, value, numeric, format, hint, tone }: {
  label: string; value?: ReactNode; numeric?: number | null; format?: (n: number) => string; hint?: string; tone?: "ok" | "bad" | "warn";
}) {
  const c = tone === "ok" ? "text-ok" : tone === "bad" ? "text-bad" : tone === "warn" ? "text-warn" : "text-fg";
  const text = numeric !== undefined && numeric !== null ? (format ?? ((n: number) => String(Math.round(n))))(numeric) : value;
  return (
    <div className="panel px-4 py-3.5 transition-colors duration-200 hover:border-line2">
      <div className="text-[12px] text-muted">{label}</div>
      <div className={`mt-1.5 text-[26px] font-bold leading-tight tracking-tight ${c}`}>
        {numeric !== undefined && numeric !== null ? <><CountUp value={numeric} format={format} /><span className="sr-only">{text}</span></> : value}
      </div>
      {hint && <div className="mt-0.5 text-[11.5px] text-dim">{hint}</div>}
    </div>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return <div role="status" className="flex items-center gap-2 p-6 text-muted"><Loader2 aria-hidden className="h-4 w-4 animate-spin" />{label}…</div>;
}

export function Skeleton({ className = "" }: { className?: string }) {
  return <div aria-hidden className={`skeleton ${className}`} />;
}

export function PageSkeleton() {
  return (
    <div role="status" aria-label="Loading page">
      <Skeleton className="mb-2 h-6 w-48" />
      <Skeleton className="mb-6 h-4 w-96 max-w-full" />
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[86px]" />)}</div>
      <Skeleton className="h-64" />
    </div>
  );
}

export function ErrorBanner({ error }: { error: string | null }) {
  if (!error) return null;
  return (
    <div role="alert" className="mb-4 flex items-center gap-2 rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-bad animate-fade-in">
      <AlertTriangle aria-hidden className="h-4 w-4 shrink-0" /> {error}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="px-4 py-10 text-center text-muted">{children}</div>;
}

/** A scrollable area that keyboard users can focus and scroll (WCAG 2.1.1). */
export function ScrollRegion({ label, className = "", children, innerRef }: {
  label: string; className?: string; children: ReactNode; innerRef?: React.Ref<HTMLDivElement>;
}) {
  return <div ref={innerRef} role="region" aria-label={label} tabIndex={0} className={`overflow-auto ${className}`}>{children}</div>;
}

export function Json({ value, max = 320, label = "JSON result" }: { value: unknown; max?: number; label?: string }) {
  return (
    <pre tabIndex={0} aria-label={label} className="mono overflow-auto rounded-lg bg-bg/70 p-3 text-[11.5px] leading-relaxed text-soft" style={{ maxHeight: max }}>
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

export function Collapsible({ head, children, defaultOpen = false }: { head: ReactNode; children: ReactNode; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  return (
    <div>
      <button type="button" aria-expanded={open} aria-controls={id} className="flex w-full items-center gap-2 rounded-md text-left" onClick={() => setOpen((o) => !o)}>
        <ChevronRight aria-hidden className={`h-3.5 w-3.5 shrink-0 text-dim transition-transform duration-200 ${open ? "rotate-90" : ""}`} />
        <div className="min-w-0 flex-1">{head}</div>
      </button>
      <div id={id} hidden={!open} className="mt-2 pl-5 animate-fade-in">{open && children}</div>
    </div>
  );
}

/** Bar that animates from 0 to its value on first render. */
export function ConfidenceBar({ value, tone = "accent", label }: { value: number; tone?: "accent" | "bad" | "dim" | "ok"; label: string }) {
  const [w, setW] = useState(0);
  useEffect(() => { const t = requestAnimationFrame(() => setW(value)); return () => cancelAnimationFrame(t); }, [value]);
  const c = tone === "bad" ? "bg-bad" : tone === "dim" ? "bg-[#4a5160]" : tone === "ok" ? "bg-ok" : "bg-accent";
  return (
    <div role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value * 100)}
      className="h-[7px] w-full overflow-hidden rounded-full bg-line">
      <div className={`h-full rounded-full ${c} transition-[width] duration-700 ease-out`} style={{ width: `${Math.round(w * 100)}%` }} />
    </div>
  );
}

export function ProgressBar({ value, label, tone }: { value: number; label: string; tone?: "ok" | "bad" | "accent" }) {
  const c = tone === "ok" ? "bg-ok" : tone === "bad" ? "bg-bad" : "bg-accent";
  return (
    <div role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value * 100)}
      className="h-1.5 w-full overflow-hidden rounded-full bg-line">
      <div className={`h-full rounded-full ${c} transition-[width] duration-500 ease-out`} style={{ width: `${value * 100}%` }} />
    </div>
  );
}

/** Accessible on/off switch backed by a real checkbox. */
export function Switch({ checked, onChange, label, description }: { checked: boolean; onChange: (v: boolean) => void; label: string; description?: string }) {
  const id = useId();
  return (
    <label htmlFor={id} className="flex cursor-pointer items-start gap-3">
      <span className="relative mt-0.5 inline-flex shrink-0">
        <input id={id} type="checkbox" role="switch" checked={checked} onChange={(e) => onChange(e.target.checked)} className="peer sr-only" />
        <span aria-hidden className="h-5 w-9 rounded-full bg-line2 transition-colors duration-200 peer-checked:bg-accent peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-accent2" />
        <span aria-hidden className="absolute left-0.5 top-0.5 h-4 w-4 rounded-full bg-fg shadow transition-transform duration-200 peer-checked:translate-x-4" />
      </span>
      <span><span className="block">{label}</span>{description && <span className="block text-[12px] text-dim">{description}</span>}</span>
    </label>
  );
}

export function MiniChart({ data, dataKey, threshold, max, color, unit = "", label }: {
  data: Record<string, number>[]; dataKey: string; threshold?: number; max?: number; color?: string; unit?: string; label: string;
}) {
  const last = data.length ? data[data.length - 1][dataKey] : 0;
  const bad = threshold !== undefined && last > threshold;
  const col = color ?? (bad ? "#f87171" : "#34d399");
  const id = `g-${dataKey}-${col.slice(1)}`;
  const first = data.length ? data[0][dataKey] : 0;
  const summary = `${label}: now ${last}${unit}, ${data.length ? `was ${first}${unit} at the start of the window` : "no data"}${threshold !== undefined ? `, alert threshold ${threshold}${unit}` : ""}.`;
  return (
    <div role="img" aria-label={summary} className="h-full w-full">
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
            formatter={(v: number) => [`${v}${unit}`, label]}
          />
          <Area type="monotone" dataKey={dataKey} stroke={col} strokeWidth={2} fill={`url(#${id})`} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div>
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
export const fmtMs = (ms: number) => (ms < 10 ? `${ms.toFixed(1)} ms` : `${Math.round(ms)} ms`);

export const CAUSE_LABEL: Record<string, string> = {
  db_connection_exhaustion: "Database connection pool exhausted",
  high_cpu: "CPU saturation",
  memory_exhaustion: "Memory exhaustion",
  bad_deployment: "Bad deployment",
  cache_inconsistency: "Cache inconsistency",
  unhealthy_replica: "Unhealthy replica",
  downstream_latency: "Slow downstream dependency",
  api_asleep: "API was asleep (cold start)",
  api_down: "API down",
  bad_deploy: "Bad Render deploy",
  deploy_failed: "Render deploy failed",
  deploy_failed_transient: "Render deploy failed (temporary)",
  render_suspended: "Render service suspended",
  database_down: "MongoDB disconnected",
  database_config: "MongoDB connection settings",
  redis_down: "Redis (Upstash) down",
  redis_quota: "Upstash request limit",
  worker_stopped: "Alert worker stopped",
  alerts_failing_transient: "Alerts failing (temporary)",
  alerts_failing_credentials: "Alerts failing (credentials)",
  telegram_webhook: "Telegram webhook",
  frontend_down: "Web app down (Vercel)",
  web_deploy_failed: "Vercel deploy failed",
  proxy_broken: "Vercel /api proxy broken",
  slow_api: "Slow API",
  unknown: "Unknown",
};
export const causeLabel = (c: string | null | undefined) => (c ? CAUSE_LABEL[c] ?? c : "—");
