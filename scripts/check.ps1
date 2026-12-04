# Quality gate: must pass before any phase is marked complete.
# Usage: .\scripts\check.ps1
# Exit codes decide success. "Stop" would make Windows PowerShell 5.1 abort on any stderr
# output from native tools (uv writes progress to stderr).
$ErrorActionPreference = "Continue"
Set-Location (Split-Path -Parent $PSScriptRoot)

$steps = @(
    @{ Name = "uv lock --check"; Cmd = { uv lock --check } },
    @{ Name = "ruff check";      Cmd = { uv run ruff check . } },
    @{ Name = "ruff format";     Cmd = { uv run ruff format --check . } },
    @{ Name = "mypy";            Cmd = { uv run mypy } },
    @{ Name = "pytest";          Cmd = { uv run pytest } }
)

foreach ($step in $steps) {
    Write-Host "==> $($step.Name)" -ForegroundColor Cyan
    & $step.Cmd
    if ($LASTEXITCODE -ne 0) {
        Write-Host "FAILED: $($step.Name)" -ForegroundColor Red
        exit $LASTEXITCODE
    }
}
Write-Host "All checks passed." -ForegroundColor Green
