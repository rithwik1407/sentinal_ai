import { ArrowRight } from "lucide-react";
import { Link } from "react-router-dom";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Chip, Empty, ErrorBanner, HealthDot, MiniChart, PageHeader, PageSkeleton, ScrollRegion, Stat, StatusChip, causeLabel, fmtDuration, timeAgo } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { TargetPanel } from "../components/target";
import { api, type Report } from "../services/api";

export default function Overview() {
  const { data: m, error } = usePoll(api.metrics, 3000);
  const live = !!m?.target && m.target !== "simulator";
  const { data: sim } = usePoll(() => (m && !live ? api.simState() : Promise.resolve(null)), 3000, [live, !!m]);
  const { data: target, refresh: refreshTarget } = usePoll(() => (live ? api.target() : Promise.resolve(null)), 10000, [live]);
  const { data: incidents } = usePoll(() => api.incidents(), 4000);
  const latestDone = incidents?.find((i) => i.status === "resolved" || i.status === "escalated" || i.status === "failed");
  const { data: report } = usePoll<Report | null>(() => (latestDone ? api.report(latestDone.id) : Promise.resolve(null)), 0, [latestDone?.id]);

  if (!m) return error ? <ErrorBanner error={error} /> : <PageSkeleton />;
  const s = m.incidents;
  const causes = Object.entries(s.root_causes).map(([k, v]) => ({ name: causeLabel(k), value: v })).sort((a, b) => b.value - a.value);
  const bench = m.latest_evaluation?.summary;

  return (
    <div>
      <PageHeader title="Overview" sub="Every run is measured, including the failed ones." />
      <ErrorBanner error={error} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Total incidents" numeric={s.total} />
        <Stat label="Active" numeric={s.active} tone={s.active ? "warn" : undefined} hint={s.awaiting_approval ? `${s.awaiting_approval} awaiting approval` : "none open"} />
        <Stat label="Resolved" numeric={s.resolved} tone="ok" hint={`${s.escalated} escalated · ${s.failed} failed`} />
        <Stat label="Avg resolution" value={fmtDuration(s.avg_resolution_seconds)} hint="alert to verified recovery" />
        <Stat label="Agent success rate" numeric={s.agent_success_rate !== null ? s.agent_success_rate * 100 : null} value="—" format={(n) => `${Math.round(n)}%`} hint="resolved / finished" />
        <Stat label="Benchmark accuracy" value="—" numeric={bench ? bench.root_cause_accuracy * 100 : null} format={(n) => `${Math.round(n)}%`}
          hint={bench ? `${m.latest_evaluation!.provider} · ${bench.scenarios} scenarios` : "run one on Evaluation"} />
      </div>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,560px)_1fr]">
        <section aria-labelledby="rep-h" className="panel">
          <div className="panel-h">
            <h2 id="rep-h">Incident report{report ? ` · ${report.incident_id}` : ""}</h2>
            {report && <StatusChip status={report.status} />}
          </div>
          {report ? (
            <dl className="grid grid-cols-[120px_1fr] gap-y-1.5 px-4 py-3 leading-[1.7]">
              <dt className="text-muted">Root cause</dt><dd>{causeLabel(report.root_cause?.cause)}</dd>
              <dt className="text-muted">Evidence</dt><dd className="truncate">{report.root_cause?.evidence.slice(0, 2).join(" · ") || "—"}</dd>
              <dt className="text-muted">Action</dt><dd>{report.actions.length ? report.actions.map((a) => `${a.tool} (${String(a.outcome ?? "").split(":")[0]})`).join(", ") : "none: escalated"}</dd>
              <dt className="text-muted">Verified</dt><dd>{report.verification ? (report.verification.passed ? `yes · ${report.verification.reason}` : `no · ${report.verification.reason}`) : "—"}</dd>
              <dt className="text-muted">Cost</dt><dd>{report.metrics.tool_calls} tool calls · {report.metrics.blocked_calls} blocked · {report.metrics.retries} retr{Number(report.metrics.retries) === 1 ? "y" : "ies"} · {Number(report.metrics.prompt_tokens) + Number(report.metrics.completion_tokens)} tokens</dd>
              <dd className="col-span-2 mt-1"><Link to={`/incidents/${report.incident_id}`} className="inline-flex items-center gap-1 text-accent2 hover:underline">Open incident <ArrowRight aria-hidden className="h-3 w-3" /></Link></dd>
            </dl>
          ) : live ? <Empty>No finished incidents yet. Sentinel opens one as soon as a check finds a real problem.</Empty>
            : <Empty>No finished incidents yet. Trigger one on the <Link className="text-accent2 hover:underline" to="/simulator">Simulator</Link>.</Empty>}
        </section>
        {live ? (target ? <TargetPanel t={target} onChecked={refreshTarget} /> : <section className="panel"><Empty>Loading SquadSync status…</Empty></section>) : (
        <section aria-labelledby="sh-h" className="panel">
          <h2 id="sh-h" className="panel-h">Service health</h2>
          <ul className="px-4 py-1">
            {Object.values(m.services).map((svc) => (
              <li key={svc.service} className="flex items-center justify-between gap-3 border-b border-line/70 py-[9px] last:border-0">
                <span className="flex items-center gap-2"><HealthDot status={svc.status} />{svc.service}<span className="mono text-[11px] text-dim">v{svc.version}</span></span>
                <span className="flex items-center gap-3 text-[12px] text-muted">
                  <span className="hidden sm:inline">5xx {svc.error_rate_pct}% · p95 {Math.round(svc.p95_latency_ms)} ms</span>
                  <Chip tone={svc.status === "healthy" ? "green" : svc.status === "degraded" || svc.status === "restarting" ? "amber" : "red"}>● {svc.status}</Chip>
                </span>
              </li>
            ))}
          </ul>
        </section>
        )}
      </div>

      {sim && !live && (
        <div className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-3">
          {Object.values(sim.services).map((svc) => (
            <section key={svc.service} aria-label={`${svc.service} error rate`} className="panel p-4">
              <div className="flex items-baseline justify-between"><span className="text-muted">{svc.service} · 5xx</span>
                <span className={`text-[18px] font-semibold ${svc.error_rate_pct > 5 ? "text-bad" : "text-ok"}`}>{svc.error_rate_pct}%</span></div>
              <div className="mt-2 h-[70px]"><MiniChart data={svc.series as never} dataKey="error_rate" threshold={5} unit="%" label={`${svc.service} error rate`} /></div>
            </section>
          ))}
        </div>
      )}

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-3">
        <section aria-labelledby="ri-h" className="panel xl:col-span-2">
          <div className="panel-h"><h2 id="ri-h">Recent incidents</h2><Link to="/incidents" className="flex items-center gap-1 text-[12px] font-normal text-muted hover:text-fg">View all<ArrowRight aria-hidden className="h-3 w-3" /></Link></div>
          {incidents && incidents.length ? (
            <div className="overflow-x-auto">
              <table className="w-full">
                <caption className="sr-only">Six most recent incidents</caption>
                <thead className="sr-only"><tr><th scope="col">ID</th><th scope="col">Title</th><th scope="col">Root cause</th><th scope="col">Status</th><th scope="col">Opened</th></tr></thead>
                <tbody>
                  {incidents.slice(0, 6).map((i) => (
                    <tr key={i.id} className="row-hover">
                      <td className="td mono whitespace-nowrap"><Link to={`/incidents/${i.id}`} className="hover:text-accent2">{i.id}</Link></td>
                      <td className="td max-w-[280px] truncate">{i.title}</td>
                      <td className="td text-muted">{causeLabel(i.root_cause)}</td>
                      <td className="td"><StatusChip status={i.status} /></td>
                      <td className="td whitespace-nowrap text-right text-muted">{timeAgo(i.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <Empty>No incidents yet.</Empty>}
        </section>
        <section aria-labelledby="rc-h" className="panel">
          <h2 id="rc-h" className="panel-h">Root causes found</h2>
          <div className="h-[240px] p-3">
            {causes.length ? (
              <div role="img" aria-label={`Root causes: ${causes.map((c) => `${c.name} ${c.value}`).join(", ")}`} className="h-full">
                <ResponsiveContainer>
                  <BarChart data={causes} layout="vertical" margin={{ left: 4, right: 16 }}>
                    <XAxis type="number" hide allowDecimals={false} />
                    <YAxis type="category" dataKey="name" width={170} tick={{ fill: "#a5acb9", fontSize: 11 }} axisLine={false} tickLine={false} />
                    <Tooltip cursor={{ fill: "#161a21" }} contentStyle={{ background: "#111318", border: "1px solid #2a2f3a", borderRadius: 8 }} />
                    <Bar dataKey="value" radius={[0, 4, 4, 0]} barSize={14}>{causes.map((_, i) => <Cell key={i} fill={i === 0 ? "#8b7cf6" : "#4b4590"} />)}</Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            ) : <div className="flex h-full items-center justify-center text-muted">No diagnoses yet</div>}
          </div>
        </section>
      </div>

      <section aria-labelledby="act-h" className="panel mt-4">
        <h2 id="act-h" className="panel-h">Agent activity</h2>
        <ScrollRegion label="Agent activity events" className="max-h-[300px]">
          {m.recent_activity.length ? (
            <ol>{m.recent_activity.map((e) => (
              <li key={e.id} className="flex items-center gap-3 border-b border-line/60 px-4 py-2 text-[12.5px]">
                <span className="w-16 shrink-0 text-dim">{timeAgo(e.created_at)}</span>
                <Link to={`/incidents/${e.incident_id}`} className="mono w-24 shrink-0 text-muted hover:text-accent2">{e.incident_id}</Link>
                <span className="hidden w-36 shrink-0 text-dim sm:block">{e.type.replace(/_/g, " ")}</span>
                <span className="truncate">{e.message}</span>
              </li>
            ))}</ol>
          ) : <Empty>No activity yet.</Empty>}
        </ScrollRegion>
      </section>
    </div>
  );
}
