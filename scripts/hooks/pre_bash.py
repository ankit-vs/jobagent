#!/usr/bin/env python3
"""Claude Code hook (PreToolUse on Bash): tripwires that run before a command.

Reads the hook JSON from stdin. Exit 2 blocks the command and shows the reason to Claude.
1. `git commit` / `git push`: scan staged files or the diff for personal data and secrets.
2. A command that starts with `gh api|pr|issue|release` or `git commit|tag`: the WHOLE command text
   (including heredoc bodies) and any file it points to (`--input`, `--body-file`, `-F`, `@file`)
   is scanned for personal data.
3. Raw reading or writing of PR comments and reviews through `gh`, `curl` or `wget` is blocked:
   use `scripts/pr_guard.py`, which shows only trusted accounts' text (a stranger's comment is a
   prompt-injection channel).
If the scanner itself fails, the command is blocked (fail closed). Any other command passes.
This is a tripwire for plain commands, not a sandbox: `bash -c`, variables, encoding or a tool such
as WebFetch can get around it. Known open route: commit messages of a fetched PR branch (`git log`).
The same rules are in `.claude/settings.json`, and the owner reviews PRs that touch these files.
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

SEGMENT_SPLIT = re.compile(r"\|\||&&|[;|&\n`]|\$\(")
LEADING = re.compile(r"^[\s({]*(?:\w+=\S*\s+)*")  # spaces, brackets and VAR=value prefixes
GUARD_CALL = re.compile(r"^(?:python3?\s+)?(?:\./)?" + re.escape(GUARD) + r"\b")
REVIEW_SURFACE = re.compile(
    r"^gh\s+api\b.*(/comments|/reviews|review_threads|/timeline|/events)"
    r"|^gh\s+api\b.*graphql.*(comments|reviews|reviewThreads|timeline)"
    r"|^gh\s+pr\s+(comment|review)\b"
    r"|^gh\s+pr\s+close\b.*(--comment|\s-c\b)"
    r"|^gh\s+(pr|issue)\s+view\b.*(--comments|\s-c\b|--json\s+\S*(comments|reviews))"
    r"|^gh\s+issue\s+comment\b"
    r"|^(curl|wget)\b.*api\.github\.com",
    re.S,
)
OUTBOUND_START = re.compile(r"^(?:gh\s+(?:api|pr|issue|release)\b|git\s+(?:commit|tag)\b)")
REFERENCED_FILE = re.compile(
    r"(?:--input|--body-file|--notes-file|--file|-F)(?:=|\s+)(?:\w+=)?@?([^\s'\"]+)"
    r"|=@([^\s'\"]+)"
)


def scan(*args: str) -> tuple[int, str]:
    """(exit code, output) of the personal-data scan; a crash is a non-zero code."""
    res = subprocess.run([sys.executable, str(SCAN), *args], capture_output=True, text=True)
    return res.returncode, res.stdout + res.stderr


def starts(command: str) -> list[str]:
    """Each simple command of the line, without leading VAR=value words."""
    out = []
    for seg in SEGMENT_SPLIT.split(command):
        seg = LEADING.sub("", seg).strip()
        if seg:
            out.append(seg)
    return out


def review_surface_problem(command: str) -> str | None:
    for seg in starts(command):
        if GUARD_CALL.match(seg):
            continue
        if REVIEW_SURFACE.search(seg):
            return (
                "Blocked: reading or writing PR comments and reviews goes through "
                f"`python {GUARD}` only (it shows trusted accounts' text and refuses the rest)."
            )
    return None


def outbound_text_findings(command: str) -> tuple[int, str]:
    segs = [s for s in starts(command) if not GUARD_CALL.match(s)]
    if not any(OUTBOUND_START.match(s) for s in segs):
        return 0, ""
    files = []
    for m in REFERENCED_FILE.finditer(command):
        f = Path(next(g for g in m.groups() if g)).expanduser()
        if f.is_file():
            files.append(str(f))
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as t:
        t.write(command)
    try:
        return scan(t.name, *files)
    finally:
        Path(t.name).unlink(missing_ok=True)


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
    rc, out = outbound_text_findings(command)
    if rc:
        sys.stderr.write(
            "Blocked: text in this command has personal data (or the scan failed).\n" + out
        )
        return 2
    if re.search(r"\bgit\s+commit\b", command):
        rc, out = scan("--staged")
    elif re.search(r"\bgit\s+push\b", command):
        rc, out = scan("--diff", "origin/main")
    else:
        return 0
    if rc:
        sys.stderr.write("Blocked: personal data, a forbidden file, or a failed scan.\n" + out)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
