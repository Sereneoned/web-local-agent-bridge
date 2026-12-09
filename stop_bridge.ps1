param([int]$Port = 18765)
Stop-ScheduledTask -TaskName "WebLocalAgentBridge" -ErrorAction SilentlyContinue
$PidFile = Join-Path $env:USERPROFILE ".web_local_agent\bridge.pid"
if (Test-Path -LiteralPath $PidFile) {
    $savedPid = (Get-Content -LiteralPath $PidFile -Raw).Trim()
    if ($savedPid -match '^\d+$') {
        Stop-Process -Id ([int]$savedPid) -Force -ErrorAction SilentlyContinue
        Write-Host "[OK] Stopped Bridge PID $savedPid" -ForegroundColor Yellow
    }
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
}
$conns = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
foreach ($c in $conns) {
    Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
    Write-Host "[OK] Stopped listening process PID $($c.OwningProcess) on port $Port" -ForegroundColor Yellow
}
