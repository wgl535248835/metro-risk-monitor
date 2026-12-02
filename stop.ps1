# Stop every running copy of app.py (and the demo watchdog), so only one instance can ever run.
$apps = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -like '*app.py*' }
foreach ($p in $apps) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }

$watchdogs = Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -like '*watchdog.ps1*' }
foreach ($p in $watchdogs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }

Start-Sleep -Milliseconds 800
$left = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -like '*app.py*' }
if ($left) {
    Write-Host "[WARN] Still running: PID $($left.ProcessId -join ',')"
} else {
    Write-Host "[OK] Server stopped. The public URL will show 502 until you start it again."
}
