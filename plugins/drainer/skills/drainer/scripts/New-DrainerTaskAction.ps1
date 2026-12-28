# New-DrainerTaskAction.ps1 - Shared helper: the action every drainer Scheduled Task runs.
#
# The action runs the launcher under pythonw, which has no console, so no window opens when the task
# fires. Both install scripts register the action this returns.
#
# It also installs the version-independent launcher to a STABLE path outside the versioned plugin
# cache. The launcher resolves whichever drainer version is installed at run time, so routine plugin
# updates need no re-registration. -DryRun leaves that copy out.
#
# ASCII-only: Windows PowerShell 5.1 misparses UTF-8 punctuation (em-dashes, curly quotes).
#
# Usage:
#   $action = & (Join-Path $scriptDir 'New-DrainerTaskAction.ps1') -Mode poller -RepoDir $RepoDir

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('poller', 'digest')]
    [string]$Mode,
    [Parameter(Mandatory = $true)][string]$RepoDir,
    [switch]$DryRun
)

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

$stableDir = Join-Path $env:USERPROFILE '.claude\drainer'
$launcher = Join-Path $stableDir 'launch-drainer.py'
if (-not $DryRun) {
    if (-not (Test-Path $stableDir)) { New-Item -ItemType Directory -Path $stableDir -Force | Out-Null }
    Copy-Item -Path (Join-Path $scriptDir 'launch-drainer.py') -Destination $launcher -Force
}

# Find pythonw.exe with full path (Task Scheduler doesn't inherit user PATH)
$pythonw = & (Join-Path $scriptDir 'Find-Python.ps1') -Executable 'pythonw'

New-ScheduledTaskAction -Execute $pythonw `
    -Argument ('"' + $launcher + '" --mode ' + $Mode + ' --repo "' + $RepoDir + '"')
