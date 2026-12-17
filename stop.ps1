# Beendet Freefall Desktop sauber genug fuer den Alltag:
#   1) Controller ueber den Listener-Port (Default 8770) finden und beenden.
#      Ohne /T, damit freefall_boot ueber stdin-EOF ein Strg+Break bekommt
#      und freefall gehaltene Eingaben freigibt.
#   2) Kurz warten: Overlay (Parent-PID-Check) und freefall_boot raeumen sich
#      selbst auf.
#   3) Uebrige Projektprozesse (overlay.py, freefall_boot.py) hart beenden.
param([int]$Port = 0)
$ErrorActionPreference = 'SilentlyContinue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($Port -le 0) {
    $Port = 8770
    $cfg = Join-Path $root 'config.toml'
    if (Test-Path $cfg) {
        $m = Select-String -Path $cfg -Pattern '^\s*port\s*=\s*(\d+)'
        if ($m) { $Port = [int]$m.Matches[0].Groups[1].Value }
    }
}

$killed = @()

$owner = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue |
    Select-Object -First 1 -ExpandProperty OwningProcess
if ($owner) {
    & taskkill.exe /F /PID $owner *> $null
    $killed += "Controller PID $owner"
}

Start-Sleep -Milliseconds 2500

$left = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -and (
        $_.CommandLine -match 'freefall_desktop\\overlay\.py' -or
        $_.CommandLine -match 'freefall_boot\.py' -or
        $_.CommandLine -match 'freefall_worker\.py'
    )
}
foreach ($p in $left) {
    & taskkill.exe /F /T /PID $p.ProcessId *> $null
    $killed += "$($p.Name) PID $($p.ProcessId)"
}

if ($killed.Count -gt 0) {
    Write-Host "Freefall Desktop gestoppt: $($killed -join ', ')"
} else {
    Write-Host 'Freefall Desktop laeuft nicht.'
}
