import { Activity, FlaskConical, LayoutDashboard, Menu, Radio, Settings, ShieldCheck, Siren, Wrench, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { usePoll } from "../hooks/usePoll";
import { api } from "../services/api";
import { HealthDot } from "./ui";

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
const TITLES: Record<string, string> = {
  "": "Overview", incidents: "Incidents", live: "Live execution", approvals: "Approvals", tools: "Tool registry",
  simulator: "Simulator", evaluation: "Evaluation", settings: "Settings",
};

export default function Layout() {
  const { data: m } = usePoll(api.metrics, 4000);
  const { data: settings } = usePoll(api.settings, 15000);
  const live = !!m?.target && m.target !== "simulator";
  const { data: target } = usePoll(() => (live ? api.target() : Promise.resolve(null)), 15000, [live]);
  const problems = target ? Object.entries(target.components ?? {}).filter(([, c]) => !c.ok) : [];
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const parts = pathname.split("/").filter(Boolean);
  const unhealthy = m ? Object.values(m.services).filter((s) => s.status !== "healthy") : [];

  // On navigation: close the mobile menu, update the tab title and move focus to the new page.
  useEffect(() => {
    setOpen(false);
    const page = TITLES[parts[0] ?? ""] ?? "Sentinel";
    document.title = `${parts[1] ? `${decodeURIComponent(parts[1])} · ` : ""}${page} · Sentinel`;
    mainRef.current?.focus({ preventScroll: true });
    mainRef.current?.scrollTo({ top: 0 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathname]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const cfg = settings?.config;
  return (
    <div className="flex h-full">
      <a href="#main" className="sr-only-focusable">Skip to content</a>

      {open && <div className="fixed inset-0 z-40 bg-black/60 animate-fade-in lg:hidden" onClick={() => setOpen(false)} aria-hidden />}
      <aside id="sidebar" aria-label="Sidebar"
        className={`fixed inset-y-0 left-0 z-50 flex w-[220px] shrink-0 flex-col border-r border-line bg-side px-3 py-[18px] transition-transform duration-300 ease-out lg:static lg:translate-x-0 ${open ? "translate-x-0" : "-translate-x-full"}`}>
        <div className="mb-5 flex items-center gap-2.5 px-2">
          <div aria-hidden className="flex h-[26px] w-[26px] items-center justify-center rounded-[7px] bg-accent text-[15px] font-bold text-bg">S</div>
          <Link to="/" className="text-[16px] font-semibold">Sentinel</Link>
          <button type="button" className="ml-auto rounded p-1 text-muted hover:text-fg lg:hidden" onClick={() => setOpen(false)} aria-label="Close menu"><X className="h-4 w-4" /></button>
        </div>
        <nav aria-label="Main" className="flex flex-col gap-0.5">
          {NAV.filter((n) => !(live && n.to === "/simulator")).map(({ to, label, icon: Icon, end, badge }) => {
            const count = badge === "incidents" ? m?.incidents.active : badge === "approvals" ? m?.incidents.awaiting_approval : 0;
            return (
              <NavLink key={to} to={to} end={end}
                className={({ isActive }) => `group flex items-center gap-2.5 rounded-[7px] px-2.5 py-2 transition-colors duration-150 ${isActive ? "bg-[#181b22] text-fg" : "text-muted hover:bg-panel hover:text-fg"}`}>
                {({ isActive }) => (<>
                  <Icon aria-hidden className={`h-4 w-4 transition-colors ${isActive ? "text-accent2" : ""}`} />
                  <span className="flex-1">{label}</span>
                  {!!count && <span className="rounded-full bg-bad px-1.5 text-[10.5px] font-bold text-[#1a0b0b] animate-pop" aria-label={`${count} ${badge === "approvals" ? "waiting for approval" : "active"}`}>{count}</span>}
                </>)}
              </NavLink>
            );
          })}
        </nav>
        <div className="mt-auto px-2.5 text-[11.5px] leading-[1.7] text-dim">
          Mode: {live ? `live · ${target?.label ?? m?.target}` : "simulation"}<br />
          Planner: {m?.provider === "gemini" ? cfg?.gemini_model ?? "gemini" : m?.provider === "rule_based" ? "rule-based playbook" : "…"}<br />
          Max iterations: {cfg?.max_iterations ?? "…"}
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-[52px] shrink-0 items-center gap-3 border-b border-line px-4 sm:px-6">
          <button type="button" className="-ml-1 rounded-md p-1.5 text-muted hover:bg-panel2 hover:text-fg lg:hidden" onClick={() => setOpen(true)}
            aria-label="Open menu" aria-expanded={open} aria-controls="sidebar"><Menu className="h-5 w-5" /></button>
          <nav aria-label="Breadcrumb" className="min-w-0 truncate text-muted">
            <ol className="flex items-center gap-1.5">
              <li><Link to="/" className="hover:text-fg">Sentinel</Link></li>
              {parts.map((p, i) => {
                const last = i === parts.length - 1;
                const href = "/" + parts.slice(0, i + 1).join("/");
                const text = i === 0 ? TITLES[p] ?? p : decodeURIComponent(p);
                return (
                  <li key={href} className="flex items-center gap-1.5"><span aria-hidden>/</span>
                    {last ? <b aria-current="page" className="font-medium text-fg">{text}</b> : <Link to={href} className="hover:text-fg">{text}</Link>}
                  </li>
                );
              })}
            </ol>
          </nav>
          <div className="flex-1" />
          {live && target && (
            <Link to="/" className={`hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11.5px] transition-colors sm:flex ${problems.length ? "border-bad/40 text-bad hover:bg-bad/10" : "border-line2 text-muted hover:text-fg"}`}>
              <HealthDot status={problems.length ? "down" : "healthy"} />
              {problems.length ? `SquadSync: ${problems.map(([k]) => k).join(", ")} failing` : target.checked_at ? "SquadSync healthy" : "SquadSync: first check running"}
            </Link>
          )}
          {m && !live && (
            <Link to="/simulator" className={`hidden items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11.5px] transition-colors sm:flex ${unhealthy.length ? "border-bad/40 text-bad hover:bg-bad/10" : "border-line2 text-muted hover:text-fg"}`}>
              <HealthDot status={unhealthy[0]?.status ?? "healthy"} />
              {unhealthy.length ? `${unhealthy.map((s) => s.service).join(", ")} ${unhealthy.length > 1 ? "unhealthy" : unhealthy[0].status}` : "All services healthy"}
            </Link>
          )}
          <span className="hidden items-center gap-1.5 rounded-full border border-line2 px-2.5 py-1 text-[11.5px] text-muted md:flex">
            <span aria-hidden className={`h-[7px] w-[7px] rounded-full ${live ? "bg-accent" : "bg-ok"}`} />{live ? "Live system" : "Simulation environment"}
          </span>
        </header>
        <main id="main" ref={mainRef} tabIndex={-1} className="min-h-0 flex-1 overflow-auto px-4 py-5 outline-none sm:px-6">
          <div key={pathname} className="animate-fade-in">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}
