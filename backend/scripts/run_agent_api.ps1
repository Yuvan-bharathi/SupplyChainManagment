<#
.SYNOPSIS
    Starts ONLY the agent backend's HTTP API (src.api:app) for the live Agent Flow page.

.DESCRIPTION
    The agent's mail poller, orchestrator and workers already run elsewhere (the AI team's deployment) and
    write to the shared database. This script deliberately does NOT start them: a second poller would read
    the same mailbox and process every order twice.

    The API reads the agent repository's own .env for its database settings. Authentication is set here:
    AUTH_MODE=hs256 with the secret from backend/.env (AGENT_API_JWT_SECRET), so only this app's backend,
    which mints short-lived tokens per user, can call it. It listens on 127.0.0.1 only.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File backend\scripts\run_agent_api.ps1
#>
param(
    [int]$Port = 8100,
    [string]$AgentRepo = ""
)

$ErrorActionPreference = "Stop"
$BackendDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RepoRoot = (Resolve-Path (Join-Path $BackendDir "..")).Path
if (-not $AgentRepo) {
    $AgentRepo = Join-Path $RepoRoot "Supply Chain & Procurement Ai\SupplyChainManagement"
}
if (-not (Test-Path (Join-Path $AgentRepo "src\api.py"))) {
    throw "Agent repository not found at '$AgentRepo'. Pass -AgentRepo <path>."
}

$EnvFile = Join-Path $BackendDir ".env"
$Secret = ""
if (Test-Path $EnvFile) {
    foreach ($line in Get-Content $EnvFile) {
        if ($line -match '^\s*AGENT_API_JWT_SECRET\s*=\s*(.+)\s*$') { $Secret = $Matches[1].Trim() }
    }
}
if ($Secret.Length -lt 32) {
    throw "AGENT_API_JWT_SECRET in backend/.env is missing or shorter than 32 characters."
}

# Our own environment for the agent (backend/.venv-agent). The agent repo's .venv was created on another
# machine and is not portable. Create it with:
#   py -3.12 -m venv backend\.venv-agent
#   backend\.venv-agent\Scripts\python -m pip install -r "<agent repo>\requirements.txt"
$Python = Join-Path $BackendDir ".venv-agent\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Agent environment not found at '$Python'. See the comment above this line to create it."
}

$env:APP_ENV = "local"
$env:AUTH_MODE = "hs256"
$env:AUTH_JWT_SECRET = $Secret
$env:AUTH_AUDIENCE = "scm-agent-api"
$env:CORS_ALLOW_ORIGINS = ""   # browsers never call the agent directly; our backend proxies

Write-Host "Starting agent API only (no mail poller / orchestrator) on http://127.0.0.1:$Port" -ForegroundColor Cyan
Set-Location $AgentRepo
& $Python -m uvicorn src.api:app --host 127.0.0.1 --port $Port
