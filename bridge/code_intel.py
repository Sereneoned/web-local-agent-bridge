"""Codex-class code intelligence for Web Local Agent Bridge v3.0.

Provides:
- auto_lint_file: ~20-80ms automatic syntax verification right after file writes/edits
- generate_code_outline: fast AST/regex Repo Map (classes, functions, exports, headings + line numbers)
- apply_unified_patch: multi-file Codex `*** Begin Patch` + standard unified diff applier with fuzzy matching
- get_project_context: auto-digest of AGENTS.md / README.md + git status + top-level map
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, List, Optional, Tuple


IGNORED_OUTLINE_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".next",
    "target",
    ".mypy_cache",
    ".pytest_cache",
}

JS_SYMBOL_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?"
    r"(?:(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\("
    r"|class\s+([A-Za-z_$][\w$]*)"
    r"|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"
    r"|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?function\b"
    r"|module\.exports(?:\.([A-Za-z_$][\w$]*))?\s*=)"
)


def auto_lint_file(path: Path) -> Optional[str]:
    """Run fast local syntax validation right after modifying a supported source file."""
    if not path.is_file():
        return None
    ext = path.suffix.lower()

    if ext == ".py":
        try:
            text = path.read_text(encoding="utf-8-sig")
            ast.parse(text, filename=str(path))
            return "[Auto-Lint: Python syntax OK]"
        except SyntaxError as exc:
            return f"[Auto-Lint: PYTHON SYNTAX ERROR at line {exc.lineno}, col {exc.offset}: {exc.msg}]"
        except Exception as exc:
            return f"[Auto-Lint: Python parse warning: {exc}]"

    if ext == ".json":
        try:
            json.loads(path.read_text(encoding="utf-8-sig"))
            return "[Auto-Lint: JSON syntax OK]"
        except json.JSONDecodeError as exc:
            return f"[Auto-Lint: JSON SYNTAX ERROR at line {exc.lineno}, col {exc.colno}: {exc.msg}]"
        except Exception as exc:
            return f"[Auto-Lint: JSON check warning: {exc}]"

    if ext in (".js", ".cjs", ".mjs"):
        node = shutil.which("node")
        if not node:
            return None
        try:
            proc = subprocess.run(
                [node, "--check", str(path)],
                capture_output=True,
                timeout=8,
                check=False,
            )
            if proc.returncode == 0:
                return "[Auto-Lint: Node.js syntax OK]"
            err = (proc.stderr or proc.stdout or b"").decode("utf-8", errors="replace").strip()
            return f"[Auto-Lint: JS SYNTAX ERROR]\n{err[:800]}"
        except Exception:
            return None

    if ext == ".ps1" and os.name == "nt":
        ps = shutil.which("powershell.exe") or shutil.which("pwsh")
        if not ps:
            return None
        try:
            escaped = str(path).replace("'", "''")
            cmd = (
                "$e=$null; [System.Management.Automation.PSParser]::Tokenize("
                f"(Get-Content -Raw -LiteralPath '{escaped}'), [ref]$e) | Out-Null; "
                "if ($e.Count -eq 0) { Write-Output 'OK' } else { "
                "$e | Select-Object -First 5 | ForEach-Object { Write-Output ('Line ' + $_.Token.StartLine + ': ' + $_.Message) } }"
            )
            proc = subprocess.run([ps, "-NoProfile", "-Command", cmd], capture_output=True, timeout=8, check=False)
            out = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
            if out == "OK":
                return "[Auto-Lint: PowerShell syntax OK]"
            if out:
                return f"[Auto-Lint: PS1 SYNTAX ERROR]\n{out[:800]}"
        except Exception:
            return None

    return None


def _outline_python(path: Path) -> List[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(text, filename=str(path))
    items: List[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            end = getattr(node, "end_lineno", node.lineno)
            items.append(f"  L{node.lineno}-{end}: class {node.name}")
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    send = getattr(sub, "end_lineno", sub.lineno)
                    args = [a.arg for a in sub.args.args[:6]]
                    prefix = "async def" if isinstance(sub, ast.AsyncFunctionDef) else "def"
                    items.append(f"    L{sub.lineno}-{send}: {prefix} {sub.name}({', '.join(args)})")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno)
            args = [a.arg for a in node.args.args[:6]]
            prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            items.append(f"  L{node.lineno}-{end}: {prefix} {node.name}({', '.join(args)})")
    return items


def _outline_js(path: Path) -> List[str]:
    items: List[str] = []
    for idx, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        m = JS_SYMBOL_RE.match(line)
        if m:
            snippet = line.strip()
            if len(snippet) > 95:
                snippet = snippet[:95] + "..."
            items.append(f"  L{idx}: {snippet}")
    return items


def _outline_markdown(path: Path) -> List[str]:
    items: List[str] = []
    for idx, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if re.match(r"^#{1,3}\s+\S", line):
            items.append(f"  L{idx}: {line.strip()[:95]}")
    return items


def generate_code_outline(
    target: Path,
    workspace_root: Path,
    *,
    max_files: int = 80,
    max_symbols_per_file: int = 45,
) -> str:
    """Build a compact Repo Map listing classes/functions/headings with line numbers."""
    files: List[Path] = []
    supported = {".py", ".js", ".cjs", ".mjs", ".ts", ".tsx", ".md"}

    if target.is_file():
        files = [target]
    else:
        for root, dirs, fnames in os.walk(target):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_OUTLINE_DIRS and not d.startswith("."))
            rp = Path(root)
            for fn in sorted(fnames):
                fp = rp / fn
                if fp.suffix.lower() in supported:
                    files.append(fp)
                    if len(files) >= max_files:
                        break
            if len(files) >= max_files:
                break

    if not files:
        return f"No supported source/markdown files found under {target}."

    lines: List[str] = [f"Repo Outline ({len(files)} file(s)):"]
    for fp in files:
        try:
            disp = fp.resolve().relative_to(workspace_root).as_posix()
        except ValueError:
            disp = str(fp)
        ext = fp.suffix.lower()
        try:
            line_cnt = len(fp.read_text(encoding="utf-8", errors="replace").splitlines())
            if ext == ".py":
                syms = _outline_python(fp)
            elif ext in (".js", ".cjs", ".mjs", ".ts", ".tsx"):
                syms = _outline_js(fp)
            else:
                syms = _outline_markdown(fp)
        except Exception as exc:
            lines.append(f"- {disp} [parse error: {exc}]")
            continue

        lines.append(f"- {disp} ({line_cnt} lines)")
        if syms:
            lines.extend(syms[:max_symbols_per_file])
            if len(syms) > max_symbols_per_file:
                lines.append(f"  ... [+{len(syms) - max_symbols_per_file} more symbols]")
    return "\n".join(lines)


def _find_hunk_index(file_lines: List[str], expected_old: List[str], start_hint: int = 0) -> int:
    """Find matching position for hunk lines: exact first, then trimmed-whitespace fallback."""
    if not expected_old:
        return max(0, min(start_hint, len(file_lines)))
    n = len(expected_old)
    # 1. Exact match (search from start_hint first, then whole file)
    for start in list(range(max(0, start_hint), len(file_lines) - n + 1)) + list(range(0, max(0, start_hint))):
        if file_lines[start : start + n] == expected_old:
            return start
    # 2. Trailing-whitespace normalized match
    norm_old = [s.rstrip() for s in expected_old]
    for start in range(0, len(file_lines) - n + 1):
        if [s.rstrip() for s in file_lines[start : start + n]] == norm_old:
            return start
    # 3. Leading+trailing whitespace stripped match (only if >= 2 non-empty lines to stay safe)
    stripped_old = [s.strip() for s in expected_old]
    if sum(1 for s in stripped_old if s) >= 2:
        for start in range(0, len(file_lines) - n + 1):
            if [s.strip() for s in file_lines[start : start + n]] == stripped_old:
                return start
    return -1


def _parse_codex_patch(patch_text: str) -> List[Tuple[str, str, List[List[str]]]]:
    """Parse Codex `*** Begin Patch` format into [(op, path, hunks)]."""
    lines = patch_text.replace("\r\n", "\n").splitlines()
    ops: List[Tuple[str, str, List[List[str]]]] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("*** Begin Patch") or ln.startswith("*** End Patch"):
            i += 1
            continue
        if ln.startswith("*** Add File:"):
            path = ln.split(":", 1)[1].strip()
            i += 1
            body: List[str] = []
            while i < len(lines) and not lines[i].startswith("*** "):
                body.append(lines[i][1:] if lines[i].startswith("+") else lines[i])
                i += 1
            ops.append(("add", path, [body]))
            continue
        if ln.startswith("*** Delete File:"):
            path = ln.split(":", 1)[1].strip()
            ops.append(("delete", path, []))
            i += 1
            continue
        if ln.startswith("*** Update File:"):
            path = ln.split(":", 1)[1].strip()
            i += 1
            hunks: List[List[str]] = []
            curr: List[str] = []
            while i < len(lines) and not lines[i].startswith("*** "):
                cur_line = lines[i]
                if cur_line.startswith("@@"):
                    if curr:
                        hunks.append(curr)
                        curr = []
                elif cur_line.startswith((" ", "+", "-")):
                    curr.append(cur_line)
                elif cur_line == "":
                    curr.append(" ")
                i += 1
            if curr:
                hunks.append(curr)
            ops.append(("update", path, hunks))
            continue
        i += 1
    return ops


def _parse_unified_diff(patch_text: str) -> List[Tuple[str, str, List[List[str]]]]:
    """Parse standard git/unified diff (`--- a/...` / `+++ b/...`) into [(op, path, hunks)]."""
    lines = patch_text.replace("\r\n", "\n").splitlines()
    ops: List[Tuple[str, str, List[List[str]]]] = []
    i = 0
    while i < len(lines):
        if lines[i].startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            old_name = lines[i][4:].strip().split("\t")[0]
            new_name = lines[i + 1][4:].strip().split("\t")[0]
            if old_name.startswith("a/"):
                old_name = old_name[2:]
            if new_name.startswith("b/"):
                new_name = new_name[2:]
            i += 2
            hunks: List[List[str]] = []
            curr: List[str] = []
            while i < len(lines) and not (lines[i].startswith("--- ") or lines[i].startswith("diff --git ")):
                ln = lines[i]
                if ln.startswith("@@"):
                    if curr:
                        hunks.append(curr)
                        curr = []
                elif ln.startswith((" ", "+", "-")):
                    curr.append(ln)
                elif ln.startswith("\\ No newline"):
                    pass
                i += 1
            if curr:
                hunks.append(curr)

            if old_name == "/dev/null":
                added = [ln[1:] for h in hunks for ln in h if ln.startswith("+")]
                ops.append(("add", new_name, [added]))
            elif new_name == "/dev/null":
                ops.append(("delete", old_name, []))
            else:
                ops.append(("update", new_name, hunks))
            continue
        i += 1
    return ops


def apply_unified_patch(engine: Any, patch_text: str) -> str:
    """Apply multi-file Codex patch or unified diff with fuzzy matching, backup, and Auto-Lint."""
    raw = (patch_text or "").strip()
    if not raw:
        raise ValueError("Missing required parameter: patch")

    if "*** Update File:" in raw or "*** Add File:" in raw or "*** Delete File:" in raw:
        ops = _parse_codex_patch(raw)
    else:
        ops = _parse_unified_diff(raw)

    if not ops:
        raise ValueError(
            "Could not parse any file operations in `patch`. "
            "Use Codex `*** Begin Patch` / `*** Update File: <path>` or standard `--- a/... +++ b/...` unified diff."
        )

    reports: List[str] = []
    for op, raw_path, hunks in ops:
        if op == "add":
            target, disp = engine.resolve_safe_path(raw_path, allow_missing=True, for_write=True)
            content = "\n".join(hunks[0]) + ("\n" if hunks[0] else "")
            engine._record_backup("apply_patch:add", target, disp)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content.encode("utf-8"))
            lint = auto_lint_file(target)
            reports.append(f"[ADD] {disp} ({len(hunks[0])} lines)" + (f" {lint}" if lint else ""))

        elif op == "delete":
            target, disp = engine.resolve_safe_path(raw_path, allow_missing=False, for_write=True)
            if target.is_dir():
                raise ValueError(f"Refusing to delete directory in patch: {disp}")
            engine._record_backup("apply_patch:delete", target, disp)
            target.unlink()
            reports.append(f"[DELETE] {disp}")

        elif op == "update":
            target, disp = engine.resolve_safe_path(raw_path, allow_missing=False, for_write=True)
            if not target.is_file():
                raise ValueError(f"Not a file: {disp}")
            raw_bytes = target.read_bytes()
            use_crlf = b"\r\n" in raw_bytes
            orig_text = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n")
            had_trailing_nl = orig_text.endswith("\n")
            file_lines = orig_text.splitlines()

            cursor = 0
            for h_idx, hunk in enumerate(hunks, start=1):
                old_block = [ln[1:] for ln in hunk if ln.startswith((" ", "-"))]
                new_block = [ln[1:] for ln in hunk if ln.startswith((" ", "+"))]
                pos = _find_hunk_index(file_lines, old_block, cursor)
                if pos == -1:
                    preview = "\n".join(old_block[:4])
                    raise ValueError(
                        f"Patch hunk #{h_idx} failed to match in {disp}.\n"
                        f"Expected context starting with:\n{preview}\n"
                        "Read the latest lines with read_file and retry."
                    )
                file_lines[pos : pos + len(old_block)] = new_block
                cursor = pos + len(new_block)

            engine._record_backup("apply_patch:update", target, disp)
            updated_lf = "\n".join(file_lines) + ("\n" if had_trailing_nl else "")
            out_bytes = (updated_lf.replace("\n", "\r\n") if use_crlf else updated_lf).encode("utf-8")
            target.write_bytes(out_bytes)

            diff_lines = list(
                difflib.unified_diff(
                    orig_text.splitlines(),
                    updated_lf.splitlines(),
                    fromfile=f"a/{disp}",
                    tofile=f"b/{disp}",
                    n=1,
                    lineterm="",
                )
            )
            diff_preview = "\n".join(diff_lines[:40])
            lint = auto_lint_file(target)
            msg = f"[UPDATE] {disp} ({len(hunks)} hunk(s))" + (f" {lint}" if lint else "")
            if diff_preview:
                msg += "\n" + diff_preview
            reports.append(msg)

    return f"Applied patch across {len(ops)} file(s):\n" + "\n\n".join(reports)


def get_project_context(workspace: Path) -> str:
    """Collect Codex-style project memory: AGENTS.md / README digest + git status + top-level dirs."""
    parts: List[str] = [f"Project Context for: {workspace}"]

    # 1. Git branch & dirty status
    git_exe = shutil.which("git")
    if git_exe and (workspace / ".git").exists():
        try:
            br = subprocess.run(
                [git_exe, "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=str(workspace),
                capture_output=True,
                timeout=4,
                check=False,
            )
            st = subprocess.run(
                [git_exe, "status", "--short"],
                cwd=str(workspace),
                capture_output=True,
                timeout=4,
                check=False,
            )
            branch = (br.stdout or b"").decode("utf-8", errors="replace").strip()
            status_lines = (st.stdout or b"").decode("utf-8", errors="replace").strip().splitlines()
            parts.append(f"Git Branch: {branch} ({len(status_lines)} changed file(s))")
            if status_lines:
                parts.append("Git Status:\n" + "\n".join("  " + s for s in status_lines[:30]))
        except Exception:
            pass

    # 2. Project instruction files (AGENTS.md / CLAUDE.md / README.md)
    for fname in ("AGENTS.md", "CLAUDE.md", "README.md"):
        fpath = workspace / fname
        if fpath.is_file():
            try:
                text = fpath.read_text(encoding="utf-8", errors="replace").strip()
                if len(text) > 3500:
                    text = text[:3500] + "\n... [truncated]"
                parts.append(f"\n=== {fname} ===\n{text}")
                if fname in ("AGENTS.md", "CLAUDE.md"):
                    break
            except OSError:
                pass

    # 3. Compact top-level entries
    try:
        entries = sorted(workspace.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        visible = [
            (e.name + "/") if e.is_dir() else e.name
            for e in entries
            if not e.name.startswith(".") and e.name not in IGNORED_OUTLINE_DIRS
        ][:60]
        parts.append("\nTop-level entries: " + ", ".join(visible))
    except OSError:
        pass

    return "\n".join(parts)
