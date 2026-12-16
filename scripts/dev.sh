#!/usr/bin/env bash
# Start Sentinel on macOS/Linux without Docker: ./scripts/dev.sh
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root/backend"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements-dev.txt
[ -f .env ] || cp ../.env.example .env
.venv/bin/python -m app.main &
trap 'kill %1' EXIT
cd "$root/frontend"
[ -d node_modules ] || npm install
echo "Backend: http://localhost:8000/docs   Dashboard: http://localhost:5173"
npm run dev
