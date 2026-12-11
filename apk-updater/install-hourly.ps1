$ErrorActionPreference = 'Stop'
$configPath = Join-Path $PSScriptRoot 'config.json'
$config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
$python = $config.python_path
if (-not $python -or -not (Test-Path -LiteralPath $python)) { $python = (Get-Command python -ErrorAction Stop).Source }
$updater = Join-Path $PSScriptRoot 'updater.py'
& $python $updater --config $configPath --check-config
if ($LASTEXITCODE -ne 0) { throw 'Configuration check failed' }
$taskName = 'MiXX-E APK AutoUpdater'
$arguments = '"' + $updater + '" --config "' + $configPath + '" --once'
$pythonWindowless = Join-Path (Split-Path $python) 'pythonw.exe'
if (Test-Path -LiteralPath $pythonWindowless) { $python = $pythonWindowless }
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    if ($existing.Actions.Arguments -ne $arguments) { throw 'Existing task has a different path; refusing to replace it' }
}
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddHours(1) -RepetitionInterval (New-TimeSpan -Hours 1)
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 55) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Hourly verification and update of configured MiXX-E APK files' -Force | Select-Object TaskName,State
