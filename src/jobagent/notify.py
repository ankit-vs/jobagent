"""Best-effort macOS notification (no-op elsewhere)."""

from __future__ import annotations

import subprocess
import sys


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def notify(title: str, message: str) -> bool:
    if sys.platform != "darwin":
        return False
    script = f'display notification "{_esc(message)}" with title "{_esc(title)}"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=5, capture_output=True)
    except Exception:  # noqa: BLE001
        return False
    return True
