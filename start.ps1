# Startet Freefall Desktop im Vordergrund (wie start.bat, fuer PowerShell).
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    Write-Host '[Freefall Desktop] .venv fehlt. Einmalig anlegen: py -3 -m venv .venv'
    exit 1
}
Set-Location $root
& $py -u (Join-Path $root 'app.py') @args
