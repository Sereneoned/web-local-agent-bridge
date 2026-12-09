"""Codex-class Full-Power Local Execution Engine for Web Local Agent Bridge (v3.0).

27 built-in tools across 4 layers:
  Read / Code Intel : list_dir, read_file, read_document, code_outline, project_context,
                      search_files, grep_text, system_info, web_fetch, ocr_image,
                      list_tasks, task_logs, mcp_list
  Write / Patch     : write_file, edit_file, apply_patch, delete_file, move_or_copy
                      (all write ops auto-record Batch Checkpoints + run 50ms Auto-Lint)
  Exec / Background : run_command, run_python, start_task, task_input, task_kill
                      (live streaming stdout + instant process-tree Kill + ANSI/overflow compaction)
  Desktop / MCP     : clipboard, open_path, screenshot, mcp_call
"""

from __future__ import annotations

import difflib
import fnmatch
import html as html_lib
import json
import locale
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from code_intel import (
    apply_unified_patch,
    auto_lint_file,
    generate_code_outline,
    get_project_context,
)
from mcp_hub import MCPHub
from ocr_win import run_windows_ocr
from session_shell import PersistentShellSession
from storage import (
    PersistentCheckpointStore,
    load_recent_workspaces,
    prune_stale_cache,
    record_recent_workspace,
)
from tasks import (
    BackgroundTaskManager,
    LiveRunTracker,
    kill_process_tree,
    sanitize_and_compact_output,
)


DEFAULT_IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "target",
    ".idea",
    ".vs",
    "$RECYCLE.BIN",
    "System Volume Information",
}

READ_ONLY_TOOLS = {
    "list_dir",
    "read_file",
    "read_document",
    "code_outline",
    "project_context",
    "search_files",
    "grep_text",
    "system_info",
    "web_fetch",
    "ocr_image",
    "list_tasks",
    "task_logs",
    "mcp_list",
}
WRITE_TOOLS = {
    "write_file",
    "edit_file",
    "apply_patch",
    "delete_file",
    "move_or_copy",
}
EXEC_TOOLS = {
    "run_command",
    "run_python",
    "start_task",
    "task_input",
    "task_kill",
    "clipboard",
    "open_path",
    "screenshot",
    "mcp_call",
}
ALL_TOOLS = READ_ONLY_TOOLS | WRITE_TOOLS | EXEC_TOOLS

MAX_READ_LINES = 5000
MAX_OUTPUT_CHARS = 120000
MAX_INLINE_EXEC_CHARS = 34000
MAX_LIST_ENTRIES = 1000
MAX_SEARCH_RESULTS = 400
MAX_COMMAND_TIMEOUT = 600
DEFAULT_COMMAND_TIMEOUT = 120

PROTECTED_SYSTEM_PREFIXES = (
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\programdata\\microsoft",
    "c:\\recovery",
    "c:\\$recycle.bin",
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/boot",
    "/sys",
    "/proc",
)

CATASTROPHIC_CMD_PATTERNS = [
    re.compile(r"(?i)\bformat\s+[a-z]:"),
    re.compile(r"(?i)\bdiskpart\b"),
    re.compile(r"(?i)\bbcdedit\b"),
    re.compile(r"(?i)\b(rd|rmdir)\s+(?:/[sq]\s+)+[\"']?[a-z]:\\?(?:windows\\?)?[\"']?(?:\s|$)"),
    re.compile(r"(?i)\bremove-item\b[^\n]*-[a-z]*recurse[^\n]*[\"']?[a-z]:\\?(?:windows\\?)?[\"']?(?:\s|$)"),
    re.compile(r"(?i)\brm\s+-[a-z]*r[a-z]*f[a-z]*\s+(/|/\*|~|[a-z]:/?)\s*$"),
    re.compile(r"(?i)\bdel\s+(?:/[fsq]\s+)+[\"']?[a-z]:\\windows"),
    re.compile(r"(?i)\breg\s+delete\s+hklm\\(system|software|sam|security)\b"),
]


@dataclass
class BackupRecord:
    timestamp: float
    action: str
    display_path: str
    abs_path: Path
    existed: bool
    previous_bytes: Optional[bytes]
    checkpoint_id: str = ""


class SandboxError(ValueError):
    """Raised when a requested path or command violates safety rules."""


class ToolExecutionError(RuntimeError):
    """Raised when a tool invocation fails cleanly with a model-readable error."""


def _is_binary_bytes(sample: bytes) -> bool:
    return bool(sample) and (b"\x00" in sample[:8192])


def _truncate_text(text: str, limit: int = MAX_OUTPUT_CHARS) -> Tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = int(limit * 0.68)
    tail = max(200, limit - head - 90)
    omitted = len(text) - head - tail
    truncated = (
        text[:head]
        + f"\n\n... [truncated {omitted} chars to protect context window] ...\n\n"
        + text[-tail:]
    )
    return truncated, True


