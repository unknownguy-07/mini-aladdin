# Wrapper used by the Windows Scheduled Task.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"
$env:PYTHONPATH = Join-Path $root "src"
Set-Location $root
& $python -m mini_aladdin.sync_prices
exit $LASTEXITCODE
