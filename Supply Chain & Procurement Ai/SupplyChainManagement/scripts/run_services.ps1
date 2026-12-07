<#
.SYNOPSIS
    Starts the Inventory Agent API, unified Order Orchestrator/Dispatcher consumer, and Scheduler Daemon
    with automatic restart-on-failure and a post-startup /healthz check.
.EXAMPLE
    .\scripts\run_services.ps1 -NoLlmDispatcher
#>
param(
    [string]$PythonExe = "python",
    [int]$ApiPort = 8000,
    [switch]$NoLlmDispatcher
)

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$OrchArgs = if ($NoLlmDispatcher) { "-m src.main orchestrate --no-llm" } else { "-m src.main orchestrate" }

$Services = @(
    @{ Name = "inventory-api";       Cmd = "-m uvicorn src.api:app --host 0.0.0.0 --port $ApiPort" },
    @{ Name = "order-orchestrator";  Cmd = $OrchArgs },
    @{ Name = "inventory-scheduler"; Cmd = "-m src.main" }
)

Write-Host "Starting Order-to-Delivery services from $RepoRoot ..." -ForegroundColor Cyan

$Jobs = @()
foreach ($svc in $Services) {
    $name = $svc.Name
    $cmdArgs = $svc.Cmd
    $job = Start-Job -Name $name -ScriptBlock {
        param($Root, $Py, $ArgStr, $SvcName)
        Set-Location $Root
        while ($true) {
            Write-Output "[$SvcName] $(Get-Date -Format o) Launching: $Py $ArgStr"
            $p = Start-Process -FilePath $Py -ArgumentList $ArgStr -NoNewWindow -Wait -PassThru
            Write-Warning "[$SvcName] $(Get-Date -Format o) Exited with code $($p.ExitCode). Restarting in 5s..."
            Start-Sleep -Seconds 5
        }
    } -ArgumentList $RepoRoot, $PythonExe, $cmdArgs, $name
    $Jobs += $job
    Write-Host "  Started job $name (JobId=$($job.Id))"
}

# /healthz readiness check
$HealthUrl = "http://localhost:$ApiPort/healthz"
Write-Host "Checking $HealthUrl ..." -ForegroundColor Cyan
$Healthy = $false
for ($i = 1; $i -le 12; $i++) {
    Start-Sleep -Seconds 2
    try {
        $resp = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 5
        Write-Host "  /healthz -> $($resp | ConvertTo-Json -Compress)" -ForegroundColor Green
        $Healthy = $true
        break
    } catch {
        Write-Host "  Waiting for /healthz ($i/12)..." -ForegroundColor DarkGray
    }
}
if (-not $Healthy) {
    Write-Warning "/healthz did not become reachable within 24s; inspect job output below."
}

Write-Host "Services running (Ctrl+C to stop all)." -ForegroundColor Green
try {
    while ($true) {
        foreach ($j in $Jobs) {
            Receive-Job -Job $j
        }
        Start-Sleep -Seconds 2
    }
}
finally {
    Write-Host "Stopping service jobs..." -ForegroundColor Yellow
    $Jobs | Stop-Job -PassThru | Remove-Job -Force
}
