#!/usr/bin/env python3
"""Claude Code hook (PreToolUse on Bash): deterministic checks before a command runs.

Reads the hook JSON from stdin. Exit 2 blocks the command and shows the reason to Claude.
1. `git commit` / `git push`: scan staged files or the diff for personal data and secrets.
2. Text that leaves the machine (`git commit -m`, `gh ... --body/-f/-F/--input`): scan it too.
3. Raw `gh` access to review and comment text is blocked: use `scripts/pr_guard.py`, which only
   shows and answers comments from trusted accounts (a stranger's comment is a prompt-injection
   channel).
Any other command passes untouched. This is a tripwire for plain commands, not a sandbox: a
command built through `bash -c`, variables or encoding can slip past it, which is why the same
rules are also in `.claude/settings.json` and the owner reviews PRs that touch guardrail files.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SCAN = Path(__file__).resolve().parents[1] / "scan_personal.py"
GUARD = "scripts/pr_guard.py"

SEGMENT_SPLIT = re.compile(r"\|\||&&|[;|\n]")
REVIEW_SURFACE = re.compile(
    r"\bgh\s+api\b.*(/comments|/reviews|review_threads|/issues/\d+/comments|graphql)"
    r"|\bgh\s+pr\s+(comment|review)\b|\bgh\s+pr\s+view\b.*--comments|\bgh\s+issue\s+(comment|view)\b",
    re.S,
)
OUTBOUND_TEXT = re.compile(r"\bgh\s+(api|pr|issue|release)\b|\bgit\s+(commit|tag)\b")
REFERENCED_FILE = re.compile(r"(?:@|--input\s+|--body-file\s+|-F\s+)([\w./~-]+\.(?:json|txt|md))")


def scan(*args: str) -> str:
    res = subprocess.run([sys.executable, str(SCAN), *args], capture_output=True, text=True)
    return res.stdout if res.returncode else ""


def segments(command: str) -> list[str]:
    return [s.strip() for s in SEGMENT_SPLIT.split(command) if s.strip()]


def review_surface_problem(command: str) -> str | None:
    for seg in segments(command):
        if GUARD in seg and re.match(r"(?:python3?\s+)?(?:\./)?" + re.escape(GUARD), seg):
            continue
        if REVIEW_SURFACE.search(seg):
            return (
                "Blocked: reading or writing PR comments and reviews goes through "
                f"`python {GUARD}` only (it shows trusted accounts' text and refuses the rest)."
            )
    return None


def outbound_text_findings(command: str) -> str:
    out = ""
    for seg in segments(command):
        if not OUTBOUND_TEXT.search(seg) or GUARD in seg:
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as t:
            t.write(seg)
        files = [t.name] + [
            f for f in REFERENCED_FILE.findall(seg) if Path(f).expanduser().is_file()
        ]
        out += scan(*[str(Path(f).expanduser()) for f in files])
        Path(t.name).unlink(missing_ok=True)
    return out


def main() -> int:
    try:
        command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
    except (ValueError, AttributeError):
        return 0
    if not isinstance(command, str):
        return 0
    problem = review_surface_problem(command)
    if problem:
        sys.stderr.write(problem + "\n")
        return 2
    found = outbound_text_findings(command)
    if found:
        sys.stderr.write("Blocked: text in this command contains personal data.\n" + found)
        return 2
    if re.search(r"\bgit\s+commit\b", command):
        found = scan("--staged")
    elif re.search(r"\bgit\s+push\b", command):
        found = scan("--diff", "origin/main")
    else:
        return 0
    if found:
        sys.stderr.write("Blocked: personal data or a forbidden file was found.\n" + found)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
