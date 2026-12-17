import { Loader2, RefreshCw } from "lucide-react";
import { useState } from "react";
import { api, type ComponentStatus, type TargetStatus } from "../services/api";
import { useFeedback } from "./feedback";
import { Chip, HealthDot } from "./ui";

const ROWS: { key: string; label: string; integration: string }[] = [
  { key: "api", label: "API (Render)", integration: "api" },
  { key: "ops", label: "Database, Redis, alerts, Telegram", integration: "ops" },
  { key: "web", label: "Web app (Vercel)", integration: "web" },
  { key: "render", label: "Render deploys", integration: "render" },
  { key: "vercel", label: "Vercel deploys", integration: "vercel" },
];

function detail(key: string, c: ComponentStatus): string {
  if (c.error && !c.ok) return c.error;
  switch (key) {
    case "api":
      return `${c.latency_ms} ms · database ${c.db ?? "?"}${c.cold_start ? " · was asleep" : ""}`;
    case "ops": {
      if (c.problems?.length) return c.problems.map((p: { message: string }) => p.message).join(" · ");
      const q = c.queue ?? {};
      return `Redis ${c.redis?.latencyMs ?? "?"} ms · ${q.delayed ?? 0} alerts scheduled · worker ${c.worker?.running === false ? "stopped" : "running"}` +
        (c.telegram?.configured ? ` · Telegram webhook ${c.telegram.webhookSet ? "set" : "missing"}` : "");
    }
    case "web":
      return `site ${c.site?.ok ? "ok" : "failing"} · /api proxy ${c.api_proxy?.ok ? "ok" : "failing"}`;
    case "render": {
      const d = c.latest_deploy;
      return c.suspended ? "suspended" : d ? `${c.plan} · latest ${d.commit} ${d.status}` : `${c.plan}`;
    }
    case "vercel": {
      const d = c.latest;
      return d ? `latest ${d.commit || d.id} ${d.state}` : "no deployments";
    }
    default:
      return "";
  }
}

const ago = (t?: number | null) => {
  if (!t) return "not checked yet";
  const s = Math.max(0, Math.round(Date.now() / 1000 - t));
  return s < 60 ? `checked ${s}s ago` : `checked ${Math.round(s / 60)} min ago`;
};

export function TargetPanel({ t, onChecked }: { t: TargetStatus; onChecked?: () => void }) {
  const { toast } = useFeedback();
  const [busy, setBusy] = useState(false);
  const check = async () => {
    setBusy(true);
    try {
      const r = await api.targetCheck();
      toast(r.opened_incidents ? `${r.opened_incidents} new incident(s) opened` : "Checked: nothing new is wrong");
      onChecked?.();
    } catch (e) { toast(e instanceof Error ? e.message : String(e), "error"); } finally { setBusy(false); }
  };
  const comps = t.components ?? {};
  return (
    <section aria-labelledby="tgt-h" className="panel">
      <div className="panel-h">
        <h2 id="tgt-h">{t.label}</h2>
        <span className="flex items-center gap-2 text-[12px] font-normal text-muted">
          <span>{ago(t.checked_at)}</span>
          <button type="button" className="btn-ghost !py-1" onClick={check} disabled={busy}>
            {busy ? <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw aria-hidden className="h-3.5 w-3.5" />}
            {busy ? "Checking…" : "Check now"}
          </button>
        </span>
      </div>
      <ul className="px-4 py-1">
        {ROWS.map(({ key, label, integration }) => {
          const c = comps[key];
          const integ = t.integrations?.[integration];
          const connected = integ?.connected ?? true;
          const status = !connected ? "off" : !c ? "pending" : c.ok ? "healthy" : "down";
          return (
            <li key={key} className="flex items-center justify-between gap-3 border-b border-line/70 py-[9px] last:border-0">
              <span className="flex min-w-0 items-center gap-2">
                {status === "healthy" || status === "down" ? <HealthDot status={status} /> : <span aria-hidden className="h-2 w-2 rounded-full bg-line2" />}
                <span className="shrink-0">{label}</span>
                <span className="hidden truncate text-[12px] text-muted md:inline">
                  {!connected ? `Not connected: set ${integ?.needs}` : c ? detail(key, c) : "waiting for the first check"}
                </span>
              </span>
              <Chip tone={status === "healthy" ? "green" : status === "down" ? "red" : "gray"}>
                {status === "healthy" ? "● healthy" : status === "down" ? "● problem" : status === "off" ? "not connected" : "pending"}
              </Chip>
            </li>
          );
        })}
      </ul>
      <p className="px-4 pb-3 text-[11.5px] text-dim">
        Pinged every {t.check_interval_seconds ?? 60}s (this also keeps Render's free instance awake); deep checks every {Math.round((t.deep_check_interval_seconds ?? 300) / 60)} min.
      </p>
    </section>
  );
}
