# Runs every automated check: backend tests, frontend typecheck + unit tests + production build,
# and (optionally) the browser end-to-end suite against the mock Crynux server.
# Usage:  .\scripts\run-tests.ps1            (everything except the browser suite)
#         .\scripts\run-tests.ps1 -E2E       (also run the Playwright browser suite)

param([switch]$E2E)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"

Write-Host "== Backend tests ==" -ForegroundColor Cyan
Push-Location "$root\backend"; & $python -m pytest -q; if ($LASTEXITCODE) { Pop-Location; exit 1 }; Pop-Location

Write-Host "== Frontend typecheck, unit tests, production build ==" -ForegroundColor Cyan
Push-Location "$root\frontend"
npm run typecheck; if ($LASTEXITCODE) { Pop-Location; exit 1 }
npm test;          if ($LASTEXITCODE) { Pop-Location; exit 1 }
npm run build;     if ($LASTEXITCODE) { Pop-Location; exit 1 }
Pop-Location

if ($E2E) {
  Write-Host "== Browser end-to-end tests (mock Crynux) ==" -ForegroundColor Cyan
  & $python -m pip install -q -r "$root\e2e\requirements.txt"
  & $python -m playwright install chromium
  Push-Location "$root\e2e"; & $python -m pytest -q; $code = $LASTEXITCODE; Pop-Location
  if ($code) { exit $code }
}
Write-Host "All checks passed." -ForegroundColor Green
