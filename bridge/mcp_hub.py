"""Lightweight Universal Stdio MCP Client Hub for Web Local Agent Bridge v3.0.

Allows any web AI chat (via `mcp_list` and `mcp_call`) to invoke ANY local MCP server configured
in `bridge/mcp_servers.json` (e.g., local-desktop Windows UI Automation, chrome-devtools,
databases, GitHub, etc.) lazily on demand over JSON-RPC 2.0 stdio.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


class StdioMCPClient:
    """Minimal JSON-RPC 2.0 stdio client implementing the MCP initialize/tools protocol."""

    def __init__(self, name: str, config: Dict[str, Any]) -> None:
        self.name = name
        self.config = config
        self.proc: Optional[subprocess.Popen] = None
        self._req_id = 0
        self._pending: Dict[int, "queue.Queue[Dict[str, Any]]"] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._initialized = False
        self._tools_cache: Optional[List[Dict[str, Any]]] = None

    def _is_alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ensure_started(self, timeout: float = 20.0) -> None:
        if self._is_alive() and self._initialized:
            return
        with self._lock:
            if self._is_alive() and self._initialized:
                return
            self.close()
            cmd = self.config.get("command")
            args = self.config.get("args") or []
            if not cmd:
                raise RuntimeError(f"MCP server '{self.name}' missing `command` in mcp_servers.json.")
            env = os.environ.copy()
            for k, v in (self.config.get("env") or {}).items():
                env[str(k)] = str(v)

            self.proc = subprocess.Popen(
                [str(cmd), *[str(a) for a in args]],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            threading.Thread(target=self._reader_loop, daemon=True).start()

        # Perform MCP JSON-RPC initialize handshake
        init_res = self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "web-local-agent-bridge", "version": "3.0.0"},
            },
            timeout=timeout,
        )
        if "error" in init_res:
            raise RuntimeError(f"MCP initialize failed for '{self.name}': {init_res['error']}")
        self._notify("notifications/initialized", {})
        self._initialized = True

    def _reader_loop(self) -> None:
        proc = self.proc
        if not proc or not proc.stdout:
            return
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                # Support Content-Length framing if an older server emits LSP-style headers
                if line.lower().startswith("content-length:"):
                    try:
                        length = int(line.split(":", 1)[1].strip())
                        # Consume blank separator line
                        while True:
                            hdr = proc.stdout.readline()
                            if not hdr or hdr.strip() == b"":
                                break
                        payload = proc.stdout.read(length).decode("utf-8", errors="replace")
                        msg = json.loads(payload)
                    except Exception:
                        continue
                else:
                    if not line.startswith("{"):
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                msg_id = msg.get("id")
                if msg_id is not None:
                    with self._lock:
                        q = self._pending.get(int(msg_id))
                    if q is not None:
                        q.put(msg)
        except Exception:
            pass

    def _send_raw(self, obj: Dict[str, Any]) -> None:
        if not self.proc or not self.proc.stdin:
            raise RuntimeError(f"MCP server '{self.name}' stdin unavailable.")
        raw = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            self.proc.stdin.write(raw)
            self.proc.stdin.flush()

    def _notify(self, method: str, params: Dict[str, Any]) -> None:
        self._send_raw({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: Dict[str, Any], *, timeout: float = 30.0) -> Dict[str, Any]:
        with self._lock:
            self._req_id += 1
            rid = self._req_id
            q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=1)
            self._pending[rid] = q
        try:
            self._send_raw({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            try:
                return q.get(timeout=timeout)
            except queue.Empty as exc:
                raise TimeoutError(f"MCP request '{self.name}.{method}' timed out after {timeout}s.") from exc
        finally:
            with self._lock:
                self._pending.pop(rid, None)

    def list_tools(self, *, refresh: bool = False) -> List[Dict[str, Any]]:
        self.ensure_started()
        if self._tools_cache is not None and not refresh:
            return self._tools_cache
        res = self._request("tools/list", {}, timeout=20.0)
        if "error" in res:
            raise RuntimeError(f"tools/list error on '{self.name}': {res['error']}")
        tools = (res.get("result") or {}).get("tools") or []
        self._tools_cache = tools
        return tools

    def call_tool(self, tool_name: str, arguments: Dict[str, Any], *, timeout: float = 60.0) -> str:
        self.ensure_started()
        res = self._request(
            "tools/call",
            {"name": tool_name, "arguments": arguments or {}},
            timeout=timeout,
        )
        if "error" in res:
            raise RuntimeError(f"MCP error ({self.name}.{tool_name}): {res['error']}")
        result = res.get("result") or {}
        is_err = bool(result.get("isError"))
        content = result.get("content") or []
        parts: List[str] = []
        for item in content:
            if not isinstance(item, dict):
                parts.append(str(item))
                continue
            ctype = item.get("type")
            if ctype == "text":
                parts.append(str(item.get("text", "")))
            elif ctype == "image":
                parts.append(f"[image: {item.get('mimeType', 'image/png')}, base64_len={len(str(item.get('data', '')))}]")
            else:
                parts.append(json.dumps(item, ensure_ascii=False))
        joined = "\n".join(parts) if parts else json.dumps(result, ensure_ascii=False)
        if is_err:
            raise RuntimeError(f"MCP tool returned error ({self.name}.{tool_name}): {joined}")
        return joined

    def close(self) -> None:
        self._initialized = False
        self._tools_cache = None
        if self.proc is not None:
            for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
            try:
                self.proc.terminate()
                self.proc.wait(timeout=2)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None


class MCPHub:
    """Loads `bridge/mcp_servers.json` and manages lazy StdioMCPClient connections."""

    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path
        self.clients: Dict[str, StdioMCPClient] = {}
        self.configs: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.Lock()
        self.reload_config()

    def reload_config(self) -> None:
        if not self.config_path.is_file():
            self.configs = {}
            return
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        servers = data.get("mcpServers") if isinstance(data, dict) else {}
        self.configs = {
            k: v for k, v in (servers or {}).items() if isinstance(v, dict) and not v.get("disabled", False)
        }

    def list_servers_or_tools(self, server_name: Optional[str] = None) -> str:
        self.reload_config()
        if not self.configs:
            return f"No MCP servers configured. Add entries to {self.config_path}."

        if not server_name:
            lines = [f"Configured MCP Servers ({len(self.configs)}):"]
            for name, cfg in self.configs.items():
                desc = cfg.get("description") or Path(str(cfg.get("command", ""))).name
                lines.append(f"  - {name}: {desc}")
            lines.append("Call `mcp_list` with `<server>NAME</server>` to inspect a server's tools & parameters.")
            return "\n".join(lines)

        client = self._get_client(server_name)
        tools = client.list_tools()
        lines = [f"MCP Server '{server_name}' Tools ({len(tools)}):"]
        for t in tools:
            tname = t.get("name", "?")
            desc = (t.get("description") or "").splitlines()[0][:100]
            schema = t.get("inputSchema") or {}
            props = list((schema.get("properties") or {}).keys())
            req = set(schema.get("required") or [])
            param_str = ", ".join(f"{p}*" if p in req else p for p in props[:12])
            lines.append(f"  - {tname}({param_str}): {desc}")
        return "\n".join(lines)

    def _get_client(self, server_name: str) -> StdioMCPClient:
        name = server_name.strip()
        with self.lock:
            if name not in self.configs:
                self.reload_config()
            if name not in self.configs:
                avail = ", ".join(sorted(self.configs.keys())) or "(none)"
                raise KeyError(f"Unknown MCP server {name!r}. Available: {avail}")
            if name not in self.clients:
                self.clients[name] = StdioMCPClient(name, self.configs[name])
            return self.clients[name]

    def call(self, server_name: str, tool_name: str, arguments: Dict[str, Any], *, timeout: float = 60.0) -> str:
        client = self._get_client(server_name)
        return client.call_tool(tool_name, arguments, timeout=timeout)

    def shutdown_all(self) -> None:
        with self.lock:
            clients = list(self.clients.values())
            self.clients.clear()
        for c in clients:
            c.close()
