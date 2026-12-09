"""Background task manager, active foreground process killer, and output sanitizer for v3.0."""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple


ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


def kill_process_tree(pid: int) -> None:
    """Terminate a process and all its children reliably on Windows or POSIX."""
    if pid <= 0:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            capture_output=True,
            timeout=8,
            check=False,
        )
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def sanitize_and_compact_output(
    text: str,
    overflow_dir: Path,
    *,
    max_inline_chars: int = 34000,
    label: str = "output",
) -> str:
    """Strip ANSI noise, collapse carriage-return progress spam, and spill huge logs cleanly to disk."""
    if not text:
        return ""
    cleaned = ANSI_ESCAPE_RE.sub("", text)
    # Collapse \r progress-bar overwrites (keep final frame of each line)
    out_lines: List[str] = []
    for raw_ln in cleaned.replace("\r\n", "\n").split("\n"):
        if "\r" in raw_ln:
            parts = [p for p in raw_ln.split("\r") if p]
            out_lines.append(parts[-1] if parts else "")
        else:
            out_lines.append(raw_ln)
    cleaned = "\n".join(out_lines)

    if len(cleaned) <= max_inline_chars:
        return cleaned

    overflow_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"{label}_{stamp}_{secrets.token_hex(3)}.txt"
    full_path = overflow_dir / fname
    full_path.write_text(cleaned, encoding="utf-8")

    # Preserve head + error lines + tail so the model never misses tracebacks while keeping browser snappy
    lines = cleaned.splitlines()
    error_hits = [
        f"L{i + 1}: {ln}"
        for i, ln in enumerate(lines)
        if re.search(r"(?i)\b(error|exception|traceback|failed|fatal|syntaxerror)\b", ln)
    ][:30]

    head = cleaned[: int(max_inline_chars * 0.42)]
    tail = cleaned[-int(max_inline_chars * 0.42) :]
    mid_err = ("\n--- Highlighted Error Lines ---\n" + "\n".join(error_hits) + "\n") if error_hits else ""
    return (
        f"{head}\n\n"
        f"... [Output compacted from {len(cleaned):,} chars ({len(lines):,} lines) to keep browser fast. "
        f"Full output saved at: {full_path}] ...\n"
        f"{mid_err}\n"
        f"{tail}"
    )


@dataclass
class BackgroundTask:
    task_id: str
    command: str
    cwd: str
    process: subprocess.Popen
    log_path: Path
    started_at: float = field(default_factory=time.time)
    ended_at: Optional[float] = None
    exit_code: Optional[int] = None
    lines: Deque[str] = field(default_factory=lambda: deque(maxlen=1200))
    lock: threading.Lock = field(default_factory=threading.Lock)

    def is_running(self) -> bool:
        return self.process.poll() is None

    def to_summary(self) -> Dict[str, Any]:
        running = self.is_running()
        if not running and self.exit_code is None:
            self.exit_code = self.process.returncode
            self.ended_at = self.ended_at or time.time()
        elapsed = (time.time() if running else (self.ended_at or time.time())) - self.started_at
        return {
            "task_id": self.task_id,
            "pid": self.process.pid,
            "running": running,
            "exit_code": self.exit_code,
            "elapsed_sec": round(elapsed, 1),
            "cwd": self.cwd,
            "command": self.command[:140],
            "log_path": str(self.log_path),
            "buffered_lines": len(self.lines),
        }


