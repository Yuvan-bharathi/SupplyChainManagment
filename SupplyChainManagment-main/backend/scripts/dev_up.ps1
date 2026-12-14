<#
.SYNOPSIS
    One-command startup for the full Supply Chain Agentic Platform:
    Agent API (8100), Agent Workers (poller, orchestrator, workers), BFF (8000), Frontend (5173), and Mailpit (if installed).
#>
param(
    [switch]$SkipMailpit
)

$ErrorActionPreference = "Stop"
$BackendDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RepoRoot = (Resolve-Path (Join-Path $BackendDir "..")).Path
$FrontendDir = Join-Path $RepoRoot "frontend"
$AgentDir = Join-Path $BackendDir "agent"
$LogsDir = Join-Path $RepoRoot "logs"
$PidFile = Join-Path $LogsDir "pids.json"

New-Item -ItemType Directory -Force -Path $LogsDir | Out-Null

# Fail-fast env checks
$BackendEnv = Join-Path $BackendDir ".env"
if (-not (Test-Path $BackendEnv)) {
    Write-Host "WARNING: backend/.env not found. Copy backend/.env.example to backend/.env and configure required variables." -ForegroundColor Yellow
}

$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"
$AgentPython = Join-Path $BackendDir ".venv-agent\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) { throw "Missing $VenvPython. Create backend/.venv first." }
if (-not (Test-Path $AgentPython)) { throw "Missing $AgentPython. Create backend/.venv-agent first." }

$Pids = @{}

function Wait-ForHealth($Name, $Url, $TimeoutSec = 30) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) {
                Write-Host "[OK] $Name is healthy at $Url" -ForegroundColor Green
                return
            }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    Write-Host "[WARN] $Name did not respond at $Url within ${TimeoutSec}s (check logs)" -ForegroundColor Yellow
}

# 1. Optional Mailpit fake mailbox
if (-not $SkipMailpit -and (Get-Command mailpit -ErrorAction SilentlyContinue)) {
    $mp = Start-Process -FilePath "mailpit" -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $LogsDir "mailpit.out.log") `
        -RedirectStandardError (Join-Path $LogsDir "mailpit.err.log")
    $Pids["mailpit"] = $mp.Id
    Wait-ForHealth "Mailpit" "http://127.0.0.1:8025" 10
} else {
    Write-Host "[INFO] Mailpit not started (not installed or -SkipMailpit passed)." -ForegroundColor DarkGray
}

# 2. Agent API (8100)
$agentApiProc = Start-Process -FilePath $AgentPython -ArgumentList "-m", "uvicorn", "src.api:app", "--host", "127.0.0.1", "--port", "8100" `
    -WorkingDirectory $AgentDir -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $LogsDir "agent_api.out.log") `
    -RedirectStandardError (Join-Path $LogsDir "agent_api.err.log")
$Pids["agent_api"] = $agentApiProc.Id
Wait-ForHealth "Agent API" "http://127.0.0.1:8100/health" 25

# 3. Agent Poller (single instance) & Orchestrator & Workers
$pollerProc = Start-Process -FilePath $AgentPython -ArgumentList "-m", "src.main" `
    -WorkingDirectory $AgentDir -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $LogsDir "agent_poller.out.log") `
    -RedirectStandardError (Join-Path $LogsDir "agent_poller.err.log")
$Pids["agent_poller"] = $pollerProc.Id

$orchProc = Start-Process -FilePath $AgentPython -ArgumentList "-m", "src.main", "orchestrate" `
    -WorkingDirectory $AgentDir -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $LogsDir "agent_orchestrator.out.log") `
    -RedirectStandardError (Join-Path $LogsDir "agent_orchestrator.err.log")
$Pids["agent_orchestrator"] = $orchProc.Id

$workersProc = Start-Process -FilePath $AgentPython -ArgumentList "-m", "src.main", "workers" `
    -WorkingDirectory $AgentDir -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $LogsDir "agent_workers.out.log") `
    -RedirectStandardError (Join-Path $LogsDir "agent_workers.err.log")
$Pids["agent_workers"] = $workersProc.Id

# 4. BFF (8000)
$bffProc = Start-Process -FilePath $VenvPython -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory $BackendDir -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $LogsDir "bff.out.log") `
    -RedirectStandardError (Join-Path $LogsDir "bff.err.log")
$Pids["bff"] = $bffProc.Id
Wait-ForHealth "BFF" "http://127.0.0.1:8000/api/v1/health" 25

# 5. Frontend (5173)
$feProc = Start-Process -FilePath "npm.cmd" -ArgumentList "run", "dev" `
    -WorkingDirectory $FrontendDir -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $LogsDir "frontend.out.log") `
    -RedirectStandardError (Join-Path $LogsDir "frontend.err.log")
$Pids["frontend"] = $feProc.Id
Wait-ForHealth "Frontend" "http://localhost:5173" 20

$Pids | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8
Write-Host "All services started. PIDs saved to $PidFile" -ForegroundColor Cyan
