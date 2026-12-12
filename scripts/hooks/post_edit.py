#!/usr/bin/env python3
"""Claude Code hook (PostToolUse on Edit/Write): format a Python file after it is changed.

Reads the hook JSON from stdin. Never fails the tool call: formatting is a courtesy, the real
gate is `bash scripts/check.sh`.
"""

from __future__ import annotations

import json
import subprocess
import sys


def main() -> int:
    try:
        path = json.load(sys.stdin).get("tool_input", {}).get("file_path", "")
    except (ValueError, AttributeError):
        return 0
    if isinstance(path, str) and path.endswith(".py"):
        subprocess.run(["ruff", "format", "--quiet", path], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
