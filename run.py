#!/usr/bin/env python3
"""Sentinel launcher: one command to install, build and run everything. No Docker needed.

    python run.py              # first run installs everything, then serves dashboard + API on http://localhost:8000
    python run.py dev          # hot reload: API on :8000 and dashboard dev server on :5173
    python run.py setup        # install / update Python and Node dependencies only
    python run.py build        # rebuild the dashboard
    python run.py test         # backend tests + dashboard type-check and build
    python run.py demo         # drive a few incidents through the running server
    python run.py eval         # run the 20-scenario benchmark (add --provider gemini)
    python run.py doctor       # check Python, Node, ports and configuration

Works on Windows, macOS and Linux with Python 3.12+ and Node.js 20+. Uses only the standard library.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
VENV = BACKEND / ".venv"
IS_WINDOWS = os.name == "nt"
MIN_PYTHON = (3, 12)
MIN_NODE = 20
REACH_TIMEOUT = 15   # seconds to reach Google's API (doctor)
MODEL_TIMEOUT = 45   # seconds for one tiny model answer (doctor)


# ------------------------------------------------------------------ output
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")  # never crash on ✓ in an old Windows console
if IS_WINDOWS:
    os.system("")  # turns on ANSI colours in the Windows console

def _supports_color() -> bool:
    return sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def _unicode_ok() -> bool:
    try:
        "✓›✗·…".encode(sys.stdout.encoding or "ascii")
        return True
    except (UnicodeEncodeError, LookupError):
        return False


UNICODE = _unicode_ok()


def say(msg: str, kind: str = "info") -> None:
    colors = {"info": "35", "ok": "32", "warn": "33", "err": "31"}
    marks = {"info": "›", "ok": "✓", "warn": "!", "err": "✗"} if UNICODE else {"info": ">", "ok": "+", "warn": "!", "err": "x"}
    mark = marks[kind]
    if not UNICODE:
        msg = msg.replace("·", "-").replace("…", "...").replace("→", "->")
    if _supports_color():
        print(f"\033[{colors[kind]}m{mark}\033[0m {msg}", flush=True)
    else:
        print(f"{mark} {msg}", flush=True)


def fail(msg: str) -> None:
    say(msg, "err")
    sys.exit(1)


# ------------------------------------------------------------------ helpers
def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def npm() -> str | None:
    return shutil.which("npm")  # resolves npm.cmd on Windows


def run(cmd: list[str], cwd: Path, env: dict | None = None) -> None:
    say(" ".join(str(c) for c in cmd) + f"   (in {cwd.relative_to(ROOT) or '.'})")
    result = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env)
    if result.returncode != 0:
        fail(f"command failed with exit code {result.returncode}")


def file_hash(*paths: Path) -> str:
    h = hashlib.sha256()
    for p in paths:
        if p.exists():
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def stamp_ok(stamp: Path, value: str) -> bool:
    return stamp.exists() and stamp.read_text().strip() == value


def node_major() -> int | None:
    node = shutil.which("node")
    if not node:
        return None
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
        return int(out.lstrip("v").split(".")[0])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def port_free(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def wait_for_http(url: str, timeout: float = 60) -> bool:
    import urllib.request

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            time.sleep(0.5)
    return False


# ------------------------------------------------------------------ steps
def check_python() -> None:
    if sys.version_info < MIN_PYTHON:
        fail(f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ is required (found {sys.version.split()[0]}). "
             "Install it from https://www.python.org/downloads/ and run this script with it.")


def ensure_env_file() -> None:
    env = BACKEND / ".env"
    if not env.exists():
        shutil.copyfile(ROOT / ".env.example", env)
        say("created backend/.env from .env.example (add GEMINI_API_KEY there to use Gemini)", "ok")


def setup_backend(force: bool = False) -> None:
    check_python()
    if not venv_python().exists():
        say("creating Python virtual environment in backend/.venv")
        run([sys.executable, "-m", "venv", str(VENV)], ROOT)
    reqs = [BACKEND / "requirements.txt", BACKEND / "requirements-dev.txt"]
    stamp = VENV / ".sentinel-deps"
    digest = file_hash(*reqs)
    if force or not stamp_ok(stamp, digest):
        run([venv_python(), "-m", "pip", "install", "--disable-pip-version-check", "-q", "--upgrade", "pip"], BACKEND)
        run([venv_python(), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", "requirements-dev.txt"], BACKEND)
        stamp.write_text(digest)
        say("Python dependencies installed", "ok")
    else:
        say("Python dependencies up to date", "ok")
    ensure_env_file()


def setup_frontend(force: bool = False, required: bool = True) -> bool:
    major = node_major()
    if major is None or npm() is None:
        msg = "Node.js was not found. Install Node.js 20+ from https://nodejs.org/ to build the dashboard."
        if required:
            fail(msg)
        say(msg, "warn")
        return False
    if major < MIN_NODE:
        fail(f"Node.js {MIN_NODE}+ is required (found {major}).")
    stamp = FRONTEND / "node_modules" / ".sentinel-deps"
    digest = file_hash(FRONTEND / "package-lock.json")
    if force or not stamp_ok(stamp, digest):
        run([npm(), "ci", "--no-audit", "--no-fund"], FRONTEND)
        stamp.write_text(digest)
        say("Node dependencies installed", "ok")
    else:
        say("Node dependencies up to date", "ok")
    return True


def dashboard_is_stale() -> bool:
    index = FRONTEND / "dist" / "index.html"
    if not index.exists():
        return True
    built = index.stat().st_mtime
    sources = [FRONTEND / "index.html", FRONTEND / "vite.config.ts", FRONTEND / "package.json"]
    sources += list((FRONTEND / "src").rglob("*"))
    return any(p.is_file() and p.stat().st_mtime > built for p in sources)


def build_frontend(force: bool = False) -> None:
    if not force and not dashboard_is_stale():
        say("dashboard build up to date", "ok")
        return
    if not setup_frontend(required=False):
        if (FRONTEND / "dist" / "index.html").exists():
            say("using the existing dashboard build", "warn")
            return
        fail("Cannot build the dashboard without Node.js. Install Node.js 20+ and run again.")
    run([npm(), "run", "build"], FRONTEND)
    say("dashboard built (frontend/dist)", "ok")


def backend_env(extra: dict | None = None) -> dict:
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.update(extra or {})
    return env


# ------------------------------------------------------------------ commands
def cmd_setup(a) -> None:
    setup_backend(force=a.force)
    if setup_frontend(force=a.force, required=False):
        build_frontend(force=a.force)
    say("setup complete. Start Sentinel with:  python run.py", "ok")


def cmd_build(a) -> None:
    build_frontend(force=True)


def cmd_start(a) -> None:
    setup_backend()
    build_frontend()
    if not port_free(a.port, a.host if a.host != "0.0.0.0" else "127.0.0.1"):
        fail(f"port {a.port} is already in use. Stop the other program or use:  python run.py --port {a.port + 1}")
    url = f"http://localhost:{a.port}"
    say(f"starting Sentinel on {url}   (API docs: {url}/docs, Ctrl+C to stop)", "ok")
    proc = subprocess.Popen([str(venv_python()), "-m", "uvicorn", "app.main:app", "--host", a.host, "--port", str(a.port)],
                            cwd=BACKEND, env=backend_env())
    if a.open:
        if wait_for_http(f"{url}/health", 60):
            webbrowser.open(url)
    _wait([proc])


def cmd_dev(a) -> None:
    setup_backend()
    setup_frontend()
    for port in (a.port, 5173):
        if not port_free(port):
            fail(f"port {port} is already in use")
    say(f"API with reload on http://localhost:{a.port}  ·  dashboard with hot reload on http://localhost:5173", "ok")
    api = subprocess.Popen([str(venv_python()), "-m", "uvicorn", "app.main:app", "--reload", "--host", a.host,
                            "--port", str(a.port)], cwd=BACKEND, env=backend_env({"SERVE_FRONTEND": "false"}))
    # Start Vite with node directly (not through npm) so stopping the launcher also stops Vite on every OS.
    vite = FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
    web = subprocess.Popen([shutil.which("node") or "node", str(vite), "--port", "5173", "--strictPort"], cwd=FRONTEND,
                           env={**os.environ, "VITE_API_PROXY": f"http://localhost:{a.port}"})
    if a.open and wait_for_http("http://localhost:5173", 60):
        webbrowser.open("http://localhost:5173")
    _wait([api, web])


def cmd_test(a) -> None:
    setup_backend()
    run([venv_python(), "-m", "ruff", "check", "app", "tests"], BACKEND)
    run([venv_python(), "-m", "pytest", "-q"], BACKEND)
    if setup_frontend(required=False):
        run([npm(), "run", "build"], FRONTEND)
    say("all checks passed", "ok")


def cmd_demo(a) -> None:
    setup_backend()
    url = f"http://localhost:{a.port}"
    if not wait_for_http(f"{url}/health", 3):
        fail(f"Sentinel is not running on {url}. Start it first in another terminal:  python run.py")
    run([venv_python(), str(ROOT / "scripts" / "demo.py"), url], ROOT)


def cmd_eval(a) -> None:
    setup_backend()
    args = [venv_python(), "-m", "app.evaluation"]
    if a.provider:
        args += ["--provider", a.provider]
    run(args, BACKEND)


def cmd_doctor(a) -> None:
    ok = True
    py = sys.version.split()[0]
    if sys.version_info >= MIN_PYTHON:
        say(f"Python {py}", "ok")
    else:
        say(f"Python {py}: need {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+", "err")
        ok = False
    major = node_major()
    if major and major >= MIN_NODE and npm():
        say(f"Node.js {major} with npm", "ok")
    else:
        say("Node.js 20+ not found (needed to build the dashboard)", "warn")
    say("virtual environment " + ("present" if venv_python().exists() else "not created yet (python run.py setup)"),
        "ok" if venv_python().exists() else "warn")
    say("dashboard build " + ("present" if (FRONTEND / "dist" / "index.html").exists() else "missing (python run.py build)"),
        "ok" if (FRONTEND / "dist" / "index.html").exists() else "warn")
    env = BACKEND / ".env"
    if env.exists():
        values = read_env(env)
        key = values.get("GEMINI_API_KEY", "")
        say("backend/.env present · Gemini key " + (f"set (…{key[-4:]})" if key else "not set (offline playbook will be used)"),
            "ok")
        if key:
            fallbacks = [m.strip() for m in (values.get("GEMINI_FALLBACK_MODELS") or "gemini-3.5-flash-lite").split(",")
                         if m.strip()]
            check_gemini(key, values.get("GEMINI_MODEL") or "gemini-3.8-flash", fallbacks,
                         values.get("GEMINI_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta")
        if values.get("SQUADSYNC_API_URL") and (values.get("SENTINEL_TARGET") or "auto") != "simulator":
            check_squadsync(values)
        else:
            say("watching: the built-in simulator (set SQUADSYNC_API_URL to watch SquadSync)", "ok")
    else:
        say("backend/.env not created yet (created automatically on first run)", "warn")
    for port in (a.port, 5173):
        say(f"port {port} " + ("free" if port_free(port) else "in use"), "ok" if port_free(port) else "warn")
    if not ok:
        sys.exit(1)


def _http(url: str, headers: dict[str, str] | None = None, timeout: float = 20):
    """GET returning (status, seconds, body text). status: an HTTP code, 'timeout' or 'network'."""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "Sentinel-doctor", **(headers or {})})
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, time.time() - started, r.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, time.time() - started, exc.read().decode(errors="replace")
    except (TimeoutError, urllib.error.URLError, OSError) as exc:
        return ("timeout" if "timed out" in str(exc) else "network"), time.time() - started, str(exc)


def check_squadsync(v: dict[str, str]) -> None:
    """Check every SquadSync connection Sentinel will use. Never prints a secret."""
    import json

    api = v["SQUADSYNC_API_URL"].rstrip("/")
    status, secs, body = _http(api + "/api/health", timeout=75)
    if status == 200:
        db = json.loads(body).get("db") if body.startswith("{") else "?"
        say(f"SquadSync API answered in {secs:.1f}s · database {db}" + (" (it was asleep)" if secs > 8 else ""),
            "ok" if db == "up" else "warn")
    else:
        say(f"SquadSync API {api} did not answer /api/health ({status}). Check SQUADSYNC_API_URL.", "err")
        return
    key = v.get("SQUADSYNC_OPS_KEY", "")
    if key:
        status, _, body = _http(api + "/api/ops/health", {"x-ops-key": key})
        if status == 200:
            probs = json.loads(body).get("problems", [])
            say("SquadSync ops check works" + (f" · problems now: {', '.join(p['code'] for p in probs)}" if probs else " · all healthy"),
                "ok" if not probs else "warn")
        elif status == 404:
            say("SquadSync has no /api/ops yet: merge the 'sentinel-ops' pull request on squad_alert", "warn")
        elif status == 401:
            say("SQUADSYNC_OPS_KEY does not match CRON_SECRET on Render", "err")
        else:
            say(f"SquadSync ops check failed ({status})", "warn")
    else:
        say("SQUADSYNC_OPS_KEY not set: Redis, alert queue and Telegram checks are off", "warn")
    web = v.get("SQUADSYNC_WEB_URL", "").rstrip("/")
    if web:
        status, _, body = _http(web + "/api/ping", timeout=45)
        say("web app on Vercel reaches the API" if status == 200 and "pong" in body
            else f"web app {web}/api/ping failed ({status})", "ok" if status == 200 else "warn")
    else:
        say("SQUADSYNC_WEB_URL not set: the Vercel web app is not checked", "warn")
    if v.get("RENDER_API_KEY") and v.get("RENDER_SERVICE_ID"):
        status, _, body = _http(f"https://api.render.com/v1/services/{v['RENDER_SERVICE_ID']}",
                                {"Authorization": f"Bearer {v['RENDER_API_KEY']}", "Accept": "application/json"})
        msgs = {200: "Render API key works", 401: "Render refused RENDER_API_KEY", 404: "Render has no service RENDER_SERVICE_ID"}
        say(msgs.get(status, f"Render API check failed ({status})"), "ok" if status == 200 else "err")
    else:
        say("RENDER_API_KEY / RENDER_SERVICE_ID not set: Sentinel cannot read deploys or restart", "warn")
    if v.get("VERCEL_TOKEN") and v.get("VERCEL_PROJECT_ID"):
        team = f"&teamId={v['VERCEL_TEAM_ID']}" if v.get("VERCEL_TEAM_ID") else ""
        status, _, _ = _http(f"https://api.vercel.com/v6/deployments?limit=1&projectId={v['VERCEL_PROJECT_ID']}{team}",
                             {"Authorization": f"Bearer {v['VERCEL_TOKEN']}"})
        say("Vercel token works" if status == 200 else f"Vercel API check failed ({status})", "ok" if status == 200 else "err")
    else:
        say("VERCEL_TOKEN / VERCEL_PROJECT_ID not set: web rollbacks are off", "warn")


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def _gemini_request(url: str, key: str, body: dict | None, timeout: float):
    """Returns (status, seconds, detail). status: 'ok', an HTTP code, 'timeout' or 'network'."""
    import json
    import urllib.error
    import urllib.request

    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "x-goog-api-key": key})
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
        return "ok", time.time() - started, ""
    except urllib.error.HTTPError as exc:
        return exc.code, time.time() - started, exc.read().decode(errors="replace")
    except TimeoutError:
        return "timeout", time.time() - started, ""
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, TimeoutError) or "timed out" in str(reason):
            return "timeout", time.time() - started, ""
        return "network", time.time() - started, str(reason)
    except OSError as exc:
        return ("timeout" if "timed out" in str(exc) else "network"), time.time() - started, str(exc)


def check_gemini(key: str, model: str, fallbacks: list[str] | None = None,
                 base: str = "https://generativelanguage.googleapis.com/v1beta") -> bool:
    """Step 1: can we reach Google's API at all (no model involved)? Step 2: does each model answer, and how fast?"""
    base = base.rstrip("/")
    status, secs, detail = _gemini_request(f"{base}/models?pageSize=1", key, None, REACH_TIMEOUT)
    if status == "ok":
        say(f"reached Google's Gemini API in {secs:.1f}s (network is fine)", "ok")
    elif status == 400 and "API key not valid" in detail:
        say("Gemini key is invalid. Create one at https://aistudio.google.com/apikey and update backend/.env", "err")
        return False
    elif status in (401, 403):
        say(f"Google refused this key (HTTP {status}). Check the key and that the Gemini API is enabled for it.", "err")
        return False
    elif status in ("timeout", "network"):
        say("Cannot reach generativelanguage.googleapis.com from this network"
            + (f" ({detail})" if detail else f" (no answer in {REACH_TIMEOUT:.0f}s)") + ".", "err")
        say("This is a network problem, not the app. Try: turn off VPN / proxy, pause antivirus web protection, "
            "or switch to a mobile hotspot (college and office Wi-Fi often block it). Then run doctor again.", "warn")
        say("Sentinel still works meanwhile: it falls back to the offline playbook automatically.", "info")
        return False
    else:
        say(f"Google's API answered HTTP {status}: {detail[:160]}", "warn")

    ok_any = False
    working: list[str] = []
    quota_hit: list[str] = []
    for m in [model, *(fallbacks or [])]:
        gen: dict = {"thinkingConfig": {"thinkingLevel": "low"}} if m.startswith(("gemini-3", "gemini-4")) else {}
        body = {"contents": [{"role": "user", "parts": [{"text": "Say OK."}]}], "generationConfig": gen}
        status, secs, detail = _gemini_request(f"{base}/models/{m}:generateContent", key, body, MODEL_TIMEOUT)
        if status == "ok":
            say(f"model {m} answered in {secs:.1f}s", "ok" if secs < 15 else "warn")
            if secs >= 15:
                say(f"{m} is slow right now; Sentinel will use the fallback model or the playbook when it times out.", "warn")
            ok_any = True
            working.append(m)
        elif status == 404:
            say(f"model {m} is not available to this key (404). Change GEMINI_MODEL / GEMINI_FALLBACK_MODELS.", "err")
        elif status == 429:
            kind, retry = quota_info(detail)
            if kind == "per-day":
                say(f"model {m}: daily free quota used up. It resets at midnight Pacific time (1:30 PM India time).", "warn")
            elif kind == "per-minute":
                say(f"model {m}: per-minute limit reached" + (f", retry in {retry:.0f}s" if retry else "")
                    + ". Sentinel waits and retries this automatically.", "warn")
            else:
                say(f"model {m}: quota or rate limit reached (429).", "warn")
            quota_hit.append(m)
        elif status == 400 and "api key not valid" in detail.lower():
            say("Gemini key is invalid. Create one at https://aistudio.google.com/apikey and update backend/.env", "err")
            return False
        elif status == "timeout":
            say(f"model {m} did not answer within {MODEL_TIMEOUT:.0f}s (overloaded). Try another model as GEMINI_MODEL.", "err")
        elif status == 400 and "location is not supported" in detail.lower():
            say("Gemini API is not available in your region for this key.", "err")
            return False
        else:
            say(f"model {m}: HTTP {status} {detail[:160]}", "err")
    if quota_hit:
        say("See each model's free limits and what you have used at https://aistudio.google.com/rate-limit", "info")
    if model not in working and working:
        say(f"Tip: set GEMINI_MODEL={working[0]} in backend/.env to use a model that answered.", "info")
    return ok_any


