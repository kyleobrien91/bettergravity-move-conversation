<#
.SYNOPSIS
    Installs and starts a Windows Scheduled Task (with Startup shortcut fallback)
    for the BetterGravity Move Conversation local bridge.
.PARAMETER TaskName
    Name of the Windows Scheduled Task to register.
#>
[CmdletBinding()]
param(
    [string]$TaskName = "BetterGravity-MoveConversation-Bridge"
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$bridgePath = Join-Path $scriptDir "move_bridge.py"
if (-not (Test-Path $bridgePath)) {
    throw "Could not find move_bridge.py at $bridgePath"
}

$pythonwCmd = Get-Command pythonw -ErrorAction SilentlyContinue
$pythonExe = if ($pythonwCmd) { $pythonwCmd.Source } else { (Get-Command python -ErrorAction Stop).Source }

try {
    $action = New-ScheduledTaskAction -Execute $pythonExe -Argument "`"$bridgePath`""
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 0)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description "Starts the BetterGravity Move Conversation local bridge on login" -Force | Out-Null
    Start-ScheduledTask -TaskName $TaskName
    Write-Host "Scheduled task '$TaskName' installed and started."
} catch {
    Write-Warning "Could not register Scheduled Task ($($_.Exception.Message)). Falling back to Startup folder shortcut."
    $startupDir = [Environment]::GetFolderPath("Startup")
    $shortcutPath = Join-Path $startupDir "$TaskName.lnk"
    $ws = New-Object -ComObject WScript.Shell
    $sc = $ws.CreateShortcut($shortcutPath)
    $sc.TargetPath = $pythonExe
    $sc.Arguments = "`"$bridgePath`""
    $sc.WindowStyle = 7
    $sc.Save()
    Start-Process -FilePath $pythonExe -ArgumentList "`"$bridgePath`"" -WindowStyle Hidden
    Write-Host "Startup shortcut created at '$shortcutPath' and bridge started."
}
