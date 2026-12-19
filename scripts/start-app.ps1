# Starts Crynux Creator Studio against the REAL Crynux API.
# Needs: backend\.venv created and requirements installed, frontend dependencies installed,
# and a .env file in the project root (copy .env.example). Each user connects their own Crynux key inside the app; for a single-person local setup you may set CRYNUX_API_KEY and CRYNUX_BASE_URL (development only).
# Opens two windows (backend, frontend). Close them to stop the app.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"

if (-not (Test-Path $python)) { throw "Backend virtual environment not found. Run the install steps in README.md first." }
if (-not (Test-Path (Join-Path $root ".env"))) { throw ".env not found. Copy .env.example to .env and add your Crynux API key and Base URL." }
if (-not (Test-Path (Join-Path $root "frontend\node_modules"))) { throw "Frontend dependencies missing. Run 'npm install' in the frontend folder." }

Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\backend'; & '$python' -m app"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\frontend'; npm run dev"
Write-Host "Backend: http://127.0.0.1:8000   Studio: http://localhost:5173"
Start-Sleep -Seconds 4
Start-Process "http://localhost:5173"
