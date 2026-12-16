import { Plus, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Empty, ErrorBanner, PageHeader, SeverityChip, Spinner, StatusChip, causeLabel, timeAgo } from "../components/ui";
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
      <PageHeader title="Incidents" sub="Every alert or report becomes an incident session with saved state."
        actions={<button className="btn-primary" onClick={() => setShowNew(true)}><Plus className="h-4 w-4" />New incident</button>} />
      <ErrorBanner error={error} />
      {showNew && <NewIncident onClose={() => setShowNew(false)} onCreated={refresh} />}
      <div className="mb-3 flex gap-1.5">
        {FILTERS.map((f) => (
          <button key={f.key} onClick={() => setFilter(f.key)}
            className={`rounded-lg px-3 py-1.5 text-[12.5px] ${filter === f.key ? "bg-panel2 text-fg" : "text-muted hover:text-fg"}`}>{f.label}</button>
        ))}
      </div>
      <div className="panel overflow-hidden">
        {!data ? <Spinner /> : data.length === 0 ? <Empty>No incidents match this filter.</Empty> : (
          <table className="w-full">
            <thead><tr>{["ID", "Title", "Service", "Severity", "Root cause", "Status", "Progress", "Created"].map((h) => <th key={h} className="th">{h}</th>)}</tr></thead>
            <tbody>
              {data.map((i) => (
                <tr key={i.id} className="hover:bg-panel2/50">
                  <td className="td mono whitespace-nowrap"><Link className="hover:text-accent2" to={`/incidents/${i.id}`}>{i.id}</Link></td>
                  <td className="td max-w-[300px]"><div className="truncate">{i.title}</div><div className="text-[11px] text-dim">{i.source}</div></td>
                  <td className="td">{i.service}</td>
                  <td className="td"><SeverityChip s={i.severity} /></td>
                  <td className="td text-muted">{i.root_cause ? <>{causeLabel(i.root_cause)} <span className="text-dim">{i.root_cause_confidence !== null ? `${Math.round(i.root_cause_confidence * 100)}%` : ""}</span></> : "—"}</td>
                  <td className="td"><StatusChip status={i.status} /></td>
                  <td className="td w-40">
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-line">
                      <div className={`h-full rounded-full ${i.status === "failed" ? "bg-bad" : i.status === "resolved" ? "bg-ok" : "bg-accent"}`} style={{ width: `${i.progress * 100}%` }} />
                    </div>
                    <div className="mt-1 truncate text-[11px] text-dim">{i.current_step}</div>
                  </td>
                  <td className="td text-muted">{timeAgo(i.created_at)}</td>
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
  const [form, setForm] = useState({ title: "", service: "orders-api", description: "", severity: "SEV-2", investigate: true });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    if (form.title.trim().length < 3) { setErr("Enter a title of at least 3 characters"); return; }
    setBusy(true);
    try {
      const inc = await api.createIncident(form);
      onCreated();
      nav(form.investigate ? `/live/${inc.id}` : `/incidents/${inc.id}`);
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };

  return (
    <div className="panel mb-4 p-4">
      <div className="mb-3 flex items-center justify-between font-medium">Open an incident manually <button onClick={onClose} className="text-muted hover:text-fg"><X className="h-4 w-4" /></button></div>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
        <label className="md:col-span-2"><div className="label mb-1">Title</div>
          <input className="input" value={form.title} placeholder="orders-api returning HTTP 500" onChange={(e) => { setErr(null); setForm({ ...form, title: e.target.value }); }} /></label>
        <label><div className="label mb-1">Service</div>
          <select className="input" value={form.service} onChange={(e) => setForm({ ...form, service: e.target.value })}>{SERVICES.map((s) => <option key={s}>{s}</option>)}</select></label>
        <label><div className="label mb-1">Severity</div>
          <select className="input" value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>{["SEV-1", "SEV-2", "SEV-3"].map((s) => <option key={s}>{s}</option>)}</select></label>
        <label className="md:col-span-4"><div className="label mb-1">Description</div>
          <textarea className="input h-16" value={form.description} placeholder="What are users seeing?" onChange={(e) => setForm({ ...form, description: e.target.value })} /></label>
      </div>
      {err && <div className="mt-2 text-[12.5px] text-bad">{err}</div>}
      <div className="mt-3 flex items-center gap-3">
        <button className="btn-primary" disabled={busy} onClick={submit}>Create incident</button>
        <label className="flex items-center gap-2 text-muted"><input type="checkbox" checked={form.investigate} onChange={(e) => setForm({ ...form, investigate: e.target.checked })} />Start the agent now</label>
      </div>
    </div>
  );
}
