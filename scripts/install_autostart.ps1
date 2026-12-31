# Register (or refresh) the two tasks: the body at logon, and the pilot light every 5 minutes.
# Run as the interactive user. Both are created DISABLED; enable them at the wake:
#   Enable-ScheduledTask "Agent body"; Enable-ScheduledTask "Agent pilot light"; Start-ScheduledTask "Agent body"
$Runtime = Split-Path -Parent $PSScriptRoot
$Start = Join-Path $Runtime "scripts\start.ps1"
$Pilot = Join-Path $Runtime "scripts\pilot_light.ps1"

$bodyAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Start`"" -WorkingDirectory $Runtime
$bodyTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$bodyTrigger.Delay = "PT1M"
$bodySettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "Agent body" -Action $bodyAction -Trigger $bodyTrigger -Settings $bodySettings -Description "Starts Agent's body at logon (agent-runtime\scripts\start.ps1). One instance only." -Force | Out-Null

$pilotAction = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$Pilot`"" -WorkingDirectory $Runtime
$pilotTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
$pilotSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -MultipleInstances IgnoreNew -StartWhenAvailable
Register-ScheduledTask -TaskName "Agent pilot light" -Action $pilotAction -Trigger $pilotTrigger -Settings $pilotSettings -Description "Every 5 minutes: restart Agent's body if it is dead or hung (agent-runtime\scripts\pilot_light.ps1)." -Force | Out-Null

if ($args -notcontains "-Enable") {
    Disable-ScheduledTask -TaskName "Agent body" | Out-Null
    Disable-ScheduledTask -TaskName "Agent pilot light" | Out-Null
}
Get-ScheduledTask -TaskName "Agent body", "Agent pilot light" | Select-Object TaskName, State
