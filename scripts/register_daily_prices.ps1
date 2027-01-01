# Registers the daily price-sync as a Windows Scheduled Task (weekdays 18:30).
# Run once from the repo root:  powershell -ExecutionPolicy Bypass -File scripts\register_daily_prices.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"
$script = Join-Path $root "scripts\run_daily_prices.ps1"

$taskName = "MiniAladdin-DailyPrices"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`"" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 6:30PM
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopOnIdleEnd

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Description "Mini Aladdin daily NSE/BSE/AMFI price sync" -Force | Out-Null
Write-Host "Registered scheduled task: $taskName (weekdays 18:30)"
