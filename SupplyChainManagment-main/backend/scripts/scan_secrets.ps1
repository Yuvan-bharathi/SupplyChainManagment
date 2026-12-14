<#
.SYNOPSIS
    Lightweight secret scanner for CI / pre-commit checks.
    Scans tracked/source files for common secret patterns (never prints secret values).
#>
$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path

$Patterns = @(
    @{ Name = "Auth0 Client Secret"; Regex = 'AUTH0_CLIENT_SECRET\s*=\s*\S+' },
    @{ Name = "OpenAI / LangChain Key"; Regex = '(sk-[A-Za-z0-9]{20,}|lsv2_pt_[A-Za-z0-9_]{20,})' },
    @{ Name = "Private Key Block"; Regex = '-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----' },
    @{ Name = "Postgres Password URL"; Regex = 'postgres(ql)?://[^:\s]+:[^@\s]+@' }
)

$ExcludeDirs = @(".venv", ".venv-agent", "node_modules", ".git", "dist", ".pytest_cache", ".mypy_cache", ".ruff_cache")

$Findings = @()
Get-ChildItem -Path $RepoRoot -Recurse -File | Where-Object {
    $full = $_.FullName
    $skip = $false
    foreach ($d in $ExcludeDirs) {
        if ($full -match ([regex]::Escape("\$d\"))) { $skip = $true; break }
    }
    -not $skip -and $_.Name -ne "scan_secrets.ps1" -and $_.Extension -notin @(".png", ".jpg", ".docx", ".zip", ".pdf", ".pyc")
} | ForEach-Object {
    $file = $_
    foreach ($p in $Patterns) {
        $matches = Select-String -Path $file.FullName -Pattern $p.Regex -AllMatches -ErrorAction SilentlyContinue
        foreach ($m in $matches) {
            $Findings += [PSCustomObject]@{
                File = $file.FullName.Substring($RepoRoot.Length + 1)
                Line = $m.LineNumber
                Rule = $p.Name
            }
        }
    }
}

if ($Findings.Count -gt 0) {
    Write-Host "SECRET SCAN FAILED: $($Findings.Count) potential secret(s) found:" -ForegroundColor Red
    $Findings | Format-Table -AutoSize
    exit 1
}

Write-Host "SECRET SCAN PASSED: 0 secrets found." -ForegroundColor Green
exit 0