def quota_info(body: str) -> tuple[str | None, float | None]:
    """Read Google's 429 body: is it a per-day or per-minute limit, and how long to wait?"""
    import json
    import re

    kind = retry = None
    try:
        err = json.loads(body).get("error", {})
    except (ValueError, AttributeError):
        err = {}
    text = json.dumps(err)
    if "PerDay" in text or "per day" in text.lower():
        kind = "per-day"
    elif "PerMinute" in text or "per minute" in text.lower():
        kind = "per-minute"
    for d in err.get("details", []) if isinstance(err, dict) else []:
        if isinstance(d, dict) and d.get("retryDelay"):
            m = re.match(r"([0-9.]+)s", str(d["retryDelay"]))
            if m:
                retry = float(m.group(1))
    return kind, retry


def _wait(procs: list[subprocess.Popen]) -> None:
    def stop(*_):
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()

    if not IS_WINDOWS:
        signal.signal(signal.SIGTERM, lambda *_: (stop(), sys.exit(0)))
    try:
        while True:
            for p in procs:
                code = p.poll()
                if code is not None:
                    stop()
                    if code != 0:
                        fail(f"a process exited with code {code}")
                    return
            time.sleep(0.5)
    except KeyboardInterrupt:
        say("stopping…")
        stop()


def main() -> None:
    p = argparse.ArgumentParser(description="Sentinel launcher (no Docker needed)",
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n")[1])
    p.add_argument("command", nargs="?", default="start",
                   choices=["start", "dev", "setup", "build", "test", "demo", "eval", "doctor"])
    p.add_argument("--port", type=int, default=8000, help="API/dashboard port (default 8000)")
    p.add_argument("--host", default="127.0.0.1", help="bind address (use 0.0.0.0 to allow other devices)")
    p.add_argument("--open", action="store_true", help="open the dashboard in your browser")
    p.add_argument("--force", action="store_true", help="reinstall dependencies / rebuild")
    p.add_argument("--provider", choices=["auto", "gemini", "rule_based"], help="planner for eval")
    a = p.parse_args()
    {"start": cmd_start, "dev": cmd_dev, "setup": cmd_setup, "build": cmd_build, "test": cmd_test,
     "demo": cmd_demo, "eval": cmd_eval, "doctor": cmd_doctor}[a.command](a)


if __name__ == "__main__":
    main()
