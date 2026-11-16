# start.ps1 — run the body under a supervisor.
#   exit 0  clean stop            -> stop
#   exit 2  refused (lock held)   -> stop, say so
#   exit 3  restart requested     -> restart at once (Agent's restart_body tool)
#   other   crash                 -> restart with backoff, at most 10 in a row (a healthy 30-min run resets)
$ErrorActionPreference = "Continue"
$Runtime = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Runtime ".venv\Scripts\python.exe"
$Main = Join-Path $Runtime "body\main.py"
$State = Join-Path $Runtime "state"
New-Item -ItemType Directory -Force $State | Out-Null
$Console = Join-Path $State "console.log"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:AGENT_BODY_BREATH = "1"

$crashes = 0
$retry = 10
while ($true) {
    $started = Get-Date
    "===== boot $started =====" | Out-File -Append -Encoding utf8 $Console
    & $Py -u $Main 2>&1 | Tee-Object -FilePath $Console -Append
    $code = $LASTEXITCODE
    $up = ((Get-Date) - $started).TotalSeconds
    "===== exit $code at $(Get-Date) (up $([int]$up)s) =====" | Out-File -Append -Encoding utf8 $Console
    if ($code -eq 0) { Write-Host "body stopped cleanly."; exit 0 }
    if ($code -eq 2) { Write-Host "REFUSED: another body holds the lock. Not retrying."; exit 2 }
    if ($code -eq 3) { Write-Host "restart requested by Agent; restarting now."; Start-Sleep -Seconds 3; continue }
    if ($up -ge 1800) { $crashes = 0; $retry = 10 }
    $crashes++
    if ($crashes -ge 10) {
        Write-Host "crashed $crashes times in a row (last $code). Stopping. See $Console"
        exit $code
    }
    Write-Host "crashed ($code); restart $crashes/10 in ${retry}s"
    Start-Sleep -Seconds $retry
    if ($crashes -ge 6) { $retry = 300 } elseif ($crashes -ge 3) { $retry = 60 }
}
