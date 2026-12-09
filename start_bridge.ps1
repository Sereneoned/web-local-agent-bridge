param(
    [string]$Workspace = "",
    [int]$Port = 18765,
    [switch]$SandboxOnly,
    [switch]$NoShell,
    [switch]$LockWorkspace
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerPy = Join-Path $ScriptDir "bridge\server.py"

if ([string]::IsNullOrWhiteSpace($Workspace)) {
    Write-Host ""
    Write-Host "Web Local Agent Bridge" -ForegroundColor Cyan
    Write-Host "请输入要授权给网页端 AI 操作的本地工作目录（可直接把文件夹拖进此窗口，直接回车默认当前目录）:" -ForegroundColor Yellow
    $inputPath = Read-Host "Workspace"
    if ([string]::IsNullOrWhiteSpace($inputPath)) {
        $Workspace = (Get-Location).Path
    } else {
        $Workspace = $inputPath.Trim().Trim('"').Trim("'")
    }
}

if (-not (Test-Path -LiteralPath $Workspace -PathType Container)) {
    Write-Host "[ERROR] 目录不存在: $Workspace" -ForegroundColor Red
    exit 1
}

# Pre-create/read persistent token, sync into extension/local_defaults.js, and copy to clipboard
$TokenDir = Join-Path $env:USERPROFILE ".web_local_agent"
$TokenFile = Join-Path $TokenDir "bridge.token"
python -c "import json, sys; from pathlib import Path; sys.path.insert(0, r'$ScriptDir\bridge'); import server; tok = server.load_or_create_token(); Path(r'$ScriptDir\extension\local_defaults.js').write_text('// Auto-generated local defaults\nwindow.WLA_LOCAL_DEFAULTS = ' + json.dumps({'bridgeUrl': 'http://127.0.0.1:$Port', 'token': tok}) + ';\n', encoding='utf-8')"
if (Test-Path -LiteralPath $TokenFile) {
    $tok = (Get-Content -LiteralPath $TokenFile -Raw).Trim()
    if ($tok) {
        try {
            Set-Clipboard -Value $tok
            Write-Host "[OK] Bridge Token 已自动同步到扩展并复制到剪贴板！" -ForegroundColor Green
        } catch {
            # Ignore clipboard errors in headless sessions
        }
    }
}

$pyArgs = @($ServerPy, "--workspace", $Workspace, "--port", "$Port")
if (-not $SandboxOnly) { $pyArgs += "--full-access" }
if ($NoShell) { $pyArgs += "--no-shell" }
if ($LockWorkspace) { $pyArgs += "--lock-workspace" }

python @pyArgs
