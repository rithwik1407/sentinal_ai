import { Lock } from "lucide-react";
import { Chip, Collapsible, ErrorBanner, Json, PageHeader, RiskChip, Spinner } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

export default function Tools() {
  const { data, error } = usePoll(api.tools, 5000);
  if (!data) return error ? <ErrorBanner error={error} /> : <Spinner />;
  const groups = ["investigation", "remediation", "reporting"];

  return (
    <div>
      <PageHeader title="Tool registry" sub="Every action the agent can take. The model only sees these tools; the executor enforces each field." />
      <ErrorBanner error={error} />
      {groups.map((g) => (
        <div key={g} className="mb-5">
          <h2 className="mb-2 font-medium capitalize">{g} tools</h2>
          <div className="panel overflow-hidden">
            <table className="w-full">
              <thead><tr>{["Tool", "Permission", "Risk", "Timeout", "Status", "Calls", "Success", "Avg time"].map((h) => <th key={h} className="th">{h}</th>)}</tr></thead>
              <tbody>
                {data.filter((t) => t.category === g).map((t) => {
                  const rate = t.stats.calls ? t.stats.success / t.stats.calls : null;
                  return (
                    <tr key={t.name} className="align-top">
                      <td className="td max-w-[460px]">
                        <Collapsible head={<span className="mono font-medium">{t.name}</span>}>
                          <p className="mb-2 text-muted">{t.description}</p>
                          <Json value={t.input_schema.properties ?? {}} max={220} />
                        </Collapsible>
                        <div className="mt-1 pl-5 text-[12px] text-dim">{t.description}</div>
                      </td>
                      <td className="td"><Chip tone={t.permission === "write" ? "amber" : "gray"}>{t.permission}</Chip></td>
                      <td className="td"><div className="flex items-center gap-1.5"><RiskChip r={t.risk} />{t.requires_approval && <span title="Requires human approval"><Lock className="h-3.5 w-3.5 text-warn" /></span>}</div></td>
                      <td className="td mono">{t.timeout_seconds}s</td>
                      <td className="td"><Chip tone={t.enabled ? "green" : "red"}>{t.enabled ? "enabled" : "disabled"}</Chip></td>
                      <td className="td mono">{t.stats.calls}{t.stats.blocked ? <span className="text-warn"> (+{t.stats.blocked} blocked)</span> : ""}</td>
                      <td className="td mono">{rate === null ? "—" : <span className={rate < 0.9 ? "text-warn" : "text-ok"}>{Math.round(rate * 100)}%</span>}{t.stats.failure ? <span className="text-bad"> · {t.stats.failure} failed</span> : ""}</td>
                      <td className="td mono">{t.stats.calls ? `${t.stats.avg_duration_ms.toFixed(1)} ms` : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  );
}
