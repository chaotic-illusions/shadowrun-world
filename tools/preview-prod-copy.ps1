<#
.SYNOPSIS
  Copy the production database and run this checkout against the copy, for previewing a run
  write-up (tools/load_run.py) before it goes live.

.DESCRIPTION
  Copies shadowrun.db (plus its -wal/-shm sidecars, which hold the newest writes) from the prod
  data folder into %TEMP%\shadowrun-preview, replacing any earlier copy, then starts the app on
  http://127.0.0.1:<Port>/ui/ against that copy. Log in with your normal admin token -- the copy
  has the same tokens as prod. Nothing done in the preview reaches prod. Ctrl+C stops it.

  Only reads from the prod folder. See docs/run-writeup-guide.md.

.EXAMPLE
  .\tools\preview-prod-copy.ps1
  .\tools\preview-prod-copy.ps1 -Source 'S:\var\shadowrun-world\data' -Port 8766
#>
param(
    [string]$Source = 'S:\var\shadowrun-world\data',
    [int]$Port = 8766
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
$dest = Join-Path $env:TEMP 'shadowrun-preview'

if (-not (Test-Path (Join-Path $Source 'shadowrun.db'))) {
    Write-Host "No shadowrun.db in $Source -- is the S: drive connected?" -ForegroundColor Red
    exit 1
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "Port $Port is already in use (an earlier preview?). Stop it with Ctrl+C in its window first." -ForegroundColor Red
    exit 1
}

New-Item -ItemType Directory -Force $dest | Out-Null
Remove-Item (Join-Path $dest 'shadowrun.db*') -Force -ErrorAction SilentlyContinue
foreach ($f in 'shadowrun.db', 'shadowrun.db-wal', 'shadowrun.db-shm') {
    $src = Join-Path $Source $f
    if (Test-Path $src) { Copy-Item $src $dest }
}
Write-Host "Copied prod database to $dest"

# The calling shell's own settings, put back when the preview stops (a .ps1 changes its caller's env).
$prevDbUrl = $env:DATABASE_URL
$prevBootstrap = $env:BOOTSTRAP_ADMIN_KEY
$env:DATABASE_URL = 'sqlite+aiosqlite:///' + ((Join-Path $dest 'shadowrun.db') -replace '\\', '/')
Remove-Item Env:BOOTSTRAP_ADMIN_KEY -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "Preview: http://127.0.0.1:$Port/ui/   (log in with your admin token)" -ForegroundColor Green
Write-Host "Load a write-up from another terminal:" -ForegroundColor Green
Write-Host "  `$env:SR_ADMIN_TOKEN = '<admin token>'"
Write-Host "  .\.venv\Scripts\python.exe tools\load_run.py runs-private\<run>.toml"
Write-Host "Ctrl+C here stops the preview. Nothing here reaches prod." -ForegroundColor Green
Write-Host ""

Push-Location $repo
try {
    & (Join-Path $repo '.venv\Scripts\python.exe') -m uvicorn app.main:app --host 127.0.0.1 --port $Port
} finally {
    Pop-Location
    if ($null -eq $prevDbUrl) { Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue } else { $env:DATABASE_URL = $prevDbUrl }
    if ($null -ne $prevBootstrap) { $env:BOOTSTRAP_ADMIN_KEY = $prevBootstrap }
}
