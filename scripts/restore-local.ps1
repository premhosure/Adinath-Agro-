param(
    [Parameter(Mandatory = $true)]
    [string]$BackupId,
    [string]$TargetDatabase = "adinath_agro_erp_restore_test",
    [switch]$ForceOverwriteActive
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    throw "Backend virtual environment not found at $PythonExe"
}

Write-Host ""
Write-Host "WARNING: Controlled Database Restoration" -ForegroundColor Yellow
Write-Host "Backup ID      : $BackupId"
Write-Host "Target Database: $TargetDatabase"
Write-Host "Always restore into a separate target database (default: adinath_agro_erp_restore_test) first."
Write-Host ""

$confirm = Read-Host "Type YES to confirm restoring Backup $BackupId into '$TargetDatabase'"
if ($confirm -ne "YES") {
    Write-Host "Restoration cancelled cleanly."
    exit 0
}

Push-Location $BackendDir
try {
    if ($ForceOverwriteActive) {
        $confirmActive = Read-Host "Type exact database name '$TargetDatabase' to confirm overwriting an active DB"
        & $PythonExe -m app.cli.backup restore-target --id $BackupId --target-db $TargetDatabase --yes --allow-overwrite-active --confirm-database $confirmActive
    } else {
        & $PythonExe -m app.cli.backup restore-target --id $BackupId --target-db $TargetDatabase --yes
    }
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
} finally {
    Pop-Location
}
