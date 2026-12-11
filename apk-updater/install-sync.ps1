# MiXX-E: забирать свежие APK с ноутбука-сервера раз в час (Планировщик Windows).
# Запуск в PowerShell из папки apk-updater:  .\install-sync.ps1 -Server http://100.x.y.z:8088
param([Parameter(Mandatory=$true)][string]$Server)
$ErrorActionPreference = 'Stop'
$configPath = Join-Path $PSScriptRoot 'config.json'
$config = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
$python = $config.python_path
if (-not $python -or -not (Test-Path -LiteralPath $python)) { $python = (Get-Command python -ErrorAction Stop).Source }
$sync = Join-Path $PSScriptRoot 'sync_from_server.py'
& $python $sync --server $Server --config $configPath --local
if ($LASTEXITCODE -eq 2) { throw 'Синхронизация не выполнена: проверьте адрес сервера и Tailscale' }
$pythonWindowless = Join-Path (Split-Path $python) 'pythonw.exe'
if (Test-Path -LiteralPath $pythonWindowless) { $python = $pythonWindowless }
$arguments = '"' + $sync + '" --server "' + $Server + '" --config "' + $configPath + '" --local'
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(10) -RepetitionInterval (New-TimeSpan -Hours 1)
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 55) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'MiXX-E APK Sync' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Hourly copy of verified APK files from the MiXX-E home server' -Force | Select-Object TaskName,State
# Старое задание качало APK прямо на ПК; теперь это делает сервер, иначе две копии спорят за папку current.
$old = Get-ScheduledTask -TaskName 'MiXX-E APK AutoUpdater' -ErrorAction SilentlyContinue
if ($old) { Disable-ScheduledTask -TaskName 'MiXX-E APK AutoUpdater' | Select-Object TaskName,State; Write-Host 'Старое задание MiXX-E APK AutoUpdater отключено (не удалено).' }
