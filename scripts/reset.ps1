# scripts/reset.ps1: Stop all running OpsMate processes and clean runtime files
$ErrorActionPreference = "Continue"

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

Write-Host "Resetting OpsMate environment..."

# 1. Stop OpsMate API
if (Test-Path "data\opsmate_api.pid") {
    $ApiPidText = (Get-Content "data\opsmate_api.pid" -Raw).Trim()
    if ($ApiPidText -match '^\d+$') {
        $ApiPid = [int]$ApiPidText
        $proc = Get-Process -Id $ApiPid -ErrorAction SilentlyContinue
        if ($proc) {
            Write-Host "Stopping OpsMate API (PID: $ApiPid)..."
            Stop-Process -Id $ApiPid -Force -ErrorAction SilentlyContinue
        }
    }
    Remove-Item -Path "data\opsmate_api.pid" -Force -ErrorAction SilentlyContinue
}

# 2. Stop Demo Service using verified python helper
$Python = Join-Path $RootDir ".venv\Scripts\python.exe"
if (Test-Path $Python) {
    & $Python -c "from pathlib import Path; from opsmate.actions.restart import stop_demo_service; stop_demo_service(Path('data/demo_service.pid'))" 2>$null
}

# 3. Clean up runtime database, flag files, PIDs, and logs
foreach ($pattern in @("data\*.pid", "data\*.flag", "data\*.db", "data\*.db-wal", "data\*.db-shm", "logs\*.log")) {
    Remove-Item -Path $pattern -Force -ErrorAction SilentlyContinue
}

Write-Host "OK: Environment successfully stopped and reset."
