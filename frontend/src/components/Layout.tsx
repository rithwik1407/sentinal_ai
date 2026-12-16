import { Activity, FlaskConical, Gauge, LayoutDashboard, ListChecks, Radio, Settings, ShieldCheck, Siren, Wrench } from "lucide-react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";

const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/incidents", label: "Incidents", icon: Siren, badge: "incidents" as const },
  { to: "/live", label: "Live execution", icon: Radio },
  { to: "/approvals", label: "Approvals", icon: ShieldCheck, badge: "approvals" as const },
  { to: "/tools", label: "Tool registry", icon: Wrench },
  { to: "/simulator", label: "Simulator", icon: Activity },
  { to: "/evaluation", label: "Evaluation", icon: FlaskConical },
  { to: "/settings", label: "Settings", icon: Settings },
];

export default function Layout() {
  const { data: m } = usePoll(api.metrics, 4000);
  const { pathname } = useLocation();
  const unhealthy = m ? Object.values(m.services).filter((s) => s.status !== "healthy") : [];
  const crumbs = pathname.split("/").filter(Boolean);

  return (
    <div className="flex h-full">
      <aside className="flex w-[216px] shrink-0 flex-col border-r border-line bg-[#0d0f13] px-3 py-4">
        <div className="mb-5 flex items-center gap-2.5 px-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-accent text-[15px] font-bold text-bg">S</div>
          <div className="text-[15px] font-semibold">Sentinel</div>
        </div>
        <nav className="flex flex-col gap-0.5">
          {NAV.map(({ to, label, icon: Icon, end, badge }) => {
            const count = badge === "incidents" ? m?.incidents.active : badge === "approvals" ? m?.incidents.awaiting_approval : 0;
            return (
              <NavLink key={to} to={to} end={end}
                className={({ isActive }) => `flex items-center gap-2.5 rounded-lg px-2.5 py-2 transition-colors ${isActive ? "bg-panel2 text-fg" : "text-muted hover:bg-panel hover:text-fg"}`}>
                <Icon className="h-4 w-4" />
                <span className="flex-1">{label}</span>
                {!!count && <span className="rounded-full bg-bad px-1.5 text-[10.5px] font-bold text-bg">{count}</span>}
              </NavLink>
            );
          })}
        </nav>
        <div className="mt-auto space-y-1 px-2 text-[11px] text-dim">
          <div className="flex items-center gap-1.5"><Gauge className="h-3.5 w-3.5" /> Planner: <span className="text-muted">{m?.provider ?? "…"}</span></div>
          <div className="flex items-center gap-1.5"><ListChecks className="h-3.5 w-3.5" /> Simulation mode</div>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-[52px] shrink-0 items-center gap-3 border-b border-line px-6">
          <div className="text-muted">
            Sentinel{crumbs.map((c, i) => (
              <span key={i}> / <span className={i === crumbs.length - 1 ? "text-fg" : ""}>{decodeURIComponent(c)}</span></span>
            ))}
          </div>
          <div className="flex-1" />
          {m && (unhealthy.length ? (
            <span className="flex items-center gap-1.5 rounded-full border border-bad/30 px-2.5 py-1 text-[11.5px] text-bad">
              <span className="h-1.5 w-1.5 rounded-full bg-bad" />{unhealthy.map((s) => s.service).join(", ")} {unhealthy.length > 1 ? "unhealthy" : unhealthy[0].status}
            </span>
          ) : (
            <span className="flex items-center gap-1.5 rounded-full border border-line2 px-2.5 py-1 text-[11.5px] text-muted">
              <span className="h-1.5 w-1.5 rounded-full bg-ok" />All services healthy
            </span>
          ))}
        </header>
        <main className="min-h-0 flex-1 overflow-auto px-6 py-5">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
