"""Watches the live SquadSync deployment and turns real problems into alerts.

Every check interval (default 60 s) it pings the API and loads the web app; every deep interval
(default 5 min) it also reads /api/ops/health and the Render and Vercel deploy status. The ping
also keeps Render's free instance awake. A sleeping instance that wakes on the second try is not
an incident; it is shown on the dashboard instead.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from app.incidents.detection import Alert
from app.targets.squadsync.causes import API, WEB
from app.targets.squadsync.clients import SquadSyncClients
from app.tools.registry import ToolError, TransientToolError

log = logging.getLogger("sentinel.squadsync")

SLOW_IN_A_ROW = 3
COOLDOWN_SECONDS = 15 * 60


class SquadSyncMonitor:
    def __init__(self, clients: SquadSyncClients, now: Callable[[], float] = time.time) -> None:
        self.clients = clients
        self.cfg = clients.cfg
        self.now = now
        self._lock = threading.Lock()
        self._last_deep = 0.0
        self._slow_count = 0
        self._recent: dict[str, float] = {}       # alert signature -> when it last opened an incident
        self._seen_failed_deploys: set[str] = set()
        self.snapshot: dict[str, Any] = {"checked_at": None, "components": {}}

    # --------------------------------------------------------------- checks
    def _check_api(self) -> dict[str, Any]:
        quick = self.clients.api_health(timeout=15)
        if quick["healthy"] or quick["reachable"]:
            return quick
        # No answer in 15 s: Render's free instance may be asleep. Give it the full cold-start time once.
        slow = self.clients.api_health()
        slow["first_try_error"] = quick.get("error")
        if slow["reachable"]:
            slow["cold_start"] = True
            slow["slow"] = False
        return slow

    def evaluate(self, force_deep: bool = False) -> list[Alert]:
        with self._lock:
            return self._evaluate(force_deep)

    def _evaluate(self, force_deep: bool) -> list[Alert]:
        now = self.now()
        alerts: list[Alert] = []
        comps: dict[str, Any] = {}

        api = self._check_api()
        comps["api"] = {"ok": api["healthy"], "latency_ms": api["latency_ms"], "db": api.get("db"),
                        "cold_start": api.get("cold_start"), "error": api.get("error")}
        if not api["reachable"] or (api.get("status_code") or 0) >= 500:
            alerts.append(Alert(API, "SquadSync API is down",
                                f"The API did not answer /api/health ({api.get('error') or 'HTTP ' + str(api.get('status_code'))}), "
                                "even after waiting for a cold start.", "SEV-1",
                                {"signature": "api_down", **_slim(api)}))
        elif api.get("db") == "down":
            alerts.append(Alert(API, "SquadSync API: MongoDB disconnected",
                                "/api/health answers but reports db: down, so logins and matches fail.", "SEV-1",
                                {"signature": "db_down", **_slim(api)}))
        elif api.get("slow"):
            self._slow_count += 1
            if self._slow_count >= SLOW_IN_A_ROW:
                alerts.append(Alert(API, "SquadSync API is slow",
                                    f"/api/health took over {self.cfg.slow_ms:.0f} ms {self._slow_count} checks in a row.",
                                    "SEV-3", {"signature": "slow_api", **_slim(api)}))
        else:
            self._slow_count = 0

        if self.cfg.has_web:
            try:
                web = self.clients.web_check()
                comps["web"] = {"ok": web["healthy"], "site": web["site"], "api_proxy": web["api_proxy"]}
                if not web["site"]["ok"]:
                    alerts.append(Alert(WEB, "SquadSync web app is down",
                                        f"The web app failed to load: {web['site'].get('error') or web['site'].get('status_code')}.",
                                        "SEV-1", {"signature": "web_down"}))
                elif not web["api_proxy"]["ok"] and api["healthy"]:
                    alerts.append(Alert(WEB, "SquadSync web app cannot reach the API",
                                        "Vercel's /api proxy fails while the API answers directly.", "SEV-2",
                                        {"signature": "proxy_broken"}))
            except Exception as exc:  # never let one check stop the others
                comps["web"] = {"ok": False, "error": str(exc)}

        deep_due = force_deep or now - self._last_deep >= self.cfg.deep_check_interval
        if deep_due and api["reachable"]:
            self._last_deep = now
            alerts += self._deep_checks(comps)
        elif "ops" in self.snapshot.get("components", {}):
            comps["ops"] = self.snapshot["components"]["ops"]
            for k in ("render", "vercel"):
                if k in self.snapshot["components"]:
                    comps[k] = self.snapshot["components"][k]

        self.snapshot = {"checked_at": now, "components": comps,
                         "open_alerts": [{"service": a.service, "title": a.title, "severity": a.severity} for a in alerts]}
        return alerts

    def _deep_checks(self, comps: dict[str, Any]) -> list[Alert]:
        alerts: list[Alert] = []
        if self.cfg.has_ops:
            try:
                ops = self.clients.ops_health()
                comps["ops"] = {"ok": ops["healthy"], "problems": ops.get("problems", []), "queue": ops.get("queue"),
                                "redis": ops.get("redis"), "worker": ops.get("worker"), "telegram": ops.get("telegram"),
                                "version": ops.get("version"), "memory_mb": ops.get("memoryMb")}
                problems = [p for p in ops.get("problems", []) if p.get("code") != "db_down"]  # db_down is alerted above
                critical = [p for p in problems if p.get("severity") == "critical"]
                if problems:
                    head = (critical or problems)[0]
                    alerts.append(Alert(API, f"SquadSync: {head.get('message', head.get('code'))}"[:180],
                                        "Ops check problems: " + "; ".join(p.get("message", "") for p in problems) + ".",
                                        "SEV-1" if critical else "SEV-2",
                                        {"signature": "ops:" + ",".join(sorted(p.get("code", "") for p in problems))}))
            except (ToolError, TransientToolError) as exc:
                comps["ops"] = {"ok": False, "error": str(exc)}
        if self.cfg.has_render:
            try:
                svc = self.clients.render_service()
                deploys = self.clients.render_deploys(limit=3)
                comps["render"] = {"ok": not svc["suspended"], "suspended": svc["suspended"], "plan": svc["plan"],
                                   "latest_deploy": deploys[0] if deploys else None}
                if svc["suspended"]:
                    alerts.append(Alert(API, "SquadSync API is suspended on Render",
                                        "Render reports the service as suspended.", "SEV-1", {"signature": "suspended"}))
                d = deploys[0] if deploys else None
                if d and d["status"] in ("build_failed", "update_failed", "pre_deploy_failed") \
                        and d["id"] not in self._seen_failed_deploys and _age(d.get("created_minutes_ago")) <= 180:
                    self._seen_failed_deploys.add(d["id"])
                    alerts.append(Alert(API, f"SquadSync deploy {d['commit']} failed ({d['status']})",
                                        f"Render deploy of '{d['message']}' ended with {d['status']}.", "SEV-2",
                                        {"signature": f"deploy:{d['id']}"}))
            except (ToolError, TransientToolError) as exc:
                comps["render"] = {"ok": False, "error": str(exc)}
        if self.cfg.has_vercel:
            try:
                ds = self.clients.vercel_deployments(limit=3)
                comps["vercel"] = {"ok": not ds or ds[0]["state"] != "ERROR", "latest": ds[0] if ds else None}
                if ds and ds[0]["state"] == "ERROR" and ds[0]["id"] not in self._seen_failed_deploys \
                        and _age(ds[0].get("created_minutes_ago")) <= 180:
                    self._seen_failed_deploys.add(ds[0]["id"])
                    alerts.append(Alert(WEB, f"SquadSync web deployment {ds[0]['commit']} failed",
                                        f"Vercel deployment of '{ds[0]['message']}' is in ERROR.", "SEV-3",
                                        {"signature": f"vdeploy:{ds[0]['id']}"}))
            except (ToolError, TransientToolError) as exc:
                comps["vercel"] = {"ok": False, "error": str(exc)}
        return alerts

    # --------------------------------------------------------------- dedupe
    def should_open(self, alert: Alert) -> bool:
        """Skip an alert that opened an incident recently (avoids a new incident every minute while
        a person fixes something Sentinel escalated)."""
        sig = f"{alert.service}:{alert.signals.get('signature', alert.title)}"
        now = self.now()
        last = self._recent.get(sig)
        if last is not None and now - last < COOLDOWN_SECONDS:
            return False
        self._recent[sig] = now
        return True


def _slim(api: dict[str, Any]) -> dict[str, Any]:
    return {k: api.get(k) for k in ("status_code", "latency_ms", "db", "error")}


def _age(minutes: float | None) -> float:
    """Age in minutes; unknown counts as very old."""
    return 999.0 if minutes is None else minutes
