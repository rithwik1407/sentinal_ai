import { Lock } from "lucide-react";
import { Chip, Collapsible, ErrorBanner, Json, PageHeader, PageSkeleton, RiskChip } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

const GROUPS: [string, string][] = [
  ["investigation", "Read-only tools the agent uses to collect evidence."],
  ["remediation", "Tools that change the system. Each one needs an approved request."],
  ["reporting", "Builds the final incident report."],
];

export default function Tools() {
  const { data, error } = usePoll(api.tools, 5000);
  if (!data) return error ? <ErrorBanner error={error} /> : <PageSkeleton />;

  return (
    <div>
      <PageHeader title="Tool registry" sub="Every action the agent can take. The model only sees these tools, and the executor enforces every field." />
      <ErrorBanner error={error} />
      {GROUPS.map(([g, desc]) => (
        <section key={g} aria-labelledby={`g-${g}`} className="mb-5">
          <h2 id={`g-${g}`} className="font-medium capitalize">{g} tools</h2>
          <p className="mb-2 text-[12px] text-dim">{desc}</p>
          <div className="panel overflow-x-auto">
            <table className="w-full">
              <caption className="sr-only">{g} tools with permissions and usage</caption>
              <thead><tr>{["Tool", "Permission", "Risk", "Timeout", "Status", "Calls", "Success", "Avg time"].map((h) => <th key={h} scope="col" className="th">{h}</th>)}</tr></thead>
              <tbody>
                {data.filter((t) => t.category === g).map((t) => {
                  const rate = t.stats.calls ? t.stats.success / t.stats.calls : null;
                  return (
                    <tr key={t.name} className="row-hover align-top">
                      <th scope="row" className="td max-w-[460px] text-left font-normal">
                        <Collapsible head={<span className="mono font-medium">{t.name}</span>}>
                          <div className="label mb-1">Input schema</div>
                          <Json value={t.input_schema.properties ?? {}} max={220} label={`Input schema for ${t.name}`} />
                        </Collapsible>
                        <div className="mt-1 pl-5 text-[12px] text-dim">{t.description}</div>
                      </th>
                      <td className="td"><Chip tone={t.permission === "write" ? "amber" : "gray"}>{t.permission}</Chip></td>
                      <td className="td"><div className="flex items-center gap-1.5"><RiskChip r={t.risk} />{t.requires_approval && <Lock aria-label="Requires human approval" className="h-3.5 w-3.5 text-warn" />}</div></td>
                      <td className="td mono">{t.timeout_seconds}s</td>
                      <td className="td">
                        <Chip tone={t.enabled ? "green" : t.unavailable_reason ? "gray" : "red"}>{t.enabled ? "enabled" : t.unavailable_reason ? "not connected" : "disabled"}</Chip>
                        {t.unavailable_reason && <div className="mt-1 max-w-[180px] text-[11px] text-dim">{t.unavailable_reason}</div>}
                      </td>
                      <td className="td mono whitespace-nowrap">{t.stats.calls}{t.stats.blocked ? <span className="text-warn"> (+{t.stats.blocked} blocked)</span> : ""}</td>
                      <td className="td mono whitespace-nowrap">{rate === null ? "—" : <span className={rate < 0.9 ? "text-warn" : "text-ok"}>{Math.round(rate * 100)}%</span>}{t.stats.failure ? <span className="text-bad"> · {t.stats.failure} failed</span> : ""}</td>
                      <td className="td mono whitespace-nowrap">{t.stats.calls ? `${t.stats.avg_duration_ms.toFixed(1)} ms` : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      ))}
    </div>
  );
}
