# scripts/start.ps1: Start Demo Service and OpsMate Control Plane API on Windows
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

Write-Host "=================================================="
Write-Host " Starting OpsMate Environment (Windows)           "
Write-Host "=================================================="

$Python = Join-Path $RootDir ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Error "Virtual environment (.venv) not found. Create it with Python 3.11 and install requirements.txt first."
    exit 1
}

New-Item -ItemType Directory -Force -Path "data", "logs" | Out-Null

# 1. Start Demo Service on port 8001
Write-Host "[1/2] Starting Controlled Demo Service on http://127.0.0.1:8001..."
$DemoProc = Start-Process -FilePath $Python `
    -ArgumentList @("-m", "opsmate.demo_service", "--host", "127.0.0.1", "--port", "8001", "--pid-file", "data\demo_service.pid") `
    -WorkingDirectory $RootDir `
    -RedirectStandardOutput (Join-Path $RootDir "logs\demo_service.log") `
    -RedirectStandardError (Join-Path $RootDir "logs\demo_service.err.log") `
    -WindowStyle Hidden `
    -PassThru

$DemoProc.Id | Set-Content -Path "data\demo_service.pid" -Encoding utf8
Write-Host "      Demo Service started (PID: $($DemoProc.Id), recorded in data\demo_service.pid)"

Write-Host "      Waiting for Demo Service health check..."
$DemoHealthy = $false
for ($i = 0; $i -lt 25; $i++) {
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8001/health" -UseBasicParsing -TimeoutSec 1
        if ($resp.StatusCode -eq 200) {
            $DemoHealthy = $true
            break
        }
    } catch { }
    Start-Sleep -Milliseconds 250
}
if ($DemoHealthy) {
    Write-Host "      OK: Demo Service is healthy!"
} else {
    Write-Warning "Demo Service did not respond healthy in time. Check logs\demo_service.err.log"
}

# 2. Start OpsMate Control Plane API (includes background monitor)
Write-Host "[2/2] Starting OpsMate Control Plane API on http://127.0.0.1:8000..."
$ApiProc = Start-Process -FilePath $Python `
    -ArgumentList @("-m", "uvicorn", "opsmate.api:app", "--host", "127.0.0.1", "--port", "8000", "--log-level", "warning") `
    -WorkingDirectory $RootDir `
    -RedirectStandardOutput (Join-Path $RootDir "logs\opsmate_api.log") `
    -RedirectStandardError (Join-Path $RootDir "logs\opsmate_api.err.log") `
    -WindowStyle Hidden `
    -PassThru

$ApiProc.Id | Set-Content -Path "data\opsmate_api.pid" -Encoding utf8
Write-Host "      OpsMate API started (PID: $($ApiProc.Id), recorded in data\opsmate_api.pid)"

Write-Host "      Waiting for OpsMate API health check..."
$ApiHealthy = $false
for ($i = 0; $i -lt 25; $i++) {
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8000/health" -UseBasicParsing -TimeoutSec 1
        if ($resp.StatusCode -eq 200) {
            $ApiHealthy = $true
            break
        }
    } catch { }
    Start-Sleep -Milliseconds 250
}
if ($ApiHealthy) {
    Write-Host "      OK: OpsMate API is healthy!"
} else {
    Write-Warning "OpsMate API did not respond healthy in time. Check logs\opsmate_api.err.log"
}

Write-Host ""
Write-Host "OpsMate is running!"
Write-Host "  * Dashboard:    http://127.0.0.1:8000/dashboard"
Write-Host "  * Demo Service: http://127.0.0.1:8001/health"
Write-Host "  * OpsMate API:  http://127.0.0.1:8000/status"
Write-Host "  * Incidents:    http://127.0.0.1:8000/incidents"
Write-Host ""
Write-Host "Next step: Run '.\scripts\break_service.ps1 error' to trigger a simulated outage."
