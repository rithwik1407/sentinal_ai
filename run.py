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
            check_gemini(key, values.get("GEMINI_MODEL") or "gemini-3.8-flash")
    else:
        say("backend/.env not created yet (created automatically on first run)", "warn")
    for port in (a.port, 5173):
        say(f"port {port} " + ("free" if port_free(port) else "in use"), "ok" if port_free(port) else "warn")
    if not ok:
        sys.exit(1)


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def check_gemini(key: str, model: str) -> bool:
    """One tiny real request, so a bad key or model shows up before you start the app."""
    import json
    import urllib.error
    import urllib.request

    gen: dict = {"thinkingConfig": {"thinkingLevel": "low"}} if model.startswith(("gemini-3", "gemini-4")) else {}
    body = json.dumps({"contents": [{"role": "user", "parts": [{"text": "Say OK."}]}], "generationConfig": gen}).encode()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "x-goog-api-key": key})
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
        say(f"Gemini answered with {model} in {time.time() - started:.1f}s", "ok")
        return True
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        if exc.code == 400 and "API key not valid" in detail:
            say("Gemini key is invalid. Create one at https://aistudio.google.com/apikey and update backend/.env", "err")
        elif exc.code == 404:
            say(f"Gemini model '{model}' is not available to this key. Set GEMINI_MODEL in backend/.env", "err")
        elif exc.code == 429:
            say("Gemini quota or rate limit reached for this key. Wait a minute and try again.", "warn")
        else:
            say(f"Gemini returned HTTP {exc.code}: {detail[:200]}", "err")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        say(f"Could not reach Gemini ({exc}). Check your internet connection, VPN or firewall.", "err")
    return False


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
