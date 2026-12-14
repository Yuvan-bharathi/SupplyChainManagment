<#
.SYNOPSIS
    Reports status, PIDs, and health endpoints for all local services.
#>
$ErrorActionPreference = "SilentlyContinue"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$PidFile = Join-Path $RepoRoot "logs\pids.json"

$Rows = @()
if (Test-Path $PidFile) {
    $Pids = Get-Content $PidFile -Raw | ConvertFrom-Json
    foreach ($prop in $Pids.PSObject.Properties) {
        $proc = Get-Process -Id ([int]$prop.Value) -ErrorAction SilentlyContinue
        $Rows += [PSCustomObject]@{
            Service = $prop.Name
            PID     = $prop.Value
            State   = if ($proc) { "RUNNING" } else { "STOPPED" }
        }
    }
    $Rows | Format-Table -AutoSize
} else {
    Write-Host "No logs/pids.json found." -ForegroundColor Yellow
}

foreach ($ep in @(
    @{ Name = "Agent API"; Url = "http://127.0.0.1:8100/healthz" },
    @{ Name = "BFF"; Url = "http://127.0.0.1:8000/api/v1/ready" },
    @{ Name = "Frontend"; Url = "http://localhost:5173" }
)) {
    try {
        $r = Invoke-WebRequest -Uri $ep.Url -UseBasicParsing -TimeoutSec 2
        Write-Host "$($ep.Name): HTTP $($r.StatusCode)" -ForegroundColor Green
    } catch {
        Write-Host "$($ep.Name): DOWN" -ForegroundColor Red
    }
}
