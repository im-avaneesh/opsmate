# scripts/list_incidents.ps1: Inspect open and resolved incidents
$ErrorActionPreference = "Stop"

Write-Host "Fetching incidents from OpsMate API (http://127.0.0.1:8000/incidents)..."
try {
    $incidents = Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/incidents" -TimeoutSec 5
    $incidents | ConvertTo-Json -Depth 10
} catch {
    Write-Error "Failed to connect to OpsMate API. Is it running? (run .\scripts\start.ps1)"
    exit 1
}
