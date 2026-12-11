$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$config = Get-Content -LiteralPath .\config.json -Raw -Encoding UTF8 | ConvertFrom-Json
$python = $config.python_path
if (-not $python -or -not (Test-Path -LiteralPath $python)) { $python = (Get-Command python -ErrorAction Stop).Source }
& $python .\updater.py --config .\config.json
exit $LASTEXITCODE
