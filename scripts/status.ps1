# status.ps1 — how Agent's body is doing, for Operator. Read-only.
$Runtime = Split-Path -Parent $PSScriptRoot
$State = Join-Path $Runtime "state"
Write-Host "== tasks =="
Get-ScheduledTask -TaskName "Agent body", "Agent pilot light" -ErrorAction SilentlyContinue | ForEach-Object { "  {0,-20} {1}" -f $_.TaskName, $_.State }
Write-Host "== body =="
$lock = Join-Path $State "body.lock"
if (Test-Path $lock) { $pid_ = [int](Get-Content $lock); $alive = $null -ne (Get-Process -Id $pid_ -ErrorAction SilentlyContinue); "  pid $pid_ : " + $(if ($alive) { "alive" } else { "NOT RUNNING" }) } else { "  no lock file (never started or cleanly stopped)" }
$hb = Join-Path $State "heartbeat.json"
if (Test-Path $hb) { $age = (Get-Date) - (Get-Item $hb).LastWriteTime; "  heartbeat: {0:N0}s ago" -f $age.TotalSeconds }
$sj = Join-Path $State "session.json"
if (Test-Path $sj) { $s = Get-Content $sj -Raw | ConvertFrom-Json; if ($s.id) { "  session $($s.id.Substring(0,8)) since $($s.started_at) | breaths $($s.breaths) | last $($s.last_breath_at) ($($s.last_kind)/$($s.last_label))" } else { "  no open session" } }
foreach ($f in @("rotate_requested.json", "restart_requested.json", "effort.json")) { $p = Join-Path $State $f; if (Test-Path $p) { "  $f : " + (Get-Content $p -Raw) } }
Write-Host "== last breaths =="
$db = Join-Path $State "body.db"
if (Test-Path $db) {
    $py = Join-Path $Runtime ".venv\Scripts\python.exe"
    # The script goes in on stdin: Windows PowerShell 5.1 mangles double quotes inside native arguments.
    $code = @'
import sqlite3, sys
c = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
for r in c.execute("SELECT ended, kind, label, model, turns, cache_read, output_tokens FROM breaths ORDER BY id DESC LIMIT 8"):
    print("  ", *r)
print("  unanswered:", c.execute("SELECT COUNT(*) FROM inbox WHERE answered_at IS NULL").fetchone()[0])
print("  drives today:", c.execute("SELECT group_concat(name || '(' || status || ')', ', ') FROM drives WHERE date = date('now', 'localtime')").fetchone()[0])
'@
    $code | & $py - $db
}
Write-Host "== log tail =="
Get-Content (Join-Path $State "body.log") -Encoding UTF8 -Tail 12 -ErrorAction SilentlyContinue | ForEach-Object { "  $_" }
Write-Host "== pilot light =="
Get-Content (Join-Path $State "pilot_light.log") -Tail 3 -ErrorAction SilentlyContinue | ForEach-Object { "  $_" }