def _decode_bytes(data: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", locale.getpreferredencoding(False) or "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _is_protected_system_path(resolved: Path) -> bool:
    norm = str(resolved).rstrip("\\/").lower()
    if len(norm) <= 2 and (norm.endswith(":") or norm in ("", "/")):
        return True
    for prefix in PROTECTED_SYSTEM_PREFIXES:
        p = prefix.lower()
        if norm == p or norm.startswith(p + "\\") or norm.startswith(p + "/"):
            return True
    return False


def _check_catastrophic_command(command: str) -> None:
    for pat in CATASTROPHIC_CMD_PATTERNS:
        if pat.search(command):
            raise SandboxError(
                f"Blocked potentially OS-destroying command matching safety rule: {command!r}"
            )


@dataclass
class LocalWorkspaceEngine:
    """v3.1 Codex-class execution engine (warm shell, persistent checkpoints, fuzzy edit, git grep)."""

    workspace_root: Path
    allow_shell: bool = True
    full_access: bool = False
    state_dir: Path = field(default_factory=lambda: Path.home() / ".web_local_agent")
    mcp_config_path: Optional[Path] = None

    def __post_init__(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        prune_stale_cache(self.state_dir, max_age_days=7)
        self.overflow_dir = self.state_dir / "outputs"
        self.live_tracker = LiveRunTracker()
        self.task_manager = BackgroundTaskManager(self.state_dir)
        self.checkpoints = PersistentCheckpointStore(self.state_dir)
        default_mcp = Path(__file__).resolve().parent / "mcp_servers.json"
        self.mcp_hub = MCPHub(self.mcp_config_path or default_mcp)
        self._active_checkpoint_id: Optional[str] = None
        self.shell_session: Optional[PersistentShellSession] = None
        self.set_workspace(self.workspace_root)

    def set_workspace(self, new_root: str | Path) -> Path:
        root = Path(os.path.expandvars(str(new_root))).expanduser()
        if not root.exists():
            raise SandboxError(f"Workspace path does not exist: {root}")
        if not root.is_dir():
            raise SandboxError(f"Workspace path is not a directory: {root}")
        self.workspace_root = root.resolve(strict=True)
        record_recent_workspace(self.state_dir, self.workspace_root)
        if self.shell_session is None:
            self.shell_session = PersistentShellSession(self.workspace_root)
        else:
            self.shell_session.set_cwd(self.workspace_root)
        return self.workspace_root

    def recent_workspaces(self) -> List[str]:
        return load_recent_workspaces(self.state_dir)

    def begin_checkpoint(self) -> str:
        cid = f"cp_{secrets.token_hex(4)}"
        self._active_checkpoint_id = cid
        return cid

    def end_checkpoint(self) -> None:
        self._active_checkpoint_id = None

    def undo_count(self) -> int:
        return self.checkpoints.count_entries()

    def checkpoint_count(self) -> int:
        return self.checkpoints.count_batches()

    def resolve_safe_path(
        self,
        raw_path: str,
        *,
        allow_missing: bool = False,
        for_write: bool = False,
    ) -> Tuple[Path, str]:
        cleaned = (raw_path or ".").strip()
        if not cleaned:
            cleaned = "."

        if "\x00" in cleaned or cleaned.startswith("\\\\") or cleaned.startswith("//"):
            raise SandboxError(f"Invalid or network/device path rejected: {raw_path!r}")

        expanded = os.path.expandvars(cleaned) if self.full_access else cleaned
        candidate = Path(expanded).expanduser() if self.full_access else Path(expanded)
        if not candidate.is_absolute():
            candidate = self.workspace_root / candidate

        try:
            resolved = candidate.resolve(strict=not allow_missing)
        except FileNotFoundError:
            if not allow_missing:
                raise ToolExecutionError(f"Path not found: {raw_path}")
            existing = candidate
            suffix_parts: List[str] = []
            while not existing.exists():
                if existing.parent == existing:
                    raise SandboxError(f"Cannot resolve path root: {raw_path!r}")
                suffix_parts.append(existing.name)
                existing = existing.parent
            resolved = existing.resolve(strict=True).joinpath(*reversed(suffix_parts))

        if not self.full_access:
            try:
                rel = resolved.relative_to(self.workspace_root)
            except ValueError as exc:
                raise SandboxError(
                    f"Access denied: {raw_path!r} resolves outside workspace ({self.workspace_root}). "
                    "Enable Full-Access Mode to access paths outside the workspace."
                ) from exc
            display = "." if str(rel) == "." else rel.as_posix()
            return resolved, display

        if for_write and _is_protected_system_path(resolved):
            raise SandboxError(
                f"Safety seatbelt blocked destructive write/delete on system-critical path: {resolved}"
            )

        try:
            rel = resolved.relative_to(self.workspace_root)
            display = "." if str(rel) == "." else rel.as_posix()
        except ValueError:
            display = str(resolved)
        return resolved, display

    def _record_backup(self, action: str, abs_path: Path, display_path: str) -> None:
        cid = self._active_checkpoint_id or f"cp_{secrets.token_hex(4)}"
        self.checkpoints.record(action, abs_path, display_path, cid)

    def _revert_one_entry(self, entry: Any) -> str:
        abs_path = Path(entry.abs_path)
        if not self.full_access:
            try:
                abs_path.relative_to(self.workspace_root)
            except ValueError as exc:
                raise ToolExecutionError(
                    f"Cannot undo {entry.display_path}: workspace has changed since that edit."
                ) from exc

        if entry.existed:
            prev_bytes = self.checkpoints.read_and_delete_blob(entry)
            if prev_bytes is None:
                raise ToolExecutionError(f"Original snapshot unavailable for: {entry.display_path}")
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            abs_path.write_bytes(prev_bytes)
            return f"Restored {entry.display_path} ({entry.action})"
        if abs_path.exists():
            abs_path.unlink()
        return f"Removed created file {entry.display_path} ({entry.action})"

    def undo_last(self, *, scope: str = "single") -> Dict[str, Any]:
        popped = self.checkpoints.pop_last(scope=scope)
        if not popped:
            return {"ok": False, "error": "No file edits available to undo."}

        try:
            reverted = [self._revert_one_entry(e) for e in popped]
            if scope == "batch":
                return {
                    "ok": True,
                    "scope": "batch",
                    "count": len(reverted),
                    "message": f"Rolled back batch ({len(reverted)} edit(s)): " + "; ".join(reverted[:5]),
                    "remaining_undos": self.undo_count(),
                    "checkpoint_count": self.checkpoint_count(),
                }
            return {
                "ok": True,
                "scope": "single",
                "count": 1,
                "message": reverted[0],
                "path": popped[0].display_path,
                "remaining_undos": self.undo_count(),
                "checkpoint_count": self.checkpoint_count(),
            }
        except ToolExecutionError as exc:
            return {"ok": False, "error": str(exc)}

    def execute(self, tool_name: str, args: Dict[str, Any], *, track_live: bool = True) -> Dict[str, Any]:
        name = (tool_name or "").strip()
        if name not in ALL_TOOLS:
            return {
                "ok": False,
                "tool": name,
                "error": f"Unknown tool '{name}'. Supported tools: {', '.join(sorted(ALL_TOOLS))}",
            }

        started = time.perf_counter()
        summary = str((args or {}).get("path") or (args or {}).get("command") or (args or {}).get("tool") or name)[:80]
        if track_live:
            self.live_tracker.begin(name, summary)
        try:
            handler = getattr(self, f"_tool_{name}")
            output = handler(args or {})
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            payload: Dict[str, Any] = {
                "ok": True,
                "tool": name,
                "risk": self.risk_level(name),
                "elapsed_ms": elapsed_ms,
                "output": output,
                "undo_count": self.undo_count(),
                "checkpoint_count": self.checkpoint_count(),
            }
            if name == "screenshot" and hasattr(self, "_last_screenshot_path") and self._last_screenshot_path:
                payload["artifact_path"] = self._last_screenshot_path
            return payload
        except (SandboxError, ToolExecutionError, ValueError, KeyError, TimeoutError) as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": False,
                "tool": name,
                "risk": self.risk_level(name),
                "elapsed_ms": elapsed_ms,
                "error": str(exc),
                "undo_count": self.undo_count(),
                "checkpoint_count": self.checkpoint_count(),
            }
        except Exception as exc:  # pragma: no cover
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": False,
                "tool": name,
                "risk": self.risk_level(name),
                "elapsed_ms": elapsed_ms,
                "error": f"Unexpected error: {type(exc).__name__}: {exc}",
                "undo_count": self.undo_count(),
                "checkpoint_count": self.checkpoint_count(),
            }
        finally:
            if track_live:
                self.live_tracker.finish()

    @staticmethod
    def risk_level(tool_name: str) -> str:
        if tool_name in READ_ONLY_TOOLS:
            return "read"
        if tool_name in WRITE_TOOLS:
            return "write"
        return "exec"

    def shutdown(self) -> None:
        if self.shell_session is not None:
            self.shell_session.reset()
        self.task_manager.shutdown_all()
        self.mcp_hub.shutdown_all()

    # ------------------------------------------------------------------
    # Filesystem & Code Intelligence Tools
    # ------------------------------------------------------------------

    def _tool_list_dir(self, args: Dict[str, Any]) -> str:
        raw_path = str(args.get("path", ".") or ".")
        depth = max(1, min(10, int(args.get("depth", 3) or 3)))
        include_hidden = str(args.get("include_hidden", "false")).lower() in ("1", "true", "yes")

        target, disp_root = self.resolve_safe_path(raw_path, allow_missing=False)
        if not target.is_dir():
            raise ToolExecutionError(f"Not a directory: {disp_root}")

        lines: List[str] = [f"Directory: {disp_root} (max_depth={depth})"]
        count = 0
        truncated = False

        def walk(curr: Path, curr_depth: int, prefix: str) -> None:
            nonlocal count, truncated
            if curr_depth > depth or truncated:
                return
            try:
                entries = sorted(curr.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            except PermissionError:
                lines.append(f"{prefix}[permission denied]")
                return

            for entry in entries:
                if count >= MAX_LIST_ENTRIES:
                    truncated = True
                    return
                name = entry.name
                if not include_hidden and name.startswith("."):
                    continue
                if entry.is_dir() and name in DEFAULT_IGNORED_DIRS:
                    continue
                if not self.full_access:
                    try:
                        entry.resolve().relative_to(self.workspace_root)
                    except (ValueError, OSError):
                        continue

                count += 1
                if entry.is_dir():
                    lines.append(f"{prefix}{name}/")
                    if curr_depth < depth:
                        walk(entry, curr_depth + 1, prefix + "  ")
                else:
                    try:
                        size = entry.stat().st_size
                        if size < 1024:
                            size_str = f"{size:,} B"
                        elif size < 1024 * 1024:
                            size_str = f"{size / 1024:.1f} KB"
                        else:
                            size_str = f"{size / (1024 * 1024):.1f} MB"
                    except OSError:
                        size_str = "? B"
                    lines.append(f"{prefix}{name}  ({size_str})")

        walk(target, 1, "  ")
        if count == 0:
            lines.append("  (empty)")
        if truncated:
            lines.append(f"... [truncated at {MAX_LIST_ENTRIES} entries; narrow `path` or reduce `depth`]")
        return "\n".join(lines)

    def _tool_read_file(self, args: Dict[str, Any]) -> str:
        raw_path = str(args.get("path", "")).strip()
        if not raw_path:
            raise ToolExecutionError("Missing required parameter: path")

        start_line = max(1, int(args.get("start_line", 1) or 1))
        end_line_raw = args.get("end_line")
        end_line = int(end_line_raw) if end_line_raw not in (None, "") else start_line + MAX_READ_LINES - 1
        if end_line < start_line:
            end_line = start_line
        if end_line - start_line + 1 > MAX_READ_LINES:
            end_line = start_line + MAX_READ_LINES - 1

        target, disp = self.resolve_safe_path(raw_path, allow_missing=False)
        if not target.is_file():
            raise ToolExecutionError(f"Not a file: {disp}")

        raw = target.read_bytes()
        if _is_binary_bytes(raw):
            raise ToolExecutionError(
                f"File appears to be binary ({len(raw):,} bytes): {disp}. "
                "For PDF/Word/Excel/PPT/ZIP use `read_document`; for images use `ocr_image`."
            )

        text = _decode_bytes(raw)
        all_lines = text.splitlines()
        total = len(all_lines)
        if total == 0:
            return f"File: {disp} (0 lines, empty)"

        actual_start = min(start_line, total)
        actual_end = min(end_line, total)
        slice_lines = all_lines[actual_start - 1 : actual_end]

        width = len(str(actual_end))
        formatted = [f"{idx:>{width}} | {line}" for idx, line in enumerate(slice_lines, start=actual_start)]
        body, was_trunc = _truncate_text("\n".join(formatted), MAX_OUTPUT_CHARS)

        header = f"File: {disp} (showing lines {actual_start}-{actual_end} of {total}, {len(raw):,} bytes)"
        footer = ""
        if actual_end < total:
            footer = f"\n... [{total - actual_end} more lines remaining; call read_file with start_line={actual_end + 1}]"
        elif was_trunc:
            footer = "\n... [line content truncated; read a narrower line range]"
        return f"{header}\n{body}{footer}"

    def _tool_code_outline(self, args: Dict[str, Any]) -> str:
        raw_path = str(args.get("path", ".") or ".")
        max_files = max(1, min(150, int(args.get("max_files", 80) or 80)))
        target, _ = self.resolve_safe_path(raw_path, allow_missing=False)
        out = generate_code_outline(target, self.workspace_root, max_files=max_files)
        body, _ = _truncate_text(out, 45000)
        return body

    def _tool_project_context(self, args: Dict[str, Any]) -> str:
        raw_path = str(args.get("path", ".") or ".")
        target, _ = self.resolve_safe_path(raw_path, allow_missing=False)
        if not target.is_dir():
            target = target.parent
        return get_project_context(target)

    def _tool_read_document(self, args: Dict[str, Any]) -> str:
        raw_path = str(args.get("path", "")).strip()
        if not raw_path:
            raise ToolExecutionError("Missing required parameter: path")

        max_chars = max(1000, min(MAX_OUTPUT_CHARS, int(args.get("max_chars", 80000) or 80000)))
        page_start = int(args.get("page_start", 1) or 1)
        page_end_raw = args.get("page_end")
        page_end = int(page_end_raw) if page_end_raw not in (None, "") else None

        target, disp = self.resolve_safe_path(raw_path, allow_missing=False)
        if not target.is_file():
            raise ToolExecutionError(f"Not a file: {disp}")

        ext = target.suffix.lower()
        size = target.stat().st_size

        if ext == ".pdf":
            text = self._extract_pdf(target, page_start, page_end)
        elif ext == ".docx":
            text = self._extract_docx(target)
        elif ext in (".xlsx", ".xlsm"):
            text = self._extract_xlsx(target)
        elif ext == ".pptx":
            text = self._extract_pptx(target)
        elif ext == ".zip":
            text = self._extract_zip_listing(target)
        elif ext in (".html", ".htm"):
            raw_html = _decode_bytes(target.read_bytes())
            text = self._html_to_text(raw_html)
        elif ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tiff"):
            text = run_windows_ocr(target)
        else:
            raw = target.read_bytes()
            if _is_binary_bytes(raw):
                raise ToolExecutionError(
                    f"Unsupported binary extension '{ext}' ({size:,} bytes). Use `run_python`."
                )
            text = _decode_bytes(raw)

        body, _ = _truncate_text(text.strip(), max_chars)
        return f"Document: {disp} ({ext or 'text'}, {size:,} bytes)\n{body}"

    @staticmethod
    def _extract_pdf(path: Path, page_start: int, page_end: Optional[int]) -> str:
        try:
            import fitz

            doc = fitz.open(str(path))
            total = len(doc)
            p1 = max(1, min(page_start, total)) if total else 1
            p2 = min(page_end or (p1 + 99), total) if total else 0
            chunks = [f"PDF pages {p1}-{p2} of {total}:"]
            for i in range(p1 - 1, p2):
                chunks.append(f"\n--- Page {i + 1} ---\n{doc[i].get_text('text').strip()}")
            doc.close()
            if p2 < total:
                chunks.append(f"\n... [{total - p2} more pages; pass page_start={p2 + 1}]")
            return "\n".join(chunks)
        except ImportError:
            pass

        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            total = len(reader.pages)
            p1 = max(1, min(page_start, total)) if total else 1
            p2 = min(page_end or (p1 + 99), total) if total else 0
            chunks = [f"PDF pages {p1}-{p2} of {total}:"]
            for i in range(p1 - 1, p2):
                chunks.append(f"\n--- Page {i + 1} ---\n{(reader.pages[i].extract_text() or '').strip()}")
            if p2 < total:
                chunks.append(f"\n... [{total - p2} more pages; pass page_start={p2 + 1}]")
            return "\n".join(chunks)
        except ImportError as exc:
            raise ToolExecutionError("Neither PyMuPDF (fitz) nor pypdf is installed.") from exc

    @staticmethod
    def _extract_docx(path: Path) -> str:
        try:
            import docx

            d = docx.Document(str(path))
            parts: List[str] = [p.text for p in d.paragraphs if p.text.strip()]
            for idx, tbl in enumerate(d.tables, start=1):
                parts.append(f"\n[Table {idx}]")
                for row in tbl.rows:
                    parts.append(" | ".join(c.text.strip().replace("\n", " ") for c in row.cells))
            return "\n".join(parts) or "(empty document)"
        except ImportError:
            with zipfile.ZipFile(path, "r") as zf:
                root = ET.fromstring(zf.read("word/document.xml"))
            return "".join(el.text for el in root.iter() if el.tag.endswith("}t") and el.text) or "(empty)"

    @staticmethod
    def _extract_xlsx(path: Path) -> str:
        try:
            import openpyxl

            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
            out: List[str] = [f"Sheets ({len(wb.sheetnames)}): {', '.join(wb.sheetnames)}"]
            for name in wb.sheetnames[:25]:
                ws = wb[name]
                out.append(f"\n=== Sheet: {name} ===")
                row_count = 0
                for row in ws.iter_rows(values_only=True):
                    if all(v is None for v in row):
                        continue
                    row_count += 1
                    if row_count > 1000:
                        out.append("... [sheet truncated at 1000 non-empty rows; use run_python for full data]")
                        break
                    out.append(" | ".join("" if v is None else str(v) for v in row))
            wb.close()
            return "\n".join(out)
        except ImportError as exc:
            raise ToolExecutionError("openpyxl is not installed to read Excel files.") from exc

    @staticmethod
    def _extract_pptx(path: Path) -> str:
        try:
            from pptx import Presentation

            prs = Presentation(str(path))
            out: List[str] = [f"Slides: {len(prs.slides)}"]
            for idx, slide in enumerate(prs.slides, start=1):
                out.append(f"\n--- Slide {idx} ---")
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text.strip():
                        out.append(shape.text.strip())
            return "\n".join(out)
        except ImportError:
            with zipfile.ZipFile(path, "r") as zf:
                slides = sorted(n for n in zf.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))
                out = [f"Slides: {len(slides)}"]
                for idx, sname in enumerate(slides, start=1):
                    root = ET.fromstring(zf.read(sname))
                    texts = [el.text for el in root.iter() if el.tag.endswith("}t") and el.text]
                    out.append(f"\n--- Slide {idx} ---\n" + " ".join(texts))
                return "\n".join(out)

    @staticmethod
    def _extract_zip_listing(path: Path) -> str:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            lines = [f"ZIP Archive ({len(infos)} entries):"]
            for info in infos[:300]:
                lines.append(f"  {info.filename}  ({info.file_size:,} B)")
            if len(infos) > 300:
                lines.append(f"... [{len(infos) - 300} more entries]")
            return "\n".join(lines)

    @staticmethod
    def _html_to_text(raw_html: str) -> str:
        try:
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(raw_html, "html.parser")
            for tag in soup(["script", "style", "noscript", "svg"]):
                tag.decompose()
            title = soup.title.string.strip() if soup.title and soup.title.string else ""
            lines = [ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip()]
            body = "\n".join(lines)
            return f"Title: {title}\n\n{body}" if title else body
        except ImportError:
            cleaned = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html)
            cleaned = html_lib.unescape(re.sub(r"(?s)<[^>]+>", "\n", cleaned))
            return "\n".join(ln.strip() for ln in cleaned.splitlines() if ln.strip())

    def _tool_write_file(self, args: Dict[str, Any]) -> str:
        raw_path = str(args.get("path", "")).strip()
        if not raw_path:
            raise ToolExecutionError("Missing required parameter: path")
        if "content" not in args:
            raise ToolExecutionError("Missing required parameter: content")

        content = str(args["content"])
        target, disp = self.resolve_safe_path(raw_path, allow_missing=True, for_write=True)
        if target.exists() and target.is_dir():
            raise ToolExecutionError(f"Target path is a directory: {disp}")

        self._record_backup("write_file", target, disp)
        existed = target.exists()
        newline_style = "\r\n" if (existed and b"\r\n" in target.read_bytes()) else "\n"
        normalized = content.replace("\r\n", "\n")
        if newline_style == "\r\n":
            normalized = normalized.replace("\n", "\r\n")

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(normalized.encode("utf-8"))
        lint = auto_lint_file(target)
        line_count = len(content.splitlines())
        action_word = "Overwrote" if existed else "Created"
        out = f"{action_word} {disp} ({line_count} lines, {len(normalized.encode('utf-8')):,} bytes)."
        return f"{out}\n{lint}" if lint else out

    def _tool_edit_file(self, args: Dict[str, Any]) -> str:
        raw_path = str(args.get("path", "")).strip()
        if not raw_path:
            raise ToolExecutionError("Missing required parameter: path")
        if "old" not in args or "new" not in args:
            raise ToolExecutionError("edit_file requires both `old` and `new` parameters.")

        old_text = str(args["old"])
        new_text = str(args["new"])
        replace_all = str(args.get("replace_all", "false")).lower() in ("1", "true", "yes")
        if old_text == "":
            raise ToolExecutionError("`old` cannot be empty; use write_file instead.")

        target, disp = self.resolve_safe_path(raw_path, allow_missing=False, for_write=True)
        if not target.is_file():
            raise ToolExecutionError(f"Not a file: {disp}")

        raw = target.read_bytes()
        if _is_binary_bytes(raw):
            raise ToolExecutionError(f"Cannot text-edit binary file: {disp}")

        use_crlf = b"\r\n" in raw
        original_lf = _decode_bytes(raw).replace("\r\n", "\n")
        old_lf = old_text.replace("\r\n", "\n")
        new_lf = new_text.replace("\r\n", "\n")

        occurrences = original_lf.count(old_lf)
        fuzzy_note = ""
        updated_lf = ""
        if occurrences == 0:
            trimmed_old = old_lf.strip("\n")
            if trimmed_old and original_lf.count(trimmed_old) > 0:
                old_lf = trimmed_old
                new_lf = new_lf.strip("\n")
                occurrences = original_lf.count(old_lf)

        if occurrences > 0:
            if occurrences > 1 and not replace_all:
                raise ToolExecutionError(
                    f"`old` block matched {occurrences} locations in {disp}. Include more context or set replace_all=true."
                )
            updated_lf = original_lf.replace(old_lf, new_lf) if replace_all else original_lf.replace(old_lf, new_lf, 1)
            replaced_count = occurrences if replace_all else 1
        else:
            # Fuzzy fallback: trailing-whitespace normalized match, then stripped-line unique match
            file_lines = original_lf.splitlines()
            had_nl = original_lf.endswith("\n")
            old_lines = old_lf.strip("\n").splitlines()
            new_lines = new_lf.strip("\n").splitlines()
            m_len = len(old_lines)
            matches: List[int] = []

            if m_len > 0:
                norm_old = [s.rstrip() for s in old_lines]
                for i in range(0, len(file_lines) - m_len + 1):
                    if [s.rstrip() for s in file_lines[i : i + m_len]] == norm_old:
                        matches.append(i)
                if not matches and sum(1 for s in old_lines if s.strip()) >= 2:
                    strip_old = [s.strip() for s in old_lines]
                    for i in range(0, len(file_lines) - m_len + 1):
                        if [s.strip() for s in file_lines[i : i + m_len]] == strip_old:
                            matches.append(i)

            if len(matches) == 0:
                raise ToolExecutionError(
                    f"Could not find `old` block in {disp}. Read the file or use `apply_patch`."
                )
            if len(matches) > 1 and not replace_all:
                raise ToolExecutionError(
                    f"`old` block fuzzy-matched {len(matches)} locations in {disp}. Include more context lines."
                )

            targets = list(reversed(matches)) if replace_all else [matches[0]]
            for pos in targets:
                file_lines[pos : pos + m_len] = new_lines
            updated_lf = "\n".join(file_lines) + ("\n" if had_nl else "")
            replaced_count = len(targets)
            fuzzy_note = " [fuzzy matched]"

        self._record_backup("edit_file", target, disp)
        out_text = updated_lf.replace("\n", "\r\n") if use_crlf else updated_lf
        target.write_bytes(out_text.encode("utf-8"))

        diff_lines = list(
            difflib.unified_diff(
                original_lf.splitlines(),
                updated_lf.splitlines(),
                fromfile=f"a/{disp}",
                tofile=f"b/{disp}",
                n=2,
                lineterm="",
            )
        )
        diff_text, _ = _truncate_text("\n".join(diff_lines), 4500)
        lint = auto_lint_file(target)
        res = f"Edited {disp} ({replaced_count} replacement(s)){fuzzy_note}."
        if lint:
            res += f" {lint}"
        return f"{res}\n{diff_text}"

    def _tool_apply_patch(self, args: Dict[str, Any]) -> str:
        patch_text = str(args.get("patch", "") or args.get("content", "") or args.get("diff", ""))
        return apply_unified_patch(self, patch_text)

    def _tool_delete_file(self, args: Dict[str, Any]) -> str:
        raw_path = str(args.get("path", "")).strip()
        if not raw_path:
            raise ToolExecutionError("Missing required parameter: path")

        target, disp = self.resolve_safe_path(raw_path, allow_missing=False, for_write=True)
        if target.is_dir():
            raise ToolExecutionError(f"Refusing to delete directory via delete_file: {disp}")

        self._record_backup("delete_file", target, disp)
        target.unlink()
        return f"Deleted file {disp} (recoverable via Undo)."

    def _tool_move_or_copy(self, args: Dict[str, Any]) -> str:
        raw_src = str(args.get("src", "")).strip()
        raw_dst = str(args.get("dst", "")).strip()
        mode = str(args.get("mode", "move") or "move").strip().lower()
        overwrite = str(args.get("overwrite", "false")).lower() in ("1", "true", "yes")

        if not raw_src or not raw_dst:
            raise ToolExecutionError("move_or_copy requires both `src` and `dst`.")
        if mode not in ("move", "copy"):
            raise ToolExecutionError("`mode` must be 'move' or 'copy'.")

        src_path, src_disp = self.resolve_safe_path(raw_src, allow_missing=False, for_write=(mode == "move"))
        dst_path, dst_disp = self.resolve_safe_path(raw_dst, allow_missing=True, for_write=True)

        if dst_path.exists() and dst_path.is_dir() and src_path.is_file():
            dst_path = dst_path / src_path.name
            dst_disp = str(dst_path)

        if dst_path.exists() and not overwrite:
            raise ToolExecutionError(f"Destination already exists: {dst_disp} (pass overwrite=true to replace).")

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        if dst_path.exists() and dst_path.is_file():
            self._record_backup(f"{mode}_overwrite", dst_path, dst_disp)

        if mode == "move":
            if dst_path.exists() and dst_path.is_dir() and overwrite:
                shutil.rmtree(dst_path)
            shutil.move(str(src_path), str(dst_path))
            return f"Moved {src_disp} -> {dst_disp}"
        if src_path.is_dir():
            shutil.copytree(src_path, dst_path, dirs_exist_ok=overwrite)
        else:
            shutil.copy2(src_path, dst_path)
        return f"Copied {src_disp} -> {dst_disp}"

    def _tool_search_files(self, args: Dict[str, Any]) -> str:
        pattern = str(args.get("pattern", "")).strip()
        raw_path = str(args.get("path", ".") or ".")
        if not pattern:
            raise ToolExecutionError("Missing required parameter: pattern")

        base, disp_base = self.resolve_safe_path(raw_path, allow_missing=False)
        if not base.is_dir():
            raise ToolExecutionError(f"Not a directory: {disp_base}")

        matches: List[str] = []
        pattern_lower = pattern.lower()

        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in DEFAULT_IGNORED_DIRS and not d.startswith("."))
            root_path = Path(root)
            for fname in sorted(files):
                fpath = root_path / fname
                try:
                    resolved = fpath.resolve()
                    if not self.full_access:
                        disp = resolved.relative_to(self.workspace_root).as_posix()
                    else:
                        try:
                            disp = resolved.relative_to(self.workspace_root).as_posix()
                        except ValueError:
                            disp = str(resolved)
                except (ValueError, OSError):
                    continue
                if fnmatch.fnmatch(fname.lower(), pattern_lower) or fnmatch.fnmatch(disp.lower(), pattern_lower):
                    matches.append(disp)
                    if len(matches) >= MAX_SEARCH_RESULTS:
                        break
            if len(matches) >= MAX_SEARCH_RESULTS:
                break

        if not matches:
            return f"No files matched pattern {pattern!r} under {disp_base}."
        header = f"Matched {len(matches)} file(s) for {pattern!r} under {disp_base}:"
        suffix = f"\n... [capped at {MAX_SEARCH_RESULTS} matches]" if len(matches) >= MAX_SEARCH_RESULTS else ""
        return header + "\n" + "\n".join(matches) + suffix

    def _tool_grep_text(self, args: Dict[str, Any]) -> str:
        query = str(args.get("query", ""))
        if not query:
            raise ToolExecutionError("Missing required parameter: query")

        raw_path = str(args.get("path", ".") or ".")
        use_regex = str(args.get("regex", "false")).lower() in ("1", "true", "yes")
        case_sensitive = str(args.get("case_sensitive", "false")).lower() in ("1", "true", "yes")
        file_glob = str(args.get("glob", "") or "").strip()

        base, disp_base = self.resolve_safe_path(raw_path, allow_missing=False)

        # Fast-path: use native `git grep` (~10-30x faster) when searching inside a git repo
        git_exe = shutil.which("git")
        if git_exe and base.is_dir() and (base / ".git").exists():
            git_cmd = [git_exe, "grep", "-n", "--no-color", "-I"]
            if not case_sensitive:
                git_cmd.append("-i")
            git_cmd.append("-E" if use_regex else "-F")
            git_cmd.extend(["-e", query])
            if file_glob:
                git_cmd.extend(["--", file_glob])
            try:
                proc = subprocess.run(git_cmd, cwd=str(base), capture_output=True, timeout=15, check=False)
                if proc.returncode in (0, 1):
                    out_lines = _decode_bytes(proc.stdout or b"").splitlines()
                    if not out_lines:
                        return f"No matches found for {query!r} under {disp_base}."
                    capped = [ln[:400] + ("..." if len(ln) > 400 else "") for ln in out_lines[:MAX_SEARCH_RESULTS]]
                    header = f"Found {len(capped)} match(es) for {query!r} under {disp_base} (git grep):"
                    suffix = f"\n... [capped at {MAX_SEARCH_RESULTS} of {len(out_lines)} matches]" if len(out_lines) > MAX_SEARCH_RESULTS else ""
                    return header + "\n" + "\n".join(capped) + suffix
            except Exception:
                pass

        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            compiled = re.compile(query if use_regex else re.escape(query), flags)
        except re.error as exc:
            raise ToolExecutionError(f"Invalid regex {query!r}: {exc}") from exc

        results: List[str] = []
        files_to_scan: List[Path] = []
        if base.is_file():
            files_to_scan = [base]
        else:
            for root, dirs, files in os.walk(base):
                dirs[:] = sorted(d for d in dirs if d not in DEFAULT_IGNORED_DIRS and not d.startswith("."))
                root_path = Path(root)
                for fname in sorted(files):
                    if file_glob and not fnmatch.fnmatch(fname.lower(), file_glob.lower()):
                        continue
                    files_to_scan.append(root_path / fname)

        for fpath in files_to_scan:
            if len(results) >= MAX_SEARCH_RESULTS:
                break
            try:
                resolved = fpath.resolve()
                if not self.full_access:
                    disp = resolved.relative_to(self.workspace_root).as_posix()
                else:
                    try:
                        disp = resolved.relative_to(self.workspace_root).as_posix()
                    except ValueError:
                        disp = str(resolved)
                if fpath.stat().st_size > 2 * 1024 * 1024:
                    continue
                raw = fpath.read_bytes()
                if _is_binary_bytes(raw):
                    continue
            except OSError:
                continue

            text = _decode_bytes(raw)
            for idx, line in enumerate(text.splitlines(), start=1):
                if compiled.search(line):
                    snippet = line.strip()
                    if len(snippet) > 400:
                        snippet = snippet[:400] + "..."
                    results.append(f"{disp}:{idx}: {snippet}")
                    if len(results) >= MAX_SEARCH_RESULTS:
                        break

        if not results:
            return f"No matches found for {query!r} under {disp_base}."
        header = f"Found {len(results)} match(es) for {query!r} under {disp_base}:"
        suffix = f"\n... [capped at {MAX_SEARCH_RESULTS} matches]" if len(results) >= MAX_SEARCH_RESULTS else ""
        return header + "\n" + "\n".join(results) + suffix

    # ------------------------------------------------------------------
    # Streaming Execution, Background Tasks, OCR, Desktop & MCP Tools
    # ------------------------------------------------------------------

    def _run_streaming_process(
        self,
        cmd_list: List[str],
        *,
        cwd: Path,
        timeout: int,
        env: Optional[Dict[str, str]] = None,
        label: str = "cmd",
    ) -> Tuple[int, str]:
        """Run a foreground process with live stdout streaming and instant process-tree Cancel."""
        proc = subprocess.Popen(
            cmd_list,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        )
        self.live_tracker.attach_process(proc)
        collected: List[str] = []

        def _reader() -> None:
            if proc.stdout is None:
                return
            for raw_line in iter(proc.stdout.readline, b""):
                decoded = _decode_bytes(raw_line)
                collected.append(decoded)
                self.live_tracker.append_line(decoded)

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_process_tree(proc.pid)
        reader_thread.join(timeout=3)
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except OSError:
                pass

        raw_combined = "".join(collected).rstrip()
        compacted = sanitize_and_compact_output(
            raw_combined,
            self.overflow_dir,
            max_inline_chars=MAX_INLINE_EXEC_CHARS,
            label=label,
        )

        if self.live_tracker.cancelled:
            raise ToolExecutionError(f"Execution cancelled by user.\n{compacted}")
        if timed_out:
            raise ToolExecutionError(f"Command timed out after {timeout}s.\n{compacted}")
        return int(proc.returncode or 0), compacted

    def _tool_run_command(self, args: Dict[str, Any]) -> str:
        if not self.allow_shell:
            raise ToolExecutionError("Shell execution is disabled (--no-shell).")

        command = str(args.get("command", "")).strip()
        if not command:
            raise ToolExecutionError("Missing required parameter: command")
        _check_catastrophic_command(command)

        raw_cwd = str(args.get("cwd", "") or "").strip()
        explicit_cwd: Optional[Path] = None
        if raw_cwd:
            cwd_path, disp_cwd = self.resolve_safe_path(raw_cwd, allow_missing=False)
            if not cwd_path.is_dir():
                raise ToolExecutionError(f"cwd is not a directory: {disp_cwd}")
            explicit_cwd = cwd_path
        else:
            disp_cwd = "."

        timeout = max(1, min(MAX_COMMAND_TIMEOUT, int(args.get("timeout", DEFAULT_COMMAND_TIMEOUT) or DEFAULT_COMMAND_TIMEOUT)))
        if self.shell_session is None:
            self.shell_session = PersistentShellSession(self.workspace_root)

        code, raw_out, timed_out, cancelled = self.shell_session.run(
            command,
            cwd=explicit_cwd,
            timeout=timeout,
            on_line=self.live_tracker.append_line,
            on_attach=self.live_tracker.attach_process,
            is_cancelled=lambda: self.live_tracker.cancelled,
        )
        compacted = sanitize_and_compact_output(
            raw_out,
            self.overflow_dir,
            max_inline_chars=MAX_INLINE_EXEC_CHARS,
            label="cmd",
        )
        if cancelled:
            raise ToolExecutionError(f"Execution cancelled by user.\n{compacted}")
        if timed_out:
            raise ToolExecutionError(f"Command timed out after {timeout}s.\n{compacted}")
        return f"Exit code: {code} (cwd: {disp_cwd})\n{compacted or '(no output)'}"

    def _tool_run_python(self, args: Dict[str, Any]) -> str:
        if not self.allow_shell:
            raise ToolExecutionError("Python execution is disabled (--no-shell).")

        code_text = str(args.get("code", "") or args.get("content", "")).strip()
        if not code_text:
            raise ToolExecutionError("Missing required parameter: code")

        raw_cwd = str(args.get("cwd", ".") or ".")
        cwd_path, disp_cwd = self.resolve_safe_path(raw_cwd, allow_missing=False)
        if not cwd_path.is_dir():
            raise ToolExecutionError(f"cwd is not a directory: {disp_cwd}")

        timeout = max(1, min(MAX_COMMAND_TIMEOUT, int(args.get("timeout", DEFAULT_COMMAND_TIMEOUT) or DEFAULT_COMMAND_TIMEOUT)))
        tmp_file = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".py", prefix="wla_py_", encoding="utf-8", delete=False
            ) as fh:
                fh.write(code_text + "\n")
                tmp_file = Path(fh.name)

            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"

            exit_code, out = self._run_streaming_process(
                [sys.executable, str(tmp_file)],
                cwd=cwd_path,
                timeout=timeout,
                env=env,
                label="python",
            )
            return f"Python exit code: {exit_code} (cwd: {disp_cwd})\n{out or '(no output)'}"
        finally:
            if tmp_file and tmp_file.exists():
                try:
                    tmp_file.unlink()
                except OSError:
                    pass

    def _tool_start_task(self, args: Dict[str, Any]) -> str:
        if not self.allow_shell:
            raise ToolExecutionError("Background task execution is disabled (--no-shell).")
        command = str(args.get("command", "")).strip()
        if not command:
            raise ToolExecutionError("Missing required parameter: command")
        _check_catastrophic_command(command)

        raw_cwd = str(args.get("cwd", ".") or ".")
        cwd_path, disp_cwd = self.resolve_safe_path(raw_cwd, allow_missing=False)
        if not cwd_path.is_dir():
            raise ToolExecutionError(f"cwd is not a directory: {disp_cwd}")

        wait_ms = max(0, min(8000, int(args.get("wait_ms", 1200) or 1200)))
        info = self.task_manager.start(command, cwd_path, wait_ms=wait_ms)
        s = info["summary"]
        header = (
            f"Started background task `{s['task_id']}` (PID={s['pid']}, running={s['running']}, "
            f"cwd={disp_cwd}, log={s['log_path']})"
        )
        init_out = info.get("initial_output") or "(no output yet)"
        return f"{header}\nInitial output:\n{init_out}"

    def _tool_list_tasks(self, _args: Dict[str, Any]) -> str:
        items = self.task_manager.list_all()
        if not items:
            return "No background tasks started in this bridge session."
        lines = [f"Background Tasks ({len(items)}):"]
        for t in items:
            st = "RUNNING" if t["running"] else f"EXITED({t['exit_code']})"
            lines.append(
                f"  - {t['task_id']} [{st}] PID={t['pid']} ({t['elapsed_sec']}s) | {t['command']}"
            )
        return "\n".join(lines)

    def _tool_task_logs(self, args: Dict[str, Any]) -> str:
        task_id = str(args.get("task_id", "")).strip()
        if not task_id:
            raise ToolExecutionError("Missing required parameter: task_id")
        tail = int(args.get("tail", 100) or 100)
        summary, out = self.task_manager.get_logs(task_id, tail=tail)
        st = "RUNNING" if summary["running"] else f"EXITED({summary['exit_code']})"
        return f"Task `{task_id}` [{st}] ({summary['elapsed_sec']}s, log={summary['log_path']}):\n{out or '(no output)'}"

    def _tool_task_input(self, args: Dict[str, Any]) -> str:
        task_id = str(args.get("task_id", "")).strip()
        text = str(args.get("text", "") or args.get("input", ""))
        if not task_id:
            raise ToolExecutionError("Missing required parameter: task_id")
        return self.task_manager.send_input(task_id, text)

    def _tool_task_kill(self, args: Dict[str, Any]) -> str:
        task_id = str(args.get("task_id", "")).strip()
        if not task_id:
            raise ToolExecutionError("Missing required parameter: task_id")
        return self.task_manager.kill(task_id)

    def _tool_web_fetch(self, args: Dict[str, Any]) -> str:
        url = str(args.get("url", "")).strip()
        if not url or not re.match(r"^https?://", url, re.IGNORECASE):
            raise ToolExecutionError("`url` must start with http:// or https://")

        method = str(args.get("method", "GET") or "GET").strip().upper()
        raw_mode = str(args.get("raw", "false")).lower() in ("1", "true", "yes")
        save_to = str(args.get("save_to", "") or "").strip()
        timeout = max(3, min(120, int(args.get("timeout", 25) or 25)))

        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) WebLocalAgent/3.0"}
        extra_headers = args.get("headers")
        if isinstance(extra_headers, str) and extra_headers.strip():
            try:
                headers.update(json.loads(extra_headers))
            except json.JSONDecodeError as exc:
                raise ToolExecutionError(f"Invalid JSON in `headers`: {exc}") from exc
        elif isinstance(extra_headers, dict):
            headers.update({str(k): str(v) for k, v in extra_headers.items()})

        body_bytes = None
        if "body" in args and args["body"] not in (None, ""):
            body_bytes = str(args["body"]).encode("utf-8")

        req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                content_type = resp.headers.get("Content-Type", "")
                cap = 50 * 1024 * 1024 if save_to else 6 * 1024 * 1024
                data = resp.read(cap + 1)
        except urllib.error.HTTPError as exc:
            err_body = _decode_bytes(exc.read(4096))
            raise ToolExecutionError(f"HTTP {exc.code} fetching {url}: {err_body}") from exc
        except Exception as exc:
            raise ToolExecutionError(f"Failed fetching {url}: {exc}") from exc

        if save_to:
            target, disp = self.resolve_safe_path(save_to, allow_missing=True, for_write=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            return f"Downloaded {url} -> {disp} (HTTP {status}, {len(data):,} bytes, {content_type})"

        text = _decode_bytes(data)
        if not raw_mode and ("html" in content_type.lower() or "<html" in text[:400].lower()):
            text = self._html_to_text(text)
        elif "json" in content_type.lower():
            try:
                text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
            except json.JSONDecodeError:
                pass

        body, _ = _truncate_text(text, 60000)
        return f"URL: {url} (HTTP {status}, {content_type})\n{body}"

    def _tool_clipboard(self, args: Dict[str, Any]) -> str:
        action = str(args.get("action", "get") or "get").strip().lower()
        if os.name != "nt":
            raise ToolExecutionError("clipboard tool currently supports Windows.")

        ps = shutil.which("powershell.exe") or shutil.which("pwsh") or "powershell.exe"
        if action == "get":
            cmd = [
                ps,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; Get-Clipboard -Raw",
            ]
            proc = subprocess.run(cmd, capture_output=True, timeout=10, check=False)
            content = _decode_bytes(proc.stdout or b"")
            body, _ = _truncate_text(content, 20000)
            return f"Clipboard ({len(content)} chars):\n{body}" if content else "Clipboard is empty."

        if action == "set":
            text = str(args.get("text", "") or args.get("content", ""))
            cmd = [
                ps,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::InputEncoding=[System.Text.Encoding]::UTF8; $t=[Console]::In.ReadToEnd(); Set-Clipboard -Value $t",
            ]
            proc = subprocess.run(cmd, input=text.encode("utf-8"), capture_output=True, timeout=10, check=False)
            if proc.returncode != 0:
                raise ToolExecutionError(f"Set-Clipboard failed: {_decode_bytes(proc.stderr)}")
            return f"Copied {len(text)} chars to Windows clipboard."

        raise ToolExecutionError("clipboard `action` must be 'get' or 'set'.")

    def _tool_open_path(self, args: Dict[str, Any]) -> str:
        target_raw = str(args.get("target", "") or args.get("path", "") or args.get("url", "")).strip()
        reveal = str(args.get("reveal", "false")).lower() in ("1", "true", "yes")
        if not target_raw:
            raise ToolExecutionError("Missing required parameter: target")

        if re.match(r"^https?://", target_raw, re.IGNORECASE):
            if os.name == "nt":
                os.startfile(target_raw)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", target_raw])
            return f"Opened URL in default browser: {target_raw}"

        resolved, disp = self.resolve_safe_path(target_raw, allow_missing=False)
        if os.name == "nt":
            if reveal:
                subprocess.Popen(["explorer.exe", f"/select,{resolved}"])
                return f"Revealed in File Explorer: {disp}"
            os.startfile(str(resolved))  # type: ignore[attr-defined]
            return f"Opened with default Windows app: {disp}"
        subprocess.Popen(["xdg-open", str(resolved)])
        return f"Opened: {disp}"

    def _tool_system_info(self, args: Dict[str, Any]) -> str:
        scope = str(args.get("scope", "summary") or "summary").strip().lower()
        lines: List[str] = []

        if scope in ("summary", "all"):
            lines.append(f"OS      : {platform.platform()} ({platform.machine()})")
            lines.append(f"Python  : {sys.version.split()[0]} ({sys.executable})")
            lines.append(f"User    : {os.environ.get('USERNAME') or os.environ.get('USER')} | Home: {Path.home()}")
            lines.append(f"Desktop : {Path.home() / 'Desktop'}")
            lines.append(f"Mode    : {'FULL-ACCESS (all drives)' if self.full_access else 'WORKSPACE SANDBOX'}")
            lines.append(f"Workdir : {self.workspace_root}")
            lines.append(f"MCPs    : {', '.join(sorted(self.mcp_hub.configs.keys())) or '(none)'}")

        if scope in ("summary", "disks", "all"):
            lines.append("\nDisks:")
            if os.name == "nt":
                for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                    drv = f"{letter}:\\"
                    if os.path.exists(drv):
                        try:
                            u = shutil.disk_usage(drv)
                            lines.append(
                                f"  {drv}  free {u.free / (1024**3):.1f} GB / total {u.total / (1024**3):.1f} GB"
                            )
                        except OSError:
                            pass

        if scope in ("processes", "windows", "all") and os.name == "nt":
            ps = shutil.which("powershell.exe") or shutil.which("pwsh") or "powershell.exe"
            if scope in ("windows", "all"):
                cmd = [
                    ps,
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
                    "Get-Process | Where-Object {$_.MainWindowTitle -ne ''} | "
                    "Select-Object -First 35 Id,ProcessName,MainWindowTitle | Format-Table -AutoSize | Out-String -Width 180",
                ]
                proc = subprocess.run(cmd, capture_output=True, timeout=15, check=False)
                lines.append("\nOpen Windows:\n" + _decode_bytes(proc.stdout).strip())
            if scope in ("processes", "all"):
                cmd = [
                    ps,
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
                    "Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First 25 "
                    "Id,ProcessName,@{N='RAM_MB';E={[math]::Round($_.WorkingSet64/1MB,1)}},CPU | Format-Table -AutoSize | Out-String -Width 160",
                ]
                proc = subprocess.run(cmd, capture_output=True, timeout=15, check=False)
                lines.append("\nTop Processes by RAM:\n" + _decode_bytes(proc.stdout).strip())

        if scope == "env":
            lines.append("\nEnvironment Variables (redacting secret-looking keys):")
            for k in sorted(os.environ.keys()):
                if any(s in k.upper() for s in ("KEY", "TOKEN", "SECRET", "PASS", "AUTH", "COOKIE")):
                    lines.append(f"  {k}=<redacted>")
                else:
                    lines.append(f"  {k}={os.environ[k][:160]}")

        return "\n".join(lines) if lines else f"Unknown scope: {scope}."

    def _tool_screenshot(self, args: Dict[str, Any]) -> str:
        raw_save = str(args.get("save_to", "") or args.get("path", "")).strip()
        if not raw_save:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            raw_save = f"screenshots/screen_{stamp}.png"

        target, disp = self.resolve_safe_path(raw_save, allow_missing=True, for_write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            from PIL import ImageGrab

            img = ImageGrab.grab(all_screens=True)
            img.save(str(target), format="PNG")
            w, h = img.size
            self._last_screenshot_path = str(target)
            return f"Saved screenshot to {disp} ({w}x{h}, {target.stat().st_size:,} bytes)."
        except Exception as exc:
            self._last_screenshot_path = None
            raise ToolExecutionError(f"Failed to capture screenshot: {exc}") from exc

    def _tool_ocr_image(self, args: Dict[str, Any]) -> str:
        raw_path = str(args.get("path", "") or "").strip()
        temp_capture: Optional[Path] = None
        try:
            if not raw_path:
                from PIL import ImageGrab

                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                temp_capture = self.state_dir / f"ocr_screen_{stamp}.png"
                ImageGrab.grab(all_screens=True).save(str(temp_capture), format="PNG")
                target, disp = temp_capture, "(live screen capture)"
            else:
                target, disp = self.resolve_safe_path(raw_path, allow_missing=False)
                if not target.is_file():
                    raise ToolExecutionError(f"Not an image file: {disp}")

            text = run_windows_ocr(target)
            body, _ = _truncate_text(text, 24000)
            return f"OCR Result for {disp}:\n{body}"
        finally:
            if temp_capture and temp_capture.exists():
                try:
                    temp_capture.unlink()
                except OSError:
                    pass

    def _tool_mcp_list(self, args: Dict[str, Any]) -> str:
        srv = str(args.get("server", "") or "").strip() or None
        return self.mcp_hub.list_servers_or_tools(srv)

    def _tool_mcp_call(self, args: Dict[str, Any]) -> str:
        srv = str(args.get("server", "") or "").strip()
        tool = str(args.get("tool", "") or args.get("mcp_tool", "")).strip()
        if not srv or not tool:
            raise ToolExecutionError("mcp_call requires both `server` and `tool` parameters.")

        raw_arguments = args.get("arguments")
        parsed_args: Dict[str, Any] = {}
        if isinstance(raw_arguments, dict):
            parsed_args = raw_arguments
        elif isinstance(raw_arguments, str) and raw_arguments.strip():
            try:
                loaded = json.loads(raw_arguments)
                if not isinstance(loaded, dict):
                    raise ToolExecutionError("`arguments` JSON must be an object.")
                parsed_args = loaded
            except json.JSONDecodeError as exc:
                raise ToolExecutionError(f"Invalid JSON in `arguments`: {exc}") from exc

        timeout = max(5.0, min(180.0, float(args.get("timeout", 60.0) or 60.0)))
        out = self.mcp_hub.call(srv, tool, parsed_args, timeout=timeout)
        return sanitize_and_compact_output(out, self.overflow_dir, max_inline_chars=MAX_INLINE_EXEC_CHARS, label="mcp")
