param(
    [string]$Workspace = "$env:USERPROFILE",
    [int]$Port = 18765,
    [switch]$SandboxOnly,
    [switch]$NoShell
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerPy = Join-Path $ScriptDir "bridge\server.py"
$StateDir = Join-Path $env:USERPROFILE ".web_local_agent"
New-Item -ItemType Directory -Path $StateDir -Force | Out-Null
$PidFile = Join-Path $StateDir "bridge.pid"
$LogFile = Join-Path $StateDir "bridge.log"

function Test-BridgePort([int]$p) {
    $tcp = $null
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $iar = $tcp.BeginConnect("127.0.0.1", $p, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(300, $false)
        if ($ok -and $tcp.Connected) {
            $tcp.EndConnect($iar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        if ($tcp) { $tcp.Dispose() }
    }
}

if (Test-BridgePort $Port) {
    Write-Host "[OK] Web Local Agent Bridge is already listening on 127.0.0.1:$Port" -ForegroundColor Green
    exit 0
}

# Sync persistent token into extension/local_defaults.js
$syncCode = @"
import json, sys
from pathlib import Path
sys.path.insert(0, r'$ScriptDir\bridge')
import server
tok = server.load_or_create_token()
Path(r'$ScriptDir\extension\local_defaults.js').write_text(
    '// Auto-generated local defaults\nwindow.WLA_LOCAL_DEFAULTS = ' + json.dumps({
        'bridgeUrl': 'http://127.0.0.1:$Port',
        'token': tok,
        'autoRunRead': True,
        'autoRunWrite': True,
        'autoRunExec': True,
        'autoSubmit': True,
        'maxAutoSteps': 50,
    }) + ';\n',
    encoding='utf-8',
)
"@
$syncCode | python -

$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
if (-not $pyw) {
    $pyExe = (Get-Command python.exe | Select-Object -ExpandProperty Source)
    $candidate = Join-Path (Split-Path -Parent $pyExe) "pythonw.exe"
    $pyw = if (Test-Path -LiteralPath $candidate) { $candidate } else { $pyExe }
}

$argList = @("`"$ServerPy`"", "--workspace", "`"$Workspace`"", "--port", "$Port", "--quiet-token", "--log-file", "`"$LogFile`"")
if (-not $SandboxOnly) { $argList += "--full-access" }
if ($NoShell) { $argList += "--no-shell" }

$proc = Start-Process -FilePath $pyw -ArgumentList $argList -WindowStyle Hidden -PassThru
$proc.Id | Set-Content -LiteralPath $PidFile -Encoding ASCII

$ready = $false
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Milliseconds 250
    if (Test-BridgePort $Port) {
        $ready = $true
        break
    }
}

if (-not $ready) {
    Write-Host "[ERROR] Bridge failed to start. Check log: $LogFile" -ForegroundColor Red
    exit 1
}

Write-Host "[OK] Detached Bridge started (PID=$($proc.Id)) on http://127.0.0.1:$Port (log: $LogFile)" -ForegroundColor Green
