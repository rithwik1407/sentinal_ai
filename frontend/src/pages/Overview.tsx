import { ArrowRight } from "lucide-react";
import { Link } from "react-router-dom";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ErrorBanner, HealthDot, MiniChart, PageHeader, Spinner, Stat, StatusChip, causeLabel, fmtDuration, pct, timeAgo } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

export default function Overview() {
  const { data: m, error } = usePoll(api.metrics, 3000);
  const { data: sim } = usePoll(api.simState, 3000);
  const { data: incidents } = usePoll(() => api.incidents(), 4000);

  if (!m) return error ? <ErrorBanner error={error} /> : <Spinner />;
  const s = m.incidents;
  const causes = Object.entries(s.root_causes).map(([k, v]) => ({ name: causeLabel(k), value: v })).sort((a, b) => b.value - a.value);
  const bench = m.latest_evaluation?.summary;

  return (
    <div>
      <PageHeader title="Overview" sub="Incident activity, agent performance and live service health." />
      <ErrorBanner error={error} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Total incidents" value={s.total} />
        <Stat label="Active" value={s.active} tone={s.active ? "warn" : undefined} hint={s.awaiting_approval ? `${s.awaiting_approval} awaiting approval` : undefined} />
        <Stat label="Resolved" value={s.resolved} tone="ok" hint={`${s.escalated} escalated · ${s.failed} failed`} />
        <Stat label="Avg resolution" value={fmtDuration(s.avg_resolution_seconds)} hint="alert to verified recovery" />
        <Stat label="Agent success rate" value={pct(s.agent_success_rate)} hint="resolved / finished" />
        <Stat label="Benchmark accuracy" value={bench ? pct(bench.root_cause_accuracy) : "—"}
          hint={bench ? `${m.latest_evaluation!.provider} · ${bench.scenarios} scenarios` : "run one on the Evaluation page"} />
      </div>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-3">
        {sim && Object.values(sim.services).map((svc) => (
          <div key={svc.service} className="panel p-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 font-medium"><HealthDot status={svc.status} />{svc.service}</div>
              <span className="mono text-[11px] text-dim">v{svc.version}</span>
            </div>
            <div className="mt-3 grid grid-cols-3 gap-2 text-[12px]">
              <div><div className="text-dim">5xx</div><div className={svc.error_rate_pct > 5 ? "text-bad" : ""}>{svc.error_rate_pct}%</div></div>
              <div><div className="text-dim">p95</div><div className={svc.p95_latency_ms > 500 ? "text-bad" : ""}>{Math.round(svc.p95_latency_ms)} ms</div></div>
              <div><div className="text-dim">CPU</div><div className={svc.cpu_pct > 85 ? "text-bad" : ""}>{svc.cpu_pct}%</div></div>
            </div>
            <div className="mt-2 h-14"><MiniChart data={svc.series as never} dataKey="error_rate" threshold={5} unit="%" /></div>
          </div>
        ))}
      </div>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="panel xl:col-span-2">
          <div className="panel-h">Recent incidents <Link to="/incidents" className="flex items-center gap-1 text-[12px] font-normal text-muted hover:text-fg">All <ArrowRight className="h-3 w-3" /></Link></div>
          {incidents && incidents.length ? (
            <table className="w-full">
              <tbody>
                {incidents.slice(0, 6).map((i) => (
                  <tr key={i.id} className="hover:bg-panel2/50">
                    <td className="td mono whitespace-nowrap"><Link to={`/incidents/${i.id}`} className="hover:text-accent2">{i.id}</Link></td>
                    <td className="td max-w-[280px] truncate">{i.title}</td>
                    <td className="td text-muted">{causeLabel(i.root_cause)}</td>
                    <td className="td"><StatusChip status={i.status} /></td>
                    <td className="td whitespace-nowrap text-right text-muted">{timeAgo(i.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <div className="p-8 text-center text-muted">No incidents yet. Trigger a failure on the <Link className="text-accent2" to="/simulator">Simulator</Link> page.</div>}
        </div>
        <div className="panel">
          <div className="panel-h">Root causes found</div>
          <div className="h-[230px] p-3">
            {causes.length ? (
              <ResponsiveContainer>
                <BarChart data={causes} layout="vertical" margin={{ left: 10, right: 16 }}>
                  <XAxis type="number" hide allowDecimals={false} />
                  <YAxis type="category" dataKey="name" width={150} tick={{ fill: "#8a91a0", fontSize: 11 }} axisLine={false} tickLine={false} />
                  <Tooltip cursor={{ fill: "#161a21" }} contentStyle={{ background: "#111318", border: "1px solid #2a2f3a", borderRadius: 8 }} />
                  <Bar dataKey="value" radius={[0, 4, 4, 0]} barSize={14}>
                    {causes.map((_, i) => <Cell key={i} fill={i === 0 ? "#8b7cf6" : "#4b4590"} />)}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            ) : <div className="flex h-full items-center justify-center text-muted">No diagnoses yet</div>}
          </div>
        </div>
      </div>

      <div className="panel mt-4">
        <div className="panel-h">Agent activity</div>
        <div className="max-h-[300px] overflow-auto">
          {m.recent_activity.length ? m.recent_activity.map((e) => (
            <div key={e.id} className="flex items-center gap-3 border-b border-line/60 px-4 py-2 text-[12.5px]">
              <span className="w-16 shrink-0 text-dim">{timeAgo(e.created_at)}</span>
              <Link to={`/incidents/${e.incident_id}`} className="mono w-24 shrink-0 text-muted hover:text-accent2">{e.incident_id}</Link>
              <span className="w-36 shrink-0 text-dim">{e.type.replace(/_/g, " ")}</span>
              <span className="truncate">{e.message}</span>
            </div>
          )) : <div className="p-6 text-center text-muted">No activity yet</div>}
        </div>
      </div>
    </div>
  );
}
