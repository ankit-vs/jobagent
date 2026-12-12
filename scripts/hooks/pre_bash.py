#!/usr/bin/env python3
"""Claude Code hook (PreToolUse on Bash): scan for personal data before `git commit` or `git push`.

Reads the hook JSON from stdin. Exit 2 blocks the command and shows the findings to Claude.
Any other command passes untouched.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

SCAN = Path(__file__).resolve().parents[1] / "scan_personal.py"


def scan(*args: str) -> int:
    res = subprocess.run([sys.executable, str(SCAN), *args], capture_output=True, text=True)
    if res.returncode:
        sys.stderr.write("Blocked: personal data or a forbidden file was found.\n" + res.stdout)
    return res.returncode


def main() -> int:
    try:
        command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
    except (ValueError, AttributeError):
        return 0
    if re.search(r"\bgit\s+commit\b", command):
        return 2 if scan("--staged") else 0
    if re.search(r"\bgit\s+push\b", command):
        return 2 if scan("--diff", "origin/main") else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
