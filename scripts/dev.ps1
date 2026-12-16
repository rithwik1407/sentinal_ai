# Start Sentinel on Windows without Docker. Run from the repository root:
#   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
$root = Split-Path -Parent $PSScriptRoot
Set-Location "$root\backend"
if (-not (Test-Path .venv)) { python -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install -q -r requirements-dev.txt
if (-not (Test-Path .env)) { Copy-Item ..\.env.example .env }
Start-Process -FilePath .\.venv\Scripts\python.exe -ArgumentList "-m", "app.main" -WorkingDirectory "$root\backend"
Set-Location "$root\frontend"
if (-not (Test-Path node_modules)) { npm install }
Write-Host "Backend: http://localhost:8000/docs   Dashboard: http://localhost:5173"
npm run dev
