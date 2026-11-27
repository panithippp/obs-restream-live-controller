# Install / update the RERUN app on a Windows streaming PC (no admin needed).
# Safe defaults: standby + global dry-run. Run in PowerShell:
#   powershell -ExecutionPolicy Bypass -File install_windows.ps1            install + scheduled task
#   powershell -ExecutionPolicy Bypass -File install_windows.ps1 -NoTask    copy + init only
#   powershell -ExecutionPolicy Bypass -File install_windows.ps1 -Uninstall remove the task (keeps data)
param([switch]$NoTask, [switch]$Uninstall)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
$Src  = Join-Path $PSScriptRoot 'app'
$App  = Join-Path $env:USERPROFILE 'GrokOBS\app'
$Code = Join-Path $App 'code'
$Task = 'RERUN App'
if ($Uninstall) { Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue; 'task removed'; exit 0 }
$Py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $Py) { $Py = (Get-Command python.exe).Source -replace 'python.exe$','pythonw.exe' }
$PyCon = $Py -replace 'pythonw.exe$','python.exe'
New-Item -ItemType Directory -Force -Path $Code | Out-Null
if (Get-ChildItem $Code -ErrorAction SilentlyContinue) { Copy-Item $Code "$App\code.bak-$(Get-Date -Format yyyyMMddHHmmss)" -Recurse }
Copy-Item "$Src\*.py","$Src\gui.html","$Src\API.md" $Code -Force
New-Item -ItemType Directory -Force "$Code\stream_templates" | Out-Null
Copy-Item "$Src\stream_templates\*.json" "$Code\stream_templates" -Force
& $PyCon "$Code\rerun_app.py" --data $App init
# restrict the data folder (api_key, webhook_secret, config) to the current user
icacls $App /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" | Out-Null
if ($NoTask) { exit 0 }
$act  = New-ScheduledTaskAction -Execute $Py -Argument "`"$Code\rerun_app.py`" --data `"$App`" supervise" -WorkingDirectory $Code
$trg  = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$set  = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $Task -Action $act -Trigger $trg -Settings $set -Description 'RERUN livestream controller (supervisor restarts the engine)' -Force | Out-Null
Start-ScheduledTask -TaskName $Task
Start-Sleep 4
try { (Invoke-RestMethod http://127.0.0.1:8765/health) | ConvertTo-Json } catch { 'health check failed: ' + $_ }
"GUI: http://127.0.0.1:8765/   API key file: $App\api_key"
"Windows OBS websocket is often port 4456 on this PC: set it in GUI > ตั้งค่า or POST /config {""obs"":{""port"":4456}}"
