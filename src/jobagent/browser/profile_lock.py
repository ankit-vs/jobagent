"""Detect whether Chrome is already using the agent's dedicated profile directory."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from ..lock import pid_alive


class ProfileInUse(Exception):
    def __init__(self, user_data_dir: Path, pids: list[int]) -> None:
        shown = ", ".join(str(p) for p in pids[:5])
        super().__init__(
            f"Chrome is already running with the agent profile ({user_data_dir}); pids: {shown}. "
            "Close that Chrome window (Cmd+Q) and retry."
        )
        self.pids = pids


def singleton_lock_pid(user_data_dir: Path) -> int | None:
    """Chrome writes SingletonLock as a symlink to '<hostname>-<pid>'."""
    try:
        target = os.readlink(user_data_dir / "SingletonLock")
    except OSError:
        return None
    pid = target.rpartition("-")[2]
    return int(pid) if pid.isdigit() else None


def parse_ps_output(text: str, user_data_dir: Path) -> list[int]:
    needle = f"--user-data-dir={user_data_dir}"
    found: list[int] = []
    for line in text.splitlines():
        line = line.strip()
        pid_s, _, cmd = line.partition(" ")
        if not pid_s.isdigit():
            continue
        idx = cmd.find(needle)
        if idx < 0:
            continue
        end = idx + len(needle)
        if end == len(cmd) or cmd[end].isspace():
            found.append(int(pid_s))
    return [p for p in found if p != os.getpid()]


def find_profile_processes(user_data_dir: Path) -> list[int]:
    pids: list[int] = []
    try:
        out = subprocess.run(
            ["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=10, check=False
        ).stdout
        pids = parse_ps_output(out, user_data_dir)
    except Exception:  # noqa: BLE001 - ps unavailable: fall back to SingletonLock only
        pass
    lock_pid = singleton_lock_pid(user_data_dir)
    if lock_pid and pid_alive(lock_pid) and lock_pid not in pids:
        pids.append(lock_pid)
    return sorted(pids)


def stale_singleton_lock(user_data_dir: Path) -> bool:
    pid = singleton_lock_pid(user_data_dir)
    return pid is not None and not pid_alive(pid)
