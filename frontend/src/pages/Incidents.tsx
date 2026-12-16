import { Plus, X } from "lucide-react";
import { useId, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useFeedback } from "../components/feedback";
import { Empty, ErrorBanner, PageHeader, ProgressBar, SeverityChip, Skeleton, StatusChip, Switch, causeLabel, timeAgo } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

const FILTERS = [
  { key: "", label: "All" }, { key: "active", label: "Active" }, { key: "awaiting_approval", label: "Awaiting approval" },
  { key: "resolved", label: "Resolved" }, { key: "escalated", label: "Escalated" }, { key: "failed", label: "Failed" },
];
const SERVICES = ["orders-api", "payments-api", "checkout-api"];

export default function Incidents() {
  const [filter, setFilter] = useState("");
  const [showNew, setShowNew] = useState(false);
  const { data, error, refresh } = usePoll(() => api.incidents(filter || undefined), 3000, [filter]);

  return (
    <div>
      <PageHeader title="Incidents" sub="Every alert becomes an incident session with saved state."
        actions={<button type="button" className="btn-primary" aria-expanded={showNew} onClick={() => setShowNew((v) => !v)}><Plus aria-hidden className="h-4 w-4" />New incident</button>} />
      <ErrorBanner error={error} />
      {showNew && <NewIncident onClose={() => setShowNew(false)} onCreated={refresh} />}
      <div role="group" aria-label="Filter incidents by status" className="mb-3 flex flex-wrap gap-1 rounded-xl border border-line bg-panel p-1 w-fit">
        {FILTERS.map((f) => (
          <button type="button" key={f.key} aria-pressed={filter === f.key} onClick={() => setFilter(f.key)}
            className={`rounded-lg px-3 py-1.5 text-[12.5px] transition-colors duration-150 ${filter === f.key ? "bg-panel2 text-fg shadow-sm" : "text-muted hover:text-fg"}`}>{f.label}</button>
        ))}
      </div>
      <div className="panel overflow-x-auto">
        {!data ? <div className="space-y-2 p-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-10" />)}</div>
          : data.length === 0 ? <Empty>No incidents match this filter.</Empty> : (
            <table className="w-full">
              <caption className="sr-only">Incidents{filter ? `, filtered to ${filter.replace(/_/g, " ")}` : ""}, newest first</caption>
              <thead><tr>{["ID", "Title", "Service", "Severity", "Root cause", "Status", "Progress", "Created"].map((h) => <th key={h} scope="col" className="th">{h}</th>)}</tr></thead>
              <tbody>
                {data.map((i) => (
                  <tr key={i.id} className="row-hover">
                    <td className="td mono whitespace-nowrap"><Link className="hover:text-accent2" to={`/incidents/${i.id}`}>{i.id}</Link></td>
                    <td className="td max-w-[300px]"><div className="truncate">{i.title}</div><div className="text-[11px] text-dim">{i.source}</div></td>
                    <td className="td whitespace-nowrap">{i.service}</td>
                    <td className="td"><SeverityChip s={i.severity} /></td>
                    <td className="td text-muted">{i.root_cause ? <>{causeLabel(i.root_cause)} <span className="text-dim">{i.root_cause_confidence !== null ? `${Math.round(i.root_cause_confidence * 100)}%` : ""}</span></> : "—"}</td>
                    <td className="td"><StatusChip status={i.status} /></td>
                    <td className="td w-40 min-w-[140px]">
                      <ProgressBar value={i.progress} label={`${i.id} progress`} tone={i.status === "failed" ? "bad" : i.status === "resolved" ? "ok" : "accent"} />
                      <div className="mt-1 truncate text-[11px] text-dim">{i.current_step}</div>
                    </td>
                    <td className="td whitespace-nowrap text-muted">{timeAgo(i.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </div>
    </div>
  );
}

function NewIncident({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const nav = useNavigate();
  const { toast } = useFeedback();
  const ids = { title: useId(), service: useId(), sev: useId(), desc: useId(), err: useId() };
  const [form, setForm] = useState({ title: "", service: "orders-api", description: "", severity: "SEV-2", investigate: true });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (form.title.trim().length < 3) { setErr("Enter a title of at least 3 characters."); return; }
    setBusy(true);
    try {
      const inc = await api.createIncident(form);
      toast(`${inc.id} created${form.investigate ? ". The agent is starting." : "."}`);
      onCreated();
      nav(form.investigate ? `/live/${inc.id}` : `/incidents/${inc.id}`);
    } catch (e2) { setErr(e2 instanceof Error ? e2.message : String(e2)); } finally { setBusy(false); }
  };

  return (
    <form onSubmit={submit} aria-labelledby="new-h" className="panel mb-4 p-4 animate-fade-up" noValidate>
      <div className="mb-3 flex items-center justify-between">
        <h2 id="new-h" className="font-medium">Open an incident manually</h2>
        <button type="button" onClick={onClose} aria-label="Close form" className="rounded p-1 text-muted hover:text-fg"><X className="h-4 w-4" /></button>
      </div>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
        <div className="md:col-span-2"><label htmlFor={ids.title} className="label mb-1 block">Title</label>
          <input id={ids.title} className="input" value={form.title} placeholder="orders-api returning HTTP 500" autoFocus required
            aria-invalid={!!err} aria-describedby={err ? ids.err : undefined}
            onChange={(e) => { setErr(null); setForm({ ...form, title: e.target.value }); }} /></div>
        <div><label htmlFor={ids.service} className="label mb-1 block">Service</label>
          <select id={ids.service} className="input" value={form.service} onChange={(e) => setForm({ ...form, service: e.target.value })}>{SERVICES.map((s) => <option key={s}>{s}</option>)}</select></div>
        <div><label htmlFor={ids.sev} className="label mb-1 block">Severity</label>
          <select id={ids.sev} className="input" value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>{["SEV-1", "SEV-2", "SEV-3"].map((s) => <option key={s}>{s}</option>)}</select></div>
        <div className="md:col-span-4"><label htmlFor={ids.desc} className="label mb-1 block">Description</label>
          <textarea id={ids.desc} className="input h-16 resize-y" value={form.description} placeholder="What are users seeing?" onChange={(e) => setForm({ ...form, description: e.target.value })} /></div>
      </div>
      {err && <p id={ids.err} role="alert" className="mt-2 text-[12.5px] text-bad">{err}</p>}
      <div className="mt-4 flex flex-wrap items-center gap-4">
        <button type="submit" className="btn-primary" disabled={busy}>{busy ? "Creating…" : "Create incident"}</button>
        <Switch checked={form.investigate} onChange={(v) => setForm({ ...form, investigate: v })} label="Start the agent now" />
      </div>
    </form>
  );
}
