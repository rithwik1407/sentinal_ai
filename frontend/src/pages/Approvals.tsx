import { Link } from "react-router-dom";
import { ApprovalCard } from "../components/incident";
import { Chip, Empty, ErrorBanner, PageHeader, RiskChip, Spinner, timeAgo } from "../components/ui";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

export default function Approvals() {
  const { data, error, refresh } = usePoll(() => api.approvals(), 2500);
  if (!data) return error ? <ErrorBanner error={error} /> : <Spinner />;
  const pending = data.filter((a) => a.status === "pending");
  const history = data.filter((a) => a.status !== "pending");

  return (
    <div>
      <PageHeader title="Approvals" sub="Sensitive actions pause the agent until a human decides. Permission checks run in code; the model cannot skip them." />
      <ErrorBanner error={error} />
      <h2 className="mb-2 font-medium">Pending <span className="text-muted">({pending.length})</span></h2>
      <div className="mb-6 space-y-3">
        {pending.length ? pending.map((a) => <ApprovalCard key={a.id} a={a} onDone={refresh} />)
          : <div className="panel"><Empty>Nothing waiting for approval.</Empty></div>}
      </div>
      <h2 className="mb-2 font-medium">History</h2>
      <div className="panel overflow-hidden">
        {history.length ? (
          <table className="w-full">
            <thead><tr>{["Approval", "Incident", "Action", "Risk", "Decision", "By", "Note", "When"].map((h) => <th key={h} className="th">{h}</th>)}</tr></thead>
            <tbody>
              {history.map((a) => (
                <tr key={a.id}>
                  <td className="td mono">{a.id}</td>
                  <td className="td mono"><Link className="hover:text-accent2" to={`/incidents/${a.incident_id}`}>{a.incident_id}</Link></td>
                  <td className="td mono">{a.tool}({String(a.args.service ?? "")})</td>
                  <td className="td"><RiskChip r={a.risk} /></td>
                  <td className="td"><Chip tone={a.status === "approved" ? "green" : "red"}>{a.status}</Chip></td>
                  <td className="td">{a.decided_by}</td>
                  <td className="td max-w-[220px] truncate text-muted">{a.decision_note ?? "—"}</td>
                  <td className="td text-muted">{timeAgo(a.decided_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <Empty>No decisions yet.</Empty>}
      </div>
    </div>
  );
}