class LiveRunTracker:
    """Tracks the currently executing foreground batch/tool for live log streaming & instant Kill."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.active: bool = False
        self.tool: str = ""
        self.summary: str = ""
        self.started_at: float = 0.0
        self.cancelled: bool = False
        self._proc: Optional[subprocess.Popen] = None
        self._lines: Deque[str] = deque(maxlen=300)

    def begin(self, tool: str, summary: str) -> None:
        with self.lock:
            self.active = True
            self.tool = tool
            self.summary = summary
            self.started_at = time.time()
            self.cancelled = False
            self._proc = None
            self._lines.clear()

    def attach_process(self, proc: subprocess.Popen) -> None:
        with self.lock:
            self._proc = proc
            if self.cancelled:
                kill_process_tree(proc.pid)

    def append_line(self, line: str) -> None:
        clean = ANSI_ESCAPE_RE.sub("", line).rstrip("\r\n")
        with self.lock:
            self._lines.append(clean)

    def cancel(self) -> Dict[str, Any]:
        with self.lock:
            self.cancelled = True
            proc = self._proc
            tool = self.tool
        if proc and proc.poll() is None:
            kill_process_tree(proc.pid)
            self.append_line("[CANCELLED BY USER]")
            return {"ok": True, "message": f"Killed running {tool} process (PID {proc.pid})."}
        return {"ok": True, "message": "Marked active execution as cancelled."}

    def finish(self) -> None:
        with self.lock:
            self.active = False
            self._proc = None

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "active": self.active,
                "tool": self.tool,
                "summary": self.summary,
                "cancelled": self.cancelled,
                "elapsed_sec": round(time.time() - self.started_at, 1) if self.active else 0.0,
                "tail": "\n".join(list(self._lines)[-45:]),
                "line_count": len(self._lines),
            }


class BackgroundTaskManager:
    """Manages persistent background processes (dev servers, crawlers, watchers, builds)."""

    def __init__(self, state_dir: Path) -> None:
        self.tasks_dir = state_dir / "tasks"
        self.tasks_dir.mkdir(parents=True, exist_ok=True)
        self.tasks: Dict[str, BackgroundTask] = {}
        self.lock = threading.Lock()

    def _build_shell_cmd(self, command: str) -> List[str]:
        if os.name == "nt":
            wrapped = (
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                "$OutputEncoding = [System.Text.Encoding]::UTF8; "
                + command
            )
            ps = shutil.which("powershell.exe") or shutil.which("pwsh") or "powershell.exe"
            return [ps, "-NoProfile", "-Command", wrapped]
        return ["/bin/bash", "-lc", command]

    def start(self, command: str, cwd: Path, *, wait_ms: int = 1200) -> Dict[str, Any]:
        task_id = f"bg_{secrets.token_hex(3)}"
        log_path = self.tasks_dir / f"{task_id}.log"
        cmd_list = self._build_shell_cmd(command)

        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        proc = subprocess.Popen(
            cmd_list,
            cwd=str(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        )
        task = BackgroundTask(
            task_id=task_id,
            command=command,
            cwd=str(cwd),
            process=proc,
            log_path=log_path,
        )
        with self.lock:
            self.tasks[task_id] = task

        def _reader() -> None:
            with open(log_path, "a", encoding="utf-8", buffering=1) as lf:
                if proc.stdout is not None:
                    for raw_line in iter(proc.stdout.readline, b""):
                        decoded = raw_line.decode("utf-8", errors="replace")
                        cleaned = ANSI_ESCAPE_RE.sub("", decoded).rstrip("\r\n")
                        with task.lock:
                            task.lines.append(cleaned)
                        lf.write(cleaned + "\n")
                proc.wait()
                task.exit_code = proc.returncode
                task.ended_at = time.time()

        threading.Thread(target=_reader, daemon=True).start()

        if wait_ms > 0:
            time.sleep(min(wait_ms, 8000) / 1000.0)

        with task.lock:
            initial = "\n".join(list(task.lines)[-40:])
        summary = task.to_summary()
        return {"summary": summary, "initial_output": initial}

    def get_logs(self, task_id: str, *, tail: int = 100) -> Tuple[Dict[str, Any], str]:
        with self.lock:
            task = self.tasks.get(task_id)
        if not task:
            raise KeyError(f"Unknown background task_id: {task_id!r}. Call list_tasks to view active IDs.")
        n = max(1, min(600, tail))
        with task.lock:
            out = "\n".join(list(task.lines)[-n:])
        return task.to_summary(), out

    def send_input(self, task_id: str, text: str) -> str:
        with self.lock:
            task = self.tasks.get(task_id)
        if not task:
            raise KeyError(f"Unknown background task_id: {task_id!r}")
        if not task.is_running():
            raise RuntimeError(f"Task {task_id} has already exited (code={task.exit_code}).")
        if task.process.stdin is None:
            raise RuntimeError(f"Task {task_id} stdin is closed.")
        payload = text if text.endswith("\n") else text + "\n"
        task.process.stdin.write(payload.encode("utf-8"))
        task.process.stdin.flush()
        return f"Sent {len(payload)} chars to task {task_id}."

    def kill(self, task_id: str) -> str:
        with self.lock:
            task = self.tasks.get(task_id)
        if not task:
            raise KeyError(f"Unknown background task_id: {task_id!r}")
        was_running = task.is_running()
        if was_running:
            kill_process_tree(task.process.pid)
            task.ended_at = time.time()
            task.exit_code = -9
        for pipe in (task.process.stdin, task.process.stdout, task.process.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
        if was_running:
            return f"Killed background task {task_id} (PID {task.process.pid})."
        return f"Task {task_id} was already stopped (exit_code={task.exit_code})."

    def list_all(self) -> List[Dict[str, Any]]:
        with self.lock:
            return [t.to_summary() for t in self.tasks.values()]

    def shutdown_all(self) -> None:
        with self.lock:
            tasks = list(self.tasks.values())
        for t in tasks:
            if t.is_running():
                kill_process_tree(t.process.pid)
