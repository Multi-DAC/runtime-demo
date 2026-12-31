# Snapshots of drive C: that Agent cannot delete. Operator runs this once, as administrator:
#   right-click Start, "Terminal (Admin)", then
#   powershell -ExecutionPolicy Bypass -File C:\Users\user\agent-runtime\scripts\install_snapshots.ps1
#
# What it does: registers one task, "Agent snapshot", which runs as SYSTEM twice a day and asks Windows for a
# shadow copy of C:. A shadow copy holds every file as it was at that moment and costs only the space of what
# changes afterwards. Agent's breaths run without administrator rights, so they can neither list nor delete
# shadow copies, nor edit this task. The command is written into the task itself and not into a script file,
# because a script in a folder Agent can write to would be a way to run things as SYSTEM.
#
# What it does not do: survive the drive itself failing. That needs a copy on another drive.
# To undo:  Unregister-ScheduledTask "Agent snapshot"      (and: vssadmin delete shadows /for=C: /all)
param([int]$MaxGB = 150, [string]$Log = (Join-Path (Split-Path -Parent $PSScriptRoot) "state\snapshot-install.log"))
$ErrorActionPreference = "Stop"

function Write-Step([string]$Text) {
    $line = "{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $Text
    Write-Output $line
    if (Test-Path (Split-Path -Parent $Log)) { Add-Content -Path $Log -Value $line -Encoding utf8 }
}

$me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Output "This needs an administrator window. Nothing was changed."
    exit 1
}

$take = "`$r = Invoke-CimMethod -ClassName Win32_ShadowCopy -MethodName Create -Arguments @{Volume='C:\'}; exit `$r.ReturnValue"
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
    -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -Command `"$take`""
$triggers = @((New-ScheduledTaskTrigger -Daily -At "03:40"), (New-ScheduledTaskTrigger -Daily -At "15:40"))
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
Register-ScheduledTask -TaskName "Agent snapshot" -Action $action -Trigger $triggers -Principal $principal `
    -Settings $settings -Description "Shadow copy of C:, twice a day; out of Agent's reach" -Force | Out-Null
Write-Step "task registered"

$before = @(Get-CimInstance Win32_ShadowCopy).Count
Start-ScheduledTask -TaskName "Agent snapshot"
$deadline = (Get-Date).AddMinutes(5)
do { Start-Sleep -Seconds 3; $task = Get-ScheduledTask -TaskName "Agent snapshot" }
while ($task.State -eq "Running" -and (Get-Date) -lt $deadline)
$code = (Get-ScheduledTaskInfo -TaskName "Agent snapshot").LastTaskResult
$copies = @(Get-CimInstance Win32_ShadowCopy | Sort-Object InstallDate)
Write-Step "first run: result $code, shadow copies before $before, now $($copies.Count)"
if ($code -ne 0 -or $copies.Count -le $before) { Write-Step "FAILED: no new shadow copy was made"; exit 2 }

# The limit can only be set once a first copy exists. Oldest copies go first when it is reached.
& vssadmin.exe Resize ShadowStorage /For=C: /On=C: "/MaxSize=${MaxGB}GB" | Out-Null
Write-Step "space limit ${MaxGB} GB: vssadmin exit $LASTEXITCODE"

# Prove a file can be read back from the copy, and is the same as the live one.
$link = Join-Path $env:SystemRoot "Temp\agent-snapshot-check"
$sample = "Users\user\agent\identity\BOOT_IDENTITY.md"
cmd.exe /c mklink /d "$link" "$($copies[-1].DeviceObject)\" | Out-Null
try {
    $same = (Get-FileHash (Join-Path $link $sample)).Hash -eq (Get-FileHash (Join-Path "C:\" $sample)).Hash
    Write-Step "read back $sample from the copy: same as live = $same"
} finally { cmd.exe /c rmdir "$link" }
if (-not $same) { Write-Step "FAILED: the copy could not be read back"; exit 3 }
Write-Step "DONE: snapshots at 03:40 and 15:40 every day"
