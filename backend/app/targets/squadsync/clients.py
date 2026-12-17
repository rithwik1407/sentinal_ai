"""HTTP clients for the real SquadSync deployment: the API on Render, the web app on Vercel, and the
Render and Vercel management APIs. Every call has a timeout; no secret is ever put in a result."""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.targets.squadsync.config import SquadSyncConfig
from app.tools.registry import ToolError, TransientToolError

RENDER_API = "https://api.render.com/v1"
VERCEL_API = "https://api.vercel.com"
USER_AGENT = "Sentinel-SRE/1.0 (+https://github.com/rithwik1407/sentinal_ai)"

ERROR_LINE = re.compile(r"error|failed|exception|unhandled|refused|timed? ?out|ECONN|ENOTFOUND|EAI_AGAIN|"
                        r"crash|fatal|killed|out of memory|Missing required|Cannot find module|401|403|429|5\d\d",
                        re.IGNORECASE)
_NOISE = re.compile(r"\b[0-9a-f]{8,}\b|\b\d+\b", re.IGNORECASE)


def signature(message: str) -> str:
    """Group similar log lines: ids and numbers become '#'."""
    return _NOISE.sub("#", message.strip())[:120]


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _minutes_since(value: Any, now: float) -> float | None:
    """Minutes since an ISO timestamp or epoch milliseconds."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, int | float):
            ts = float(value) / (1000 if value > 1e11 else 1)
        else:
            ts = datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None
    return round(max(0.0, now - ts) / 60, 1)


class SquadSyncClients:
    def __init__(self, cfg: SquadSyncConfig, transport: httpx.BaseTransport | None = None,
                 now: Callable[[], float] = time.time) -> None:
        self.cfg = cfg
        self.transport = transport
        self.now = now
        self._owner_id: str | None = None

    # ------------------------------------------------------------------ plumbing
    def _client(self, timeout: float) -> httpx.Client:
        return httpx.Client(timeout=httpx.Timeout(timeout, connect=min(timeout, 15.0)), transport=self.transport,
                            headers={"user-agent": USER_AGENT}, follow_redirects=True)

    def _timed_get(self, url: str, timeout: float, headers: dict[str, str] | None = None) -> dict[str, Any]:
        """GET that never raises: returns status, latency and body (or the network error)."""
        start = time.monotonic()
        try:
            with self._client(timeout) as c:
                r = c.get(url, headers=headers)
            ms = round((time.monotonic() - start) * 1000)
            return {"ok": r.status_code < 400, "status_code": r.status_code, "latency_ms": ms, "response": r}
        except httpx.TimeoutException:
            ms = round((time.monotonic() - start) * 1000)
            return {"ok": False, "status_code": None, "latency_ms": ms, "error": f"no answer within {timeout:.0f}s"}
        except httpx.HTTPError as exc:
            ms = round((time.monotonic() - start) * 1000)
            return {"ok": False, "status_code": None, "latency_ms": ms, "error": f"{type(exc).__name__}: {exc}"[:200]}

    # ------------------------------------------------------------------ SquadSync API
    def api_health(self, timeout: float | None = None) -> dict[str, Any]:
        """GET /api/health. A slow first answer after a long wait means the free instance was asleep."""
        timeout = timeout or self.cfg.cold_start_timeout
        r = self._timed_get(f"{self.cfg.api_url}/api/health", timeout)
        out: dict[str, Any] = {"service": "squadsync-api", "url": self.cfg.api_url, "reachable": r["status_code"] is not None,
                               "status_code": r["status_code"], "latency_ms": r["latency_ms"], "db": None,
                               "error": r.get("error")}
        resp = r.get("response")
        if resp is not None:
            try:
                body = resp.json()
                out["db"] = body.get("db")
            except ValueError:
                out["error"] = f"unexpected answer (HTTP {resp.status_code}, not JSON)"
            if resp.status_code >= 400 and not out["error"]:
                out["error"] = f"HTTP {resp.status_code}"
        out["cold_start"] = bool(out["reachable"] and r["latency_ms"] >= 8000)
        out["slow"] = bool(out["reachable"] and not out["cold_start"] and r["latency_ms"] >= self.cfg.slow_ms)
        out["healthy"] = bool(r["ok"] and out["db"] == "up")
        return out

    def api_ping(self, timeout: float) -> dict[str, Any]:
        r = self._timed_get(f"{self.cfg.api_url}/api/ping", timeout)
        r.pop("response", None)
        return r

    def _ops(self, method: str, path: str, timeout: float = 20.0) -> dict[str, Any]:
        if not self.cfg.ops_key:
            raise ToolError("SQUADSYNC_OPS_KEY is not set in backend/.env")
        try:
            with self._client(timeout) as c:
                r = c.request(method, f"{self.cfg.api_url}/api/ops{path}", headers={"x-ops-key": self.cfg.ops_key})
        except httpx.TimeoutException as exc:
            raise TransientToolError(f"SquadSync ops {path} did not answer within {timeout:.0f}s") from exc
        except httpx.HTTPError as exc:
            raise TransientToolError(f"could not reach SquadSync: {type(exc).__name__}") from exc
        if r.status_code == 404:
            raise ToolError("SquadSync has no /api/ops endpoints yet: merge the 'sentinel-ops' pull request on squad_alert")
        if r.status_code == 401:
            raise ToolError("SQUADSYNC_OPS_KEY does not match CRON_SECRET on Render")
        if r.status_code == 503:
            raise ToolError("CRON_SECRET is not set on Render, so the ops endpoints are off")
        if r.status_code >= 500:
            raise TransientToolError(f"SquadSync ops {path} answered HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError as exc:
            raise ToolError(f"SquadSync ops {path} returned HTTP {r.status_code} without JSON") from exc

    def ops_health(self) -> dict[str, Any]:
        body = self._ops("GET", "/health")
        body["service"] = "squadsync-api"
        body["healthy"] = bool(body.get("healthy", body.get("ok")))
        return body

    def ops_retry_failed(self) -> dict[str, Any]:
        return self._ops("POST", "/retry-failed", timeout=40)

    def ops_telegram_webhook(self) -> dict[str, Any]:
        return self._ops("POST", "/telegram-webhook", timeout=40)

    # ------------------------------------------------------------------ web app (Vercel)
    def web_check(self) -> dict[str, Any]:
        if not self.cfg.web_url:
            raise ToolError("SQUADSYNC_WEB_URL is not set in backend/.env")
        page = self._timed_get(self.cfg.web_url + "/", 20)
        resp = page.get("response")
        has_app = bool(resp is not None and resp.status_code == 200 and 'id="root"' in resp.text)
        proxy = self._timed_get(self.cfg.web_url + "/api/ping", 45)
        presp = proxy.get("response")
        proxy_ok = bool(presp is not None and presp.status_code == 200 and "pong" in presp.text)
        return {
            "service": "squadsync-web", "url": self.cfg.web_url,
            "site": {"ok": has_app, "status_code": page["status_code"], "latency_ms": page["latency_ms"],
                     "error": page.get("error") or (None if has_app else "page did not contain the app")},
            "api_proxy": {"ok": proxy_ok, "status_code": proxy["status_code"], "latency_ms": proxy["latency_ms"],
                          "error": proxy.get("error") or (None if proxy_ok else "Vercel /api/ping did not return pong")},
            "healthy": has_app and proxy_ok,
        }

    # ------------------------------------------------------------------ Render
    def _render(self, method: str, path: str, *, params: Any = None, json: Any = None, timeout: float = 20) -> Any:
        if not self.cfg.has_render:
            raise ToolError("RENDER_API_KEY and RENDER_SERVICE_ID are not set in backend/.env")
        try:
            with self._client(timeout) as c:
                r = c.request(method, RENDER_API + path, params=params, json=json,
                              headers={"authorization": f"Bearer {self.cfg.render_api_key}", "accept": "application/json"})
        except httpx.TimeoutException as exc:
            raise TransientToolError(f"Render API {path} timed out") from exc
        except httpx.HTTPError as exc:
            raise TransientToolError(f"could not reach the Render API: {type(exc).__name__}") from exc
        if r.status_code in (401, 403):
            raise ToolError("Render refused the API key (check RENDER_API_KEY)")
        if r.status_code == 404:
            raise ToolError("Render could not find that service (check RENDER_SERVICE_ID, it starts with srv-)")
        if r.status_code == 429:
            raise TransientToolError("Render API rate limit reached")
        if r.status_code >= 500:
            raise TransientToolError(f"Render API answered HTTP {r.status_code}")
        if r.status_code >= 400:
            raise ToolError(f"Render API answered HTTP {r.status_code}: {r.text[:200]}")
        if not r.content:
            return {}
        try:
            return r.json()
        except ValueError:
            return {}

    def render_service(self) -> dict[str, Any]:
        s = self._render("GET", f"/services/{self.cfg.render_service_id}")
        self._owner_id = s.get("ownerId") or self._owner_id
        details = s.get("serviceDetails") or {}
        return {"id": s.get("id"), "name": s.get("name"), "suspended": s.get("suspended") == "suspended",
                "url": details.get("url"), "plan": details.get("plan"), "region": details.get("region"),
                "auto_deploy": s.get("autoDeploy")}

    def render_deploys(self, limit: int = 6) -> list[dict[str, Any]]:
        rows = self._render("GET", f"/services/{self.cfg.render_service_id}/deploys", params={"limit": limit})
        out = []
        now = self.now()
        for row in rows or []:
            d = row.get("deploy", row) if isinstance(row, dict) else {}
            commit = d.get("commit") or {}
            out.append({"id": d.get("id"), "status": d.get("status"), "trigger": d.get("trigger"),
                        "commit": (commit.get("id") or "")[:7], "message": (commit.get("message") or "").split("\n")[0][:100],
                        "created_minutes_ago": _minutes_since(d.get("createdAt"), now),
                        "finished_minutes_ago": _minutes_since(d.get("finishedAt"), now)})
        return out

    def _owner(self) -> str:
        if not self._owner_id:
            self.render_service()
        if not self._owner_id:
            raise ToolError("Render did not return the workspace id for this service")
        return self._owner_id

    def render_logs(self, minutes: int = 30, errors_only: bool = True, contains: str | None = None,
                    limit: int = 100) -> dict[str, Any]:
        end = datetime.now(UTC)
        params: list[tuple[str, Any]] = [("ownerId", self._owner()), ("resource", self.cfg.render_service_id),
                                         ("startTime", _iso(end - timedelta(minutes=minutes))), ("endTime", _iso(end)),
                                         ("direction", "backward"), ("limit", limit)]
        if contains:
            params.append(("text", f"*{contains}*"))
        body = self._render("GET", "/logs", params=params, timeout=30)
        logs = body.get("logs", []) if isinstance(body, dict) else []
        lines = []
        for e in logs:
            labels = {lb.get("name"): lb.get("value") for lb in e.get("labels", []) if isinstance(lb, dict)}
            msg = str(e.get("message", "")).strip()
            if not msg:
                continue
            level = (labels.get("level") or "").lower()
            is_error = level in ("error", "fatal") or bool(ERROR_LINE.search(msg))
            if errors_only and not is_error:
                continue
            lines.append({"at": e.get("timestamp"), "level": level or ("error" if is_error else "info"),
                          "type": labels.get("type"), "message": msg[:300]})
        lines.reverse()  # oldest first
        counts = Counter(signature(x["message"]) for x in lines)
        return {"service": "squadsync-api", "minutes": minutes, "errors_only": errors_only, "matched": len(lines),
                "top_signatures": [{"signature": s, "count": n} for s, n in counts.most_common(5)],
                "lines": lines[-15:], "has_more": bool(body.get("hasMore")) if isinstance(body, dict) else False}

    def render_metrics(self, minutes: int = 30) -> dict[str, Any]:
        end = datetime.now(UTC)
        params = {"resource": self.cfg.render_service_id, "startTime": _iso(end - timedelta(minutes=minutes)),
                  "endTime": _iso(end), "resolutionSeconds": 60}
        out: dict[str, Any] = {"service": "squadsync-api", "minutes": minutes}
        for name in ("cpu", "memory"):
            try:
                series = self._render("GET", f"/metrics/{name}", params=params)
            except (ToolError, TransientToolError) as exc:
                out[name] = {"available": False, "error": str(exc)}
                continue
            values = [float(v.get("value", 0)) for s in (series or []) for v in s.get("values", [])
                      if isinstance(v, dict) and v.get("value") is not None]
            if not values:
                out[name] = {"available": False, "error": "no data points"}
                continue
            scale = 1 / (1024 * 1024) if name == "memory" else 1
            out[name] = {"available": True, "current": round(values[-1] * scale, 2), "max": round(max(values) * scale, 2),
                         "unit": "MB" if name == "memory" else "cpu"}
        return out

    def render_restart(self) -> dict[str, Any]:
        self._render("POST", f"/services/{self.cfg.render_service_id}/restart", timeout=30)
        return {"service": "squadsync-api", "action": "restart", "requested": True}

    def render_rollback(self) -> dict[str, Any]:
        deploys = self.render_deploys(limit=10)
        live_idx = next((i for i, d in enumerate(deploys) if d["status"] == "live"), None)
        start = (live_idx + 1) if live_idx is not None else 0
        target = next((d for d in deploys[start:] if d["status"] == "deactivated"), None)
        if target is None:
            raise ToolError("no earlier successful deploy to roll back to")
        self._render("POST", f"/services/{self.cfg.render_service_id}/rollback", json={"deployId": target["id"]}, timeout=30)
        current = deploys[live_idx] if live_idx is not None else None
        return {"service": "squadsync-api", "action": "rollback", "to_deploy": target["id"], "to_commit": target["commit"],
                "to_message": target["message"], "from_commit": current["commit"] if current else None}

    def render_redeploy(self) -> dict[str, Any]:
        d = self._render("POST", f"/services/{self.cfg.render_service_id}/deploys", json={"clearCache": "clear"}, timeout=30)
        return {"service": "squadsync-api", "action": "redeploy", "deploy_id": (d or {}).get("id"), "clear_cache": True}

    # ------------------------------------------------------------------ Vercel
    def _vercel(self, method: str, path: str, params: dict[str, Any] | None = None) -> Any:
        if not self.cfg.has_vercel:
            raise ToolError("VERCEL_TOKEN and VERCEL_PROJECT_ID are not set in backend/.env")
        params = dict(params or {})
        if self.cfg.vercel_team_id:
            params["teamId"] = self.cfg.vercel_team_id
        try:
            with self._client(20) as c:
                r = c.request(method, VERCEL_API + path, params=params, json={} if method == "POST" else None,
                              headers={"authorization": f"Bearer {self.cfg.vercel_token}"})
        except httpx.TimeoutException as exc:
            raise TransientToolError(f"Vercel API {path} timed out") from exc
        except httpx.HTTPError as exc:
            raise TransientToolError(f"could not reach the Vercel API: {type(exc).__name__}") from exc
        if r.status_code in (401, 403):
            raise ToolError("Vercel refused the token (check VERCEL_TOKEN, and VERCEL_TEAM_ID for team projects)")
        if r.status_code == 402:
            raise ToolError("Vercel's Hobby plan only allows rolling back from the dashboard to the previous deployment")
        if r.status_code == 404:
            raise ToolError("Vercel could not find the project or deployment (check VERCEL_PROJECT_ID)")
        if r.status_code >= 500 or r.status_code == 429:
            raise TransientToolError(f"Vercel API answered HTTP {r.status_code}")
        if r.status_code >= 400:
            raise ToolError(f"Vercel API answered HTTP {r.status_code}: {r.text[:200]}")
        try:
            return r.json() if r.content else {}
        except ValueError:
            return {}

    def vercel_deployments(self, limit: int = 6) -> list[dict[str, Any]]:
        body = self._vercel("GET", "/v6/deployments", {"projectId": self.cfg.vercel_project_id,
                                                        "target": "production", "limit": limit})
        now = self.now()
        out = []
        for d in (body or {}).get("deployments", []):
            meta = d.get("meta") or {}
            out.append({"id": d.get("uid") or d.get("id"), "state": d.get("state") or d.get("readyState"),
                        "url": d.get("url"), "created_minutes_ago": _minutes_since(d.get("created") or d.get("createdAt"), now),
                        "commit": (meta.get("githubCommitSha") or "")[:7],
                        "message": (meta.get("githubCommitMessage") or "").split("\n")[0][:100]})
        return out

    def vercel_rollback(self) -> dict[str, Any]:
        deploys = self.vercel_deployments(limit=10)
        ready = [d for d in deploys if d["state"] == "READY"]
        if len(ready) < 2:
            raise ToolError("no earlier ready production deployment to roll back to")
        current, target = ready[0], ready[1]
        self._vercel("POST", f"/v1/projects/{self.cfg.vercel_project_id}/rollback/{target['id']}",
                     {"description": "Sentinel: live deployment failed health checks"})
        return {"service": "squadsync-web", "action": "rollback", "to_deployment": target["id"],
                "to_commit": target["commit"], "to_message": target["message"], "from_commit": current["commit"]}
