"""Warm persistent PowerShell session worker for Web Local Agent Bridge v3.1.

Eliminates ~0.6-1.2s PowerShell cold-start overhead on repeated commands and preserves
working directory (`cd`) and environment variables across commands.
If cancelled or timed out, kills the full process tree cleanly and respawns fresh on next call.
"""

from __future__ import annotations

import base64
import os
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from tasks import kill_process_tree


class PersistentShellSession:
    """Thread-safe warm PowerShell/Bash session with streaming line callback and instant cancel."""

    def __init__(self, initial_cwd: Path) -> None:
        self.cwd = initial_cwd
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()

    def _is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def set_cwd(self, new_cwd: Path) -> None:
        self.cwd = new_cwd
        if self._is_alive():
            try:
                self._write_raw(self._cd_command(new_cwd) + "\n")
            except Exception:
                self.reset()

    @staticmethod
    def _cd_command(target: Path) -> str:
        if os.name == "nt":
            esc = str(target).replace("'", "''")
            return f"Set-Location -LiteralPath '{esc}'"
        esc = str(target).replace("'", "'\\''")
        return f"cd '{esc}'"

    def _ensure_started(self) -> subprocess.Popen:
        if self._is_alive() and self._proc is not None:
            return self._proc
        self.reset()
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        if os.name == "nt":
            ps = shutil.which("powershell.exe") or shutil.which("pwsh") or "powershell.exe"
            cmd = [ps, "-NoLogo", "-NoProfile", "-Command", "-"]
        else:
            cmd = ["/bin/bash", "--noprofile", "--norc"]

        proc = subprocess.Popen(
            cmd,
            cwd=str(self.cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        )
        self._proc = proc
        if os.name == "nt":
            init = (
                "[Console]::InputEncoding=[System.Text.Encoding]::UTF8; "
                "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
                "$OutputEncoding=[System.Text.Encoding]::UTF8; "
                "$ProgressPreference='SilentlyContinue'; "
                + self._cd_command(self.cwd)
                + "\n"
            )
            self._write_raw(init)
        return proc

    def _write_raw(self, text: str) -> None:
        if not self._proc or not self._proc.stdin:
            raise RuntimeError("Persistent shell stdin unavailable.")
        self._proc.stdin.write(text.encode("utf-8"))
        self._proc.stdin.flush()

    def reset(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            if proc.poll() is None:
                kill_process_tree(proc.pid)
                try:
                    proc.wait(timeout=2)
                except Exception:
                    pass
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass

    def run(
        self,
        command: str,
        *,
        cwd: Optional[Path] = None,
        timeout: int = 120,
        on_line: Optional[Callable[[str], None]] = None,
        on_attach: Optional[Callable[[subprocess.Popen], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> Tuple[int, str, bool, bool]:
        """Execute a command in the warm shell.

        Returns: (exit_code, raw_output, timed_out, cancelled)
        """
        with self._lock:
            proc = self._ensure_started()
            if on_attach:
                on_attach(proc)

            marker = f"__WLA_END_{secrets.token_hex(6)}__"
            lines: List[str] = []
            exit_code = 0
            done_event = threading.Event()
            eof_hit = False

            def _reader() -> None:
                nonlocal exit_code, eof_hit
                if proc.stdout is None:
                    done_event.set()
                    return
                for raw in iter(proc.stdout.readline, b""):
                    decoded = raw.decode("utf-8", errors="replace")
                    if marker in decoded:
                        # Extract exit code printed right after marker
                        tail = decoded.split(marker, 1)[1].strip()
                        try:
                            exit_code = int(tail.split()[0]) if tail else 0
                        except ValueError:
                            exit_code = 0
                        # Keep any prefix text on the same line before marker
                        prefix = decoded.split(marker, 1)[0]
                        if prefix.strip():
                            lines.append(prefix)
                            if on_line:
                                on_line(prefix)
                        done_event.set()
                        return
                    lines.append(decoded)
                    if on_line:
                        on_line(decoded)
                eof_hit = True
                done_event.set()

            reader_thread = threading.Thread(target=_reader, daemon=True)
            reader_thread.start()

            if os.name == "nt":
                cd_prefix = (self._cd_command(cwd) + "\n") if cwd is not None else ""
                full_script = cd_prefix + command
                b64 = base64.b64encode(full_script.encode("utf-8")).decode("ascii")
                wrapped = (
                    f"$global:LASTEXITCODE = 0; $wla_ok = $true; "
                    f"try {{ $wla_code = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{b64}')); "
                    f"Invoke-Expression $wla_code }} catch {{ Write-Output ($_ | Out-String); $wla_ok = $false }}; "
                    f"$wla_ec = if ($LASTEXITCODE -is [int] -and $LASTEXITCODE -ne 0) {{ $LASTEXITCODE }} elseif (-not $wla_ok) {{ 1 }} else {{ 0 }}; "
                    f"Write-Output ('{marker} ' + $wla_ec)\n"
                )
            else:
                cd_prefix = (self._cd_command(cwd) + " && ") if cwd is not None else ""
                wrapped = f"{{ {cd_prefix}{command}; }}; printf '\\n{marker} %d\\n' $?\n"

            try:
                self._write_raw(wrapped)
            except Exception:
                self.reset()
                raise

            deadline = time.monotonic() + timeout
            timed_out = False
            cancelled = False
            while not done_event.wait(timeout=0.15):
                if is_cancelled and is_cancelled():
                    cancelled = True
                    self.reset()
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    self.reset()
                    break

            reader_thread.join(timeout=2)
            if eof_hit and not cancelled and not timed_out:
                # Shell exited unexpectedly (e.g. user command called `exit`)
                rc = proc.poll()
                exit_code = int(rc) if rc is not None else exit_code
                self.reset()

            return exit_code, "".join(lines).rstrip(), timed_out, cancelled
