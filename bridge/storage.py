"""Persistent on-disk Checkpoint Store & Recent Workspaces manager for Bridge v3.1.

- Survives Bridge/Windows restarts (keeps last 30 checkpoint batches on disk under
  `~/.web_local_agent/checkpoints/`).
- Auto-prunes old output/task cache files older than 7 days on startup.
- Tracks recent 5 workspaces in `~/.web_local_agent/recent_workspaces.json`.
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


MAX_CHECKPOINT_BATCHES = 30
MAX_RECENT_WORKSPACES = 5
MAX_SNAPSHOT_BYTES = 20 * 1024 * 1024


@dataclass
class CheckpointEntry:
    timestamp: float
    action: str
    display_path: str
    abs_path: str
    existed: bool
    blob_name: Optional[str]
    checkpoint_id: str


class PersistentCheckpointStore:
    """Stores reversible file mutation snapshots on disk grouped by checkpoint_id."""

    def __init__(self, state_dir: Path, *, max_batches: int = MAX_CHECKPOINT_BATCHES) -> None:
        self.base_dir = state_dir / "checkpoints"
        self.blobs_dir = self.base_dir / "blobs"
        self.index_path = self.base_dir / "index.json"
        self.max_batches = max_batches
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.blobs_dir.mkdir(parents=True, exist_ok=True)
        self.entries: List[CheckpointEntry] = []
        self._load()

    def _load(self) -> None:
        if not self.index_path.is_file():
            self.entries = []
            return
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
            self.entries = [CheckpointEntry(**item) for item in raw if isinstance(item, dict)]
        except Exception:
            self.entries = []

    def _save(self) -> None:
        data = [asdict(e) for e in self.entries]
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.index_path)

    def _prune_old_batches(self) -> None:
        batch_order: List[str] = []
        for e in self.entries:
            if e.checkpoint_id not in batch_order:
                batch_order.append(e.checkpoint_id)
        if len(batch_order) <= self.max_batches:
            return
        drop_ids = set(batch_order[: len(batch_order) - self.max_batches])
        kept: List[CheckpointEntry] = []
        for e in self.entries:
            if e.checkpoint_id in drop_ids:
                if e.blob_name:
                    p = self.blobs_dir / e.blob_name
                    if p.exists():
                        try:
                            p.unlink()
                        except OSError:
                            pass
            else:
                kept.append(e)
        self.entries = kept

    def record(self, action: str, abs_path: Path, display_path: str, checkpoint_id: str) -> None:
        existed = abs_path.exists() and abs_path.is_file()
        blob_name: Optional[str] = None
        if existed:
            try:
                if abs_path.stat().st_size <= MAX_SNAPSHOT_BYTES:
                    blob_name = f"{checkpoint_id}_{secrets.token_hex(4)}.bak"
                    (self.blobs_dir / blob_name).write_bytes(abs_path.read_bytes())
            except OSError:
                blob_name = None

        self.entries.append(
            CheckpointEntry(
                timestamp=time.time(),
                action=action,
                display_path=display_path,
                abs_path=str(abs_path),
                existed=existed,
                blob_name=blob_name,
                checkpoint_id=checkpoint_id,
            )
        )
        self._prune_old_batches()
        self._save()

    def count_entries(self) -> int:
        return len(self.entries)

    def count_batches(self) -> int:
        seen: List[str] = []
        for e in self.entries:
            if not seen or seen[-1] != e.checkpoint_id:
                seen.append(e.checkpoint_id)
        return len(seen)

    def pop_last(self, *, scope: str = "batch") -> List[CheckpointEntry]:
        if not self.entries:
            return []
        if scope == "batch":
            cid = self.entries[-1].checkpoint_id
            popped: List[CheckpointEntry] = []
            while self.entries and self.entries[-1].checkpoint_id == cid:
                popped.append(self.entries.pop())
        else:
            popped = [self.entries.pop()]
        self._save()
        return popped

    def read_and_delete_blob(self, entry: CheckpointEntry) -> Optional[bytes]:
        if not entry.blob_name:
            return None
        p = self.blobs_dir / entry.blob_name
        if not p.is_file():
            return None
        data = p.read_bytes()
        try:
            p.unlink()
        except OSError:
            pass
        return data

    def clear(self) -> None:
        for e in self.entries:
            if e.blob_name:
                p = self.blobs_dir / e.blob_name
                if p.exists():
                    try:
                        p.unlink()
                    except OSError:
                        pass
        self.entries = []
        self._save()


def load_recent_workspaces(state_dir: Path) -> List[str]:
    p = state_dir / "recent_workspaces.json"
    if not p.is_file():
        return []
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
        return [str(x) for x in items if isinstance(x, str) and Path(x).is_dir()][:MAX_RECENT_WORKSPACES]
    except Exception:
        return []


def record_recent_workspace(state_dir: Path, workspace: Path) -> List[str]:
    ws_str = str(workspace.resolve())
    existing = [x for x in load_recent_workspaces(state_dir) if x.lower() != ws_str.lower()]
    updated = [ws_str, *existing][:MAX_RECENT_WORKSPACES]
    try:
        (state_dir / "recent_workspaces.json").write_text(
            json.dumps(updated, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass
    return updated


def prune_stale_cache(state_dir: Path, *, max_age_days: int = 7) -> int:
    """Remove old output spill files and background task logs older than max_age_days."""
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for sub in ("outputs", "tasks"):
        d = state_dir / sub
        if not d.is_dir():
            continue
        for f in d.iterdir():
            if not f.is_file():
                continue
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except OSError:
                pass
    return removed
