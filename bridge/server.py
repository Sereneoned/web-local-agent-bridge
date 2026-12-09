"""Local HTTP Bridge Server v3.0 for Web Local Agent (Codex-Class Runtime).

Security guarantees:
- Binds strictly to 127.0.0.1 (never 0.0.0.0).
- Validates Host header against localhost/127.0.0.1 (blocks DNS rebinding).
- Rejects cross-origin requests from arbitrary websites (allows only chrome-extension://,
  https://chatgpt.com, or non-browser local clients without Origin).
- Constant-time X-Local-Agent-Token verification on all operational endpoints.

New v3.0 endpoints:
- GET  /live        : Lock-free real-time stdout/stderr tail of active foreground command
- POST /cancel      : Lock-free instant process-tree Kill for running foreground command
- GET  /tasks       : List running & recent background tasks
- POST /tasks/kill  : Terminate a background task by task_id
- GET  /file-base64 : Authenticated image/file fetch so Chrome can attach screenshots to the web chat
- POST /undo        : Supports scope="batch" (whole-batch Checkpoint rollback) or "single"
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hmac
import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from tasks import sanitize_and_compact_output
from tools import ALL_TOOLS, READ_ONLY_TOOLS, LocalWorkspaceEngine, SandboxError


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18765
MAX_BODY_BYTES = 12 * 1024 * 1024
MAX_ATTACH_BYTES = 10 * 1024 * 1024
MAX_BATCH_INLINE_BUDGET = 45000
MAX_LOG_BYTES = 2 * 1024 * 1024


class RotatingLogStream:
    """Thread-safe size-capped log writer (rotates bridge.log -> bridge.log.1 at 2 MB)."""

    def __init__(self, log_path: Path, max_bytes: int = MAX_LOG_BYTES) -> None:
        self.log_path = log_path
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.log_path, "a", encoding="utf-8", buffering=1)

    def write(self, s: str) -> int:
        if not s:
            return 0
        with self._lock:
            self._fh.write(s)
            try:
                if self._fh.tell() >= self.max_bytes:
                    self._fh.close()
                    backup = self.log_path.with_suffix(self.log_path.suffix + ".1")
                    if backup.exists():
                        backup.unlink()
                    self.log_path.replace(backup)
                    self._fh = open(self.log_path, "a", encoding="utf-8", buffering=1)
            except OSError:
                pass
        return len(s)

    def flush(self) -> None:
        with self._lock:
            try:
                self._fh.flush()
            except OSError:
                pass

    def close(self) -> None:
        with self._lock:
            try:
                self._fh.close()
            except OSError:
                pass


def _default_state_dir() -> Path:
    return Path.home() / ".web_local_agent"


def pick_folder_dialog(initial_dir: Path) -> Optional[str]:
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
        "$dlg.Description = '选择要授权给 Web Local Agent 的默认工作目录'; "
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


def _load_extra_origins() -> set[str]:
    raw = os.environ.get("WLA_ALLOWED_ORIGINS", "")
    return {item.strip().rstrip("/") for item in raw.split(",") if item.strip()}


def is_allowed_origin(origin: Optional[str]) -> bool:
    if not origin:
        return True
    norm = origin.strip().rstrip("/")
    if norm in DEFAULT_ALLOWED_WEB_ORIGINS or norm in _load_extra_origins():
        return True
    if norm.startswith("chrome-extension://") or norm.startswith("moz-extension://"):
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
        state_dir: Optional[Path] = None,
    ) -> None:
        kwargs: Dict[str, Any] = {
            "workspace_root": workspace,
            "allow_shell": allow_shell,
            "full_access": full_access,
        }
        if state_dir is not None:
            kwargs["state_dir"] = state_dir
        self.engine = LocalWorkspaceEngine(**kwargs)
        self.token = token
        self.lock_workspace = lock_workspace
        self.port = port
        self.lock = threading.Lock()


def _enforce_batch_budget(results: List[Dict[str, Any]], overflow_dir: Path, max_total: int = MAX_BATCH_INLINE_BUDGET) -> None:
    """Keep combined batch outputs within browser-safe budget, spilling huge items cleanly to disk."""
    total = sum(len(str(r.get("output", ""))) for r in results if r.get("ok"))
    if total <= max_total:
        return
    ok_items = [r for r in results if r.get("ok") and len(str(r.get("output", ""))) > 4000]
    if not ok_items:
        return
    per_cap = max(6000, (max_total - 4000) // len(ok_items))
    for r in ok_items:
        out = str(r.get("output", ""))
        if len(out) > per_cap:
            r["output"] = sanitize_and_compact_output(
                out,
                overflow_dir,
                max_inline_chars=per_cap,
                label=str(r.get("tool", "batch")),
            )


def make_handler(state: BridgeState):
    class BridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Silence high-frequency health/status/live polling to keep bridge.log concise
            if args and isinstance(args[0], str):
                req_line = args[0]
                if "GET /live " in req_line or "GET /status " in req_line or "GET /health " in req_line:
                    return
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
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/health":
                if not self._check_security(require_auth=False):
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "service": "web-local-agent-bridge", "version": "3.1.0"})
                return

            if path == "/live":
                # Lock-free live execution tail for real-time streaming logs in extension cards
                if not self._check_security(require_auth=True):
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, **state.engine.live_tracker.snapshot()})
                return

            if path == "/tasks":
                if not self._check_security(require_auth=True):
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "tasks": state.engine.task_manager.list_all()})
                return

            if path == "/status":
                if not self._check_security(require_auth=True):
                    return
                running_tasks = sum(1 for t in state.engine.task_manager.list_all() if t["running"])
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "version": "3.1.0",
                        "workspace": str(state.engine.workspace_root),
                        "workspace_name": state.engine.workspace_root.name or str(state.engine.workspace_root),
                        "recent_workspaces": state.engine.recent_workspaces(),
                        "allow_shell": state.engine.allow_shell,
                        "full_access": state.engine.full_access,
                        "lock_workspace": state.lock_workspace,
                        "undo_count": state.engine.undo_count(),
                        "checkpoint_count": state.engine.checkpoint_count(),
                        "running_tasks": running_tasks,
                        "mcp_servers": sorted(state.engine.mcp_hub.configs.keys()),
                        "tools_count": len(ALL_TOOLS),
                        "os": os.name,
                    },
                )
                return

            if path == "/file-base64":
                if not self._check_security(require_auth=True):
                    return
                qs = parse_qs(parsed.query)
                raw_path = (qs.get("path") or [""])[0]
                if not raw_path:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Missing path query param."})
                    return
                try:
                    target, _ = state.engine.resolve_safe_path(raw_path, allow_missing=False)
                    if not target.is_file():
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Not a file."})
                        return
                    data = target.read_bytes()
                    if len(data) > MAX_ATTACH_BYTES:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "File exceeds 10 MB attach limit."})
                        return
                    mime, _ = mimetypes.guess_type(str(target))
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "filename": target.name,
                            "mime": mime or "application/octet-stream",
                            "base64": base64.b64encode(data).decode("ascii"),
                        },
                    )
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown endpoint: {path}"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_security(require_auth=True):
                return
            path = urlparse(self.path).path

            # Lock-free instant cancel of foreground command/script
            if path == "/cancel":
                res = state.engine.live_tracker.cancel()
                self._send_json(HTTPStatus.OK, res)
                return

            body = self._read_json_body()
            if body is None:
                return

            if path == "/tasks/kill":
                tid = str(body.get("task_id", "")).strip()
                try:
                    msg = state.engine.task_manager.kill(tid)
                    self._send_json(HTTPStatus.OK, {"ok": True, "message": msg})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            if path == "/tool":
                tool_name = str(body.get("tool", "")).strip()
                args = body.get("args") if isinstance(body.get("args"), dict) else {}
                with state.lock:
                    state.engine.begin_checkpoint()
                    try:
                        result = state.engine.execute(tool_name, args)
                    finally:
                        state.engine.end_checkpoint()
                self._send_json(HTTPStatus.OK, result)
                return

            if path == "/batch":
                calls = body.get("calls")
                if not isinstance(calls, list) or not calls:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "`calls` must be a non-empty list."})
                    return
                normalized = [
                    (str(item.get("tool", "")).strip(), item.get("args") if isinstance(item.get("args"), dict) else {})
                    for item in calls[:30]
                    if isinstance(item, dict)
                ]
                results: List[Dict[str, Any]] = []
                with state.lock:
                    state.engine.begin_checkpoint()
                    try:
                        i = 0
                        n = len(normalized)
                        while i < n:
                            if state.engine.live_tracker.cancelled:
                                break
                            # Batch consecutive read-only tools concurrently for ~2-4x faster exploration!
                            if normalized[i][0] in READ_ONLY_TOOLS:
                                j = i
                                while j < n and normalized[j][0] in READ_ONLY_TOOLS:
                                    j += 1
                                run_slice = normalized[i:j]
                                if len(run_slice) >= 2:
                                    state.engine.live_tracker.begin(
                                        "parallel_read",
                                        f"{len(run_slice)} read tools concurrently",
                                    )
                                    try:
                                        with ThreadPoolExecutor(max_workers=min(6, len(run_slice))) as pool:
                                            futs = [
                                                pool.submit(state.engine.execute, t_name, t_args, track_live=False)
                                                for t_name, t_args in run_slice
                                            ]
                                            for fut in futs:
                                                results.append(fut.result())
                                    finally:
                                        state.engine.live_tracker.finish()
                                else:
                                    t_name, t_args = run_slice[0]
                                    results.append(state.engine.execute(t_name, t_args))
                                i = j
                            else:
                                t_name, t_args = normalized[i]
                                results.append(state.engine.execute(t_name, t_args))
                                i += 1
                    finally:
                        state.engine.end_checkpoint()

                _enforce_batch_budget(results, state.engine.overflow_dir, MAX_BATCH_INLINE_BUDGET)
                self._send_json(HTTPStatus.OK, {"ok": True, "results": results})
                return

            if path == "/undo":
                scope = str(body.get("scope", "batch") or "batch").strip().lower()
                with state.lock:
                    result = state.engine.undo_last(scope=scope)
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
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "workspace": str(resolved),
                            "workspace_name": resolved.name or str(resolved),
                            "recent_workspaces": state.engine.recent_workspaces(),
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
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "workspace": str(resolved),
                            "workspace_name": resolved.name or str(resolved),
                            "recent_workspaces": state.engine.recent_workspaces(),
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
    state_dir: Optional[Path] = None,
) -> tuple[ThreadingHTTPServer, BridgeState]:
    resolved_token = load_or_create_token(token)
    state = BridgeState(
        workspace=Path(workspace),
        token=resolved_token,
        allow_shell=allow_shell,
        full_access=full_access,
        lock_workspace=lock_workspace,
        port=port,
        state_dir=state_dir,
    )
    server = ThreadingHTTPServer((DEFAULT_HOST, port), make_handler(state))
    state.port = int(server.server_address[1])
    return server, state


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Web Local Agent Bridge Server v3.1")
    parser.add_argument("--workspace", "-w", default=os.getcwd())
    parser.add_argument("--port", "-p", type=int, default=DEFAULT_PORT)
    parser.add_argument("--token", default=None)
    parser.add_argument("--no-shell", action="store_true")
    parser.add_argument("--full-access", action="store_true")
    parser.add_argument("--lock-workspace", action="store_true")
    parser.add_argument("--quiet-token", action="store_true")
    parser.add_argument("--log-file", default=None)
    args = parser.parse_args(argv)

    log_target = args.log_file
    if not log_target and (sys.stdout is None or sys.stderr is None):
        state_dir = _default_state_dir()
        state_dir.mkdir(parents=True, exist_ok=True)
        log_target = str(state_dir / "bridge.log")
    if log_target:
        rot = RotatingLogStream(Path(log_target), max_bytes=MAX_LOG_BYTES)
        sys.stdout = rot  # type: ignore[assignment]
        sys.stderr = rot  # type: ignore[assignment]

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
    print("  Web Local Agent Bridge v3.1 is running (127.0.0.1 ONLY)")
    print("=" * 68)
    print(f"  Bridge URL : http://{DEFAULT_HOST}:{state.port}")
    print(f"  Workspace  : {state.engine.workspace_root}")
    print(f"  Access Mode: {'FULL-ACCESS (all drives + OS seatbelt)' if state.engine.full_access else 'WORKSPACE SANDBOX'}")
    print(f"  Tools      : {len(ALL_TOOLS)} | MCPs: {', '.join(sorted(state.engine.mcp_hub.configs.keys())) or 'none'}")
    token_display = f"{state.token[:4]}...{state.token[-4:]} (masked)" if args.quiet_token else state.token
    print(f"  Auth Token : {token_display}")
    print("=" * 68)
    sys.stdout.flush()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[bridge] Shutting down...")
    finally:
        state.engine.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
