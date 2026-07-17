$ErrorActionPreference = "Stop"
Set-Location "C:\Tools\gsc-monitor"
$logFile = "C:\Tools\gsc-monitor\monitor.log"
$timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
Add-Content -Path $logFile -Value "`n===== Run at $timestamp =====" -Encoding utf8
$output = & ".\.venv\Scripts\python.exe" monitor.py --resubmit 2>&1
$output | Out-String | Add-Content -Path $logFile -Encoding utf8
