param(
  [string]$TaskName = "FalaynEmailTickWorker",
  [string]$ProjectDir = "C:\Users\joshm\OneDrive\Desktop\falaynemailtool",
  [string]$PythonExe = "C:\Users\joshm\AppData\Local\Programs\Python\Python311\python.exe",
  [int]$IntervalSeconds = 60
)

$action = New-ScheduledTaskAction -Execute $PythonExe -Argument "manage.py run_tick_worker --interval $IntervalSeconds" -WorkingDirectory $ProjectDir
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -RunLevel Highest -Force | Out-Null
Write-Host "Scheduled task '$TaskName' registered."
