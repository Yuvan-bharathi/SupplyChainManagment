<#
.SYNOPSIS
    Stops all services started by scripts/dev_up.ps1.
#>
$ErrorActionPreference = "SilentlyContinue"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$PidFile = Join-Path $RepoRoot "logs\pids.json"

if (-not (Test-Path $PidFile)) {
    Write-Host "No logs/pids.json found. Nothing to stop." -ForegroundColor Yellow
    exit 0
}

$Pids = Get-Content $PidFile -Raw | ConvertFrom-Json
foreach ($prop in $Pids.PSObject.Properties) {
    $name = $prop.Name
    $procId = [int]$prop.Value
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($proc) {
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        Write-Host "Stopped $name (PID $procId)" -ForegroundColor Green
    } else {
        Write-Host "$name (PID $procId) already stopped" -ForegroundColor DarkGray
    }
}
Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
