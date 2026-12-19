# Starts the studio against a LOCAL MOCK of Crynux (no real API key or credits needed).
# Opens three windows: mock Crynux (port 9100), backend (port 8000), frontend (port 5173).
# The mock makes real PNG/MP4 files (needs ffmpeg on PATH) and obeys the same payload rules the studio targets.
# Mock key: mock-key-123. Prompt tokens: [FAIL] [SLOW] [NOMEDIA] [CORRUPT] [BADSTATUS] [NOID].
# Mock data is kept in backend\data-mock so it never mixes with your real creations.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"

if (-not (Test-Path $python)) { throw "Backend virtual environment not found. Run the install steps in README.md first." }
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { Write-Warning "ffmpeg not found on PATH: the mock cannot make video files until it is installed." }

$backendEnv = "`$env:CRYNUX_API_KEY='mock-key-123'; `$env:CRYNUX_BASE_URL='http://127.0.0.1:9100/api/tokmock1234/v1'; `$env:DATA_DIR='.\data-mock'; `$env:POLL_INTERVAL='1'"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\backend'; & '$python' -m uvicorn tests.mock_crynux.server:app --port 9100"
Start-Sleep -Seconds 2
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\backend'; $backendEnv; & '$python' -m app"
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root\frontend'; npm run dev"
Write-Host "Mock Crynux: http://127.0.0.1:9100   Backend: http://127.0.0.1:8000   Studio: http://localhost:5173"
Start-Sleep -Seconds 4
Start-Process "http://localhost:5173"
