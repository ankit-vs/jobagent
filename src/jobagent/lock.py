"""Single-instance run lock (PID file with stale detection)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .db import utcnow_iso


class AlreadyRunning(Exception):
    def __init__(self, holder: LockInfo) -> None:
        super().__init__(
            f"another run is active (pid {holder.pid}, run {holder.run_id}, "
            f"command '{holder.command}', since {holder.started_at})"
        )
        self.holder = holder


@dataclass
class LockInfo:
    pid: int
    run_id: str
    command: str
    started_at: str


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_lock(path: Path) -> LockInfo | None:
    """None if no lock file or unreadable (after one short retry for a half-written file)."""
    for attempt in range(2):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return LockInfo(
                pid=int(data["pid"]),
                run_id=str(data["run_id"]),
                command=str(data.get("command", "")),
                started_at=str(data.get("started_at", "")),
            )
        except FileNotFoundError:
            return None
        except (ValueError, KeyError, TypeError, OSError):
            if attempt == 0:
                time.sleep(0.2)
    return None


def lock_state(path: Path) -> tuple[str, LockInfo | None]:
    """('none'|'held'|'stale', info)."""
    if not path.exists():
        return "none", None
    info = read_lock(path)
    if info is None:
        return "stale", None
    return ("held" if pid_alive(info.pid) else "stale"), info


def acquire_lock(path: Path, run_id: str, command: str) -> bool:
    """Take the lock. Returns True if a stale lock was cleared. Raises AlreadyRunning."""
    cleared_stale = False
    for _ in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            state, info = lock_state(path)
            if state == "held" and info is not None:
                raise AlreadyRunning(info) from None
            try:
                path.unlink()
                cleared_stale = True
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(LockInfo(os.getpid(), run_id, command, utcnow_iso())), f)
        return cleared_stale
    holder = read_lock(path) or LockInfo(0, "unknown", "unknown", "")
    raise AlreadyRunning(holder)


def release_lock(path: Path, run_id: str) -> None:
    """Remove the lock only if we still own it."""
    info = read_lock(path)
    if info is not None and info.run_id != run_id:
        return
    try:
        path.unlink()
    except FileNotFoundError:
        pass
