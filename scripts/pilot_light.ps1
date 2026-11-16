# pilot_light.ps1 — the watchdog. Runs every 5 minutes from its own scheduled task and imports
# nothing from the body. If the body is dead, start its task. If the body is alive but its heartbeat
# is stale, it is hung: kill it and start the task. Never starts a second body: the lock is checked
# first, and the body task refuses to run twice.
$Runtime = Split-Path -Parent $PSScriptRoot
$State = Join-Path $Runtime "state"
$Lock = Join-Path $State "body.lock"
$Heartbeat = Join-Path $State "heartbeat.json"
$Log = Join-Path $State "pilot_light.log"
$StaleMinutes = 15

function Say($msg) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg" | Out-File -Append -Encoding utf8 $Log }
function Alive($id) { if (-not $id) { return $false }; try { Get-Process -Id $id -ErrorAction Stop | Out-Null; return $true } catch { return $false } }

$task = Get-ScheduledTask -TaskName "Agent body" -ErrorAction SilentlyContinue
if (-not $task) { Say "body task not registered; nothing to do"; exit 0 }
if ($task.State -eq "Disabled") { exit 0 }   # deliberately off (before the wake, or by Operator)

$bodyPid = 0
if (Test-Path $Lock) { try { $bodyPid = [int](Get-Content $Lock -ErrorAction Stop) } catch { $bodyPid = 0 } }

if (Alive $bodyPid) {
    if (Test-Path $Heartbeat) {
        $age = (Get-Date) - (Get-Item $Heartbeat).LastWriteTime
        if ($age.TotalMinutes -gt $StaleMinutes) {
            Say "HUNG: pid $bodyPid alive but heartbeat $([int]$age.TotalMinutes) min old; killing and restarting"
            Stop-Process -Id $bodyPid -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 5
            if ($task.State -ne "Running") { Start-ScheduledTask -TaskName "Agent body" }
        }
    }
    exit 0
}

# Body process is dead.
if ($task.State -eq "Running") { exit 0 }   # the supervisor is alive and between restarts; leave it
Say "body dead (lock pid $bodyPid); starting the body task"
Start-ScheduledTask -TaskName "Agent body"
