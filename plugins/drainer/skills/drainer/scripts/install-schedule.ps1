# install-schedule.ps1 - register (or remove) the ~5-min Scheduled Task that starts the keeper and
# restarts it whenever it has exited (it ignores a start while one is running).
#
# This is the ONLY PowerShell in the keeper, and you run it BY HAND once (not from a Claude session),
# after the manual tryout is trusted. It registers a Windows Scheduled Task that runs the Python
# poller every N minutes.
#
#   powershell -File install-schedule.ps1 -RepoDir C:/Users/russe/Dev/rrrutledge/personal-ai-pod [-IntervalMinutes 5]
#   powershell -File install-schedule.ps1 -RepoDir C:/Users/russe/Dev/rrrutledge/personal-ai-pod -Remove
#
# Runs as your interactive logon (LogonType Interactive), so the poller runs under your own user
# profile and credentials.

param(
    [Parameter(Mandatory = $true)][string]$RepoDir,
    [int]$IntervalMinutes = 5,
    [switch]$Remove
)

$TaskName = 'DrainerKeeper'

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed scheduled task '$TaskName'."
    return
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

$action = & (Join-Path $scriptDir 'New-DrainerTaskAction.ps1') -Mode poller -RepoDir $RepoDir

$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)

# Priority 4 is normal priority. A task with no priority set runs at 7 (below normal CPU, low I/O and
# memory priority), which slowed dispatch passes to a crawl whenever another process held the disk.
# Every process the keeper starts inherits its priority.
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -Priority 4

# Run as Russell's interactive logon. Background worker sessions need no desktop; the interactive
# logon is what runs the task under his user profile and credentials (his Claude login, plugin
# installs, and user environment).
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal `
    -Description "Drainer continuous keeper - starts the keeper every $IntervalMinutes min if it is not running." `
    -Force | Out-Null

Write-Host "Registered '$TaskName': starts the keeper (python run-poller.py --repo $RepoDir) every $IntervalMinutes min when it is not running."
Write-Host "Remove with:  install-schedule.ps1 -RepoDir $RepoDir -Remove"
