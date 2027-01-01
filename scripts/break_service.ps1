# scripts/break_service.ps1: Simulate outage on the Demo Service
param(
    [ValidateSet("error", "persistent", "exit")]
    [string]$Mode = "error"
)

$ErrorActionPreference = "Stop"

if ($Mode -eq "exit") {
    Write-Host "Simulating abrupt process crash (process exit) on Demo Service..."
    try {
        Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8001/break/exit" -TimeoutSec 3 | ConvertTo-Json -Compress
    } catch {
        Write-Host "(Connection closed as expected during exit)"
    }
    Write-Host "Demo service process terminated. Port 8001 is now closed."
} elseif ($Mode -eq "persistent") {
    Write-Host "Simulating persistent failure on Demo Service (survives restart)..."
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8001/break/persistent?reason=Persistent+configuration+corruption" -TimeoutSec 3 | ConvertTo-Json -Compress
    Write-Host "Demo service is now persistently failing (even after restart)."
} else {
    Write-Host "Simulating 503 Service Unavailable on Demo Service..."
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8001/break/error?reason=Simulated+database+pool+exhaustion" -TimeoutSec 3 | ConvertTo-Json -Compress
    Write-Host "Demo service is now returning HTTP 503."
}

Write-Host ""
Write-Host "Current health probe:"
try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8001/health" -UseBasicParsing -TimeoutSec 2
    Write-Host "HTTP $($resp.StatusCode): $($resp.Content)"
} catch {
    if ($_.Exception.Response) {
        $status = [int]$_.Exception.Response.StatusCode
        Write-Host "HTTP $status (Unhealthy as expected)"
    } else {
        Write-Host "(Connection refused as expected)"
    }
}

Write-Host ""
Write-Host "Wait ~6 seconds for the monitor to record 3 consecutive failures, then run:"
Write-Host "  .\scripts\list_incidents.ps1"
