# scripts/approve_incident.ps1: Approve a proposed remediation action
param(
    [string]$IncidentId = "",
    [string]$ApprovedBy = "human:operator",
    [string]$Notes = "Approved restart via PowerShell helper"
)

$ErrorActionPreference = "Stop"

if (-not $IncidentId) {
    $pending = Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8000/incidents?state=ACTION_PROPOSED" -TimeoutSec 5
    if ($pending -and $pending.Count -gt 0) {
        $IncidentId = $pending[0].id
    }
}

if (-not $IncidentId) {
    Write-Host "No incident currently awaiting approval in state 'ACTION_PROPOSED'."
    Write-Host "Check existing incidents with: .\scripts\list_incidents.ps1"
    exit 1
}

Write-Host "Sending human approval for incident: $IncidentId"
$body = @{
    approved_by = $ApprovedBy
    notes       = $Notes
} | ConvertTo-Json

$result = Invoke-RestMethod -Method Post `
    -Uri "http://127.0.0.1:8000/incidents/$IncidentId/approve" `
    -ContentType "application/json" `
    -Body $body `
    -TimeoutSec 30

$result | ConvertTo-Json -Depth 10
