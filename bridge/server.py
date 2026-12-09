"""Local HTTP Bridge server for Web Local Agent.

Security guarantees:
- Binds strictly to 127.0.0.1 (never 0.0.0.0).
- Validates Host header against localhost/127.0.0.1 (blocks DNS rebinding).
- Rejects cross-origin requests from arbitrary websites (allows only chrome-extension://,
  configured web AI chat origins, or non-browser local clients without Origin).
- Requires constant-time verified X-Local-Agent-Token on all mutating/data endpoints.
- Confines all filesystem operations to a single workspace directory (symlink-safe).
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from tools import LocalWorkspaceEngine, SandboxError


def pick_folder_dialog(initial_dir: Path) -> Optional[str]:
    """Open a native Windows folder selection dialog so user can pick workspace with 1 click."""
    if os.name != "nt":
        return None
    ps = shutil.which("powershell.exe") or shutil.which("pwsh")
    if not ps:
        return None
    escaped = str(initial_dir).replace("'", "''")
    script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$dlg.Description = '选择要授权给 Web Local Agent 的工作目录'; "
        "$dlg.UseDescriptionForTitle = $true; "
        f"if (Test-Path -LiteralPath '{escaped}') {{ $dlg.SelectedPath = '{escaped}' }}; "
        "$owner = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true }; "
        "$res = $dlg.ShowDialog($owner); "
        "$owner.Dispose(); "
        "if ($res -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.SelectedPath }"
    )
    proc = subprocess.run(
        [ps, "-NoProfile", "-STA", "-Command", script],
        capture_output=True,
        timeout=120,
        check=False,
    )
    chosen = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    return chosen or None


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18765
MAX_BODY_BYTES = 8 * 1024 * 1024  # 8 MB max tool payload


def _default_state_dir() -> Path:
    return Path.home() / ".web_local_agent"


def load_or_create_token(explicit_token: Optional[str] = None) -> str:
    if explicit_token:
        return explicit_token.strip()
    state_dir = _default_state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    token_file = state_dir / "bridge.token"
    if token_file.exists():
        existing = token_file.read_text(encoding="utf-8").strip()
        if len(existing) >= 24:
            return existing
    token = secrets.token_urlsafe(32)
    token_file.write_text(token, encoding="utf-8")
    try:
        os.chmod(token_file, 0o600)
    except OSError:
        pass
    return token


DEFAULT_ALLOWED_WEB_ORIGINS = {
    "https://chatgpt.com",
    "https://chat.openai.com",
    "https://claude.ai",
    "https://gemini.google.com",
    "https://chat.deepseek.com",
    "https://kimi.moonshot.cn",
    "https://www.kimi.com",
    "https://chat.qwen.ai",
    "https://grok.com",
    "https://perplexity.ai",
    "https://www.perplexity.ai",
    "https://poe.com",
}


def is_allowed_origin(origin: Optional[str], extra_origins: Optional[set[str]] = None) -> bool:
    if not origin:
        return True
    if origin in DEFAULT_ALLOWED_WEB_ORIGINS:
        return True
    if extra_origins and origin in extra_origins:
        return True
    if origin.startswith("chrome-extension://") or origin.startswith("moz-extension://"):
        return True
    return False


def is_allowed_host(host_header: Optional[str], port: int) -> bool:
    if not host_header:
        return False
    allowed = {
        f"127.0.0.1:{port}",
        f"localhost:{port}",
        "127.0.0.1",
        "localhost",
    }
    return host_header.strip().lower() in allowed


class BridgeState:
    def __init__(
        self,
        workspace: Path,
        token: str,
        *,
        allow_shell: bool = True,
        full_access: bool = False,
        lock_workspace: bool = False,
        port: int = DEFAULT_PORT,
    ) -> None:
        self.engine = LocalWorkspaceEngine(
            workspace_root=workspace,
            allow_shell=allow_shell,
            full_access=full_access,
        )
        self.token = token
        self.lock_workspace = lock_workspace
        self.port = port
        self.lock = threading.Lock()


def make_handler(state: BridgeState):
    class BridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep logs concise and never print tokens
            sys.stderr.write(f"[bridge] {self.address_string()} - {fmt % args}\n")

        def _check_security(self, *, require_auth: bool = True) -> bool:
            if not is_allowed_host(self.headers.get("Host"), state.port):
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Invalid Host header."})
                return False

            origin = self.headers.get("Origin")
            if not is_allowed_origin(origin):
                self._send_json(
                    HTTPStatus.FORBIDDEN,
                    {"ok": False, "error": f"Origin not allowed: {origin}"},
                )
                return False

            if require_auth:
                provided = (self.headers.get("X-Local-Agent-Token") or "").strip()
                if not provided or not hmac.compare_digest(provided, state.token):
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"ok": False, "error": "Invalid or missing X-Local-Agent-Token."},
                    )
                    return False
            return True

        def _send_json(self, status: HTTPStatus, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(int(status))
            origin = self.headers.get("Origin")
            if origin and is_allowed_origin(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Local-Agent-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> Optional[Dict[str, Any]]:
            length_str = self.headers.get("Content-Length") or "0"
            try:
                length = int(length_str)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid Content-Length."})
                return None
            if length < 0 or length > MAX_BODY_BYTES:
                self._send_json(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    {"ok": False, "error": f"Request body exceeds {MAX_BODY_BYTES} bytes."},
                )
                return None
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Invalid JSON: {exc}"})
                return None
            if not isinstance(data, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "JSON body must be an object."})
                return None
            return data

        def do_OPTIONS(self) -> None:  # noqa: N802
            if not self._check_security(require_auth=False):
                return
            self.send_response(int(HTTPStatus.NO_CONTENT))
            origin = self.headers.get("Origin")
            if origin and is_allowed_origin(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Local-Agent-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/health":
                if not self._check_security(require_auth=False):
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "service": "web-local-agent-bridge"})
                return

            if path == "/status":
                if not self._check_security(require_auth=True):
                    return
                with state.lock:
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "workspace": str(state.engine.workspace_root),
                            "workspace_name": state.engine.workspace_root.name or str(state.engine.workspace_root),
                            "allow_shell": state.engine.allow_shell,
                            "full_access": state.engine.full_access,
                            "lock_workspace": state.lock_workspace,
                            "undo_count": len(state.engine.backups),
                            "tools_count": 16,
                            "os": os.name,
                        },
                    )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown endpoint: {path}"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_security(require_auth=True):
                return
            path = urlparse(self.path).path
            body = self._read_json_body()
            if body is None:
                return

            if path == "/tool":
                tool_name = str(body.get("tool", "")).strip()
                args = body.get("args") if isinstance(body.get("args"), dict) else {}
                with state.lock:
                    result = state.engine.execute(tool_name, args)
                self._send_json(HTTPStatus.OK, result)
                return

            if path == "/batch":
                calls = body.get("calls")
                if not isinstance(calls, list) or not calls:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "`calls` must be a non-empty list."})
                    return
                results = []
                with state.lock:
                    for item in calls[:20]:
                        if not isinstance(item, dict):
                            continue
                        t_name = str(item.get("tool", "")).strip()
                        t_args = item.get("args") if isinstance(item.get("args"), dict) else {}
                        results.append(state.engine.execute(t_name, t_args))
                self._send_json(HTTPStatus.OK, {"ok": True, "results": results})
                return

            if path == "/undo":
                with state.lock:
                    result = state.engine.undo_last()
                self._send_json(HTTPStatus.OK, result)
                return

            if path == "/pick-workspace":
                if state.lock_workspace:
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Workspace switching is locked (--lock-workspace)."},
                    )
                    return
                with state.lock:
                    curr = state.engine.workspace_root
                try:
                    chosen = pick_folder_dialog(curr)
                except subprocess.TimeoutExpired:
                    self._send_json(HTTPStatus.OK, {"ok": False, "cancelled": True, "error": "文件夹选择超时"})
                    return
                if not chosen:
                    self._send_json(HTTPStatus.OK, {"ok": False, "cancelled": True, "error": "已取消选择"})
                    return
                try:
                    with state.lock:
                        resolved = state.engine.set_workspace(chosen)
                        state.engine.backups.clear()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "workspace": str(resolved),
                            "workspace_name": resolved.name or str(resolved),
                        },
                    )
                except SandboxError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            if path == "/mode":
                if state.lock_workspace:
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Mode switching is locked (--lock-workspace)."},
                    )
                    return
                if "full_access" in body:
                    with state.lock:
                        state.engine.full_access = bool(body["full_access"])
                with state.lock:
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "full_access": state.engine.full_access,
                            "allow_shell": state.engine.allow_shell,
                        },
                    )
                return

            if path == "/workspace":
                if state.lock_workspace:
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Workspace switching is locked (--lock-workspace)."},
                    )
                    return
                new_path = str(body.get("workspace", "")).strip()
                if not new_path:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing `workspace` path."})
                    return
                try:
                    with state.lock:
                        resolved = state.engine.set_workspace(new_path)
                        state.engine.backups.clear()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "workspace": str(resolved),
                            "workspace_name": resolved.name or str(resolved),
                        },
                    )
                except SandboxError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown endpoint: {path}"})

    return BridgeHandler


def create_server(
    workspace: str | Path,
    *,
    port: int = DEFAULT_PORT,
    token: Optional[str] = None,
    allow_shell: bool = True,
    full_access: bool = False,
    lock_workspace: bool = False,
) -> tuple[ThreadingHTTPServer, BridgeState]:
    resolved_token = load_or_create_token(token)
    state = BridgeState(
        workspace=Path(workspace),
        token=resolved_token,
        allow_shell=allow_shell,
        full_access=full_access,
        lock_workspace=lock_workspace,
        port=port,
    )
    server = ThreadingHTTPServer((DEFAULT_HOST, port), make_handler(state))
    # Update actual bound port (useful when port=0 in tests)
    state.port = int(server.server_address[1])
    return server, state


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Web Local Agent Security Bridge Server v2.0")
    parser.add_argument(
        "--workspace",
        "-w",
        default=os.getcwd(),
        help="Default working directory (defaults to current working directory).",
    )
    parser.add_argument("--port", "-p", type=int, default=DEFAULT_PORT, help=f"Localhost port (default: {DEFAULT_PORT}).")
    parser.add_argument("--token", default=None, help="Explicit shared secret token (otherwise persisted in ~/.web_local_agent/bridge.token).")
    parser.add_argument("--no-shell", action="store_true", help="Disable run_command and run_python tools.")
    parser.add_argument("--full-access", action="store_true", help="Allow accessing absolute paths across all local drives (OS system paths still protected from destructive writes).")
    parser.add_argument("--lock-workspace", action="store_true", help="Disallow switching workspace or mode from the browser panel.")
    parser.add_argument("--quiet-token", action="store_true", help="Do not print plaintext auth token to stdout.")
    parser.add_argument("--log-file", default=None, help="Redirect stdout/stderr to a log file (auto-enabled under pythonw.exe).")
    args = parser.parse_args(argv)

    # Under Windows pythonw.exe, sys.stdout/sys.stderr are None — redirect safely to log file
    log_target = args.log_file
    if not log_target and (sys.stdout is None or sys.stderr is None):
        state_dir = _default_state_dir()
        state_dir.mkdir(parents=True, exist_ok=True)
        log_target = str(state_dir / "bridge.log")
    if log_target:
        log_path = Path(log_target)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stdout = log_fh
        sys.stderr = log_fh

    try:
        server, state = create_server(
            args.workspace,
            port=args.port,
            token=args.token,
            allow_shell=not args.no_shell,
            full_access=args.full_access,
            lock_workspace=args.lock_workspace,
        )
    except SandboxError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    print("=" * 68)
    print("  Web Local Agent Bridge v2.0 is running (127.0.0.1 ONLY)")
    print("=" * 68)
    print(f"  Bridge URL : http://{DEFAULT_HOST}:{state.port}")
    print(f"  Workspace  : {state.engine.workspace_root}")
    print(f"  Access Mode: {'FULL-ACCESS (all drives + OS seatbelt)' if state.engine.full_access else 'WORKSPACE SANDBOX'}")
    print(f"  Shell/Py   : {'ENABLED' if state.engine.allow_shell else 'DISABLED'}")
    token_display = f"{state.token[:4]}...{state.token[-4:]} (masked; pre-synced to extension)" if args.quiet_token else state.token
    print(f"  Auth Token : {token_display}")
    print("=" * 68)
    print("  Press Ctrl+C to stop.\n")
    sys.stdout.flush()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[bridge] Shutting down...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
