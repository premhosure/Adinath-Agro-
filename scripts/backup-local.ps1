param(
    [ValidateSet("MANUAL", "PRE_MIGRATION", "DAILY", "WEEKLY", "MONTHLY")]
    [string]$Type = "MANUAL",
    [string]$Notes = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    throw "Backend virtual environment not found at $PythonExe"
}

Write-Host "Running Adinath Agro ERP PostgreSQL $Type backup..." -ForegroundColor Cyan
Push-Location $BackendDir
try {
    if ($Notes) {
        & $PythonExe -m app.cli.backup create --type $Type --notes $Notes
    } else {
        & $PythonExe -m app.cli.backup create --type $Type
    }
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
} finally {
    Pop-Location
}
