#!/usr/bin/env python3
"""Scan files for personal data and secrets before they reach the public repo.

    python scripts/scan_personal.py              # every tracked file (default; used by CI)
    python scripts/scan_personal.py --staged     # files staged for commit (git hook, Claude hook)
    python scripts/scan_personal.py --diff BASE  # files changed since BASE (e.g. origin/main)
    python scripts/scan_personal.py FILE...      # exactly these files (e.g. a review comment draft)

Checks: forbidden file types, email addresses outside an allow-list, phone numbers written with a
country code ("+" or "00"), Indian mobile numbers written locally (10 digits starting 6-9, with
or without 0/91, grouped 5-5, 3-3-4 or 4-3-3, separated by space, "." or "-"), common secret
shapes, and your own terms from a LOCAL blocklist (`$JOBAGENT_SCAN_BLOCKLIST` or
`~/.job-agent/blocklist.txt`, one term per line, never committed). Put your own number in other
formats (US/UK local, ...), your name and similar words in the blocklist: no pattern can know
them. A line containing `scan:ignore` is skipped; ids after `=` or `/` in a URL are not numbers.
Matches are masked in the output so the log itself does not leak the value.
Exit code 0 = clean, 1 = findings.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN_NAMES = (
    "profile.yaml",
    "answers.yaml",
    "skip_questions.yaml",
    "resume.txt",
    "config.json",
    "jobagent.db",
    "run.log",
)
FORBIDDEN_SUFFIXES = (".pdf", ".docx", ".db", ".db-wal", ".db-shm", ".zip", ".log", ".png", ".jpg")
SKIP_CONTENT_SUFFIXES = (".png", ".jpg", ".pdf", ".docx", ".zip", ".db", ".pyc")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
ALLOWED_EMAIL_DOMAINS = ("example.com", "example.org", "example.net", "noreply.github.com")
# Dummy values already used by tests and examples (exact matches only).
ALLOWED_EMAILS = {"a@b.co", "jane@x.com", "me@x.com", "python@3.12"}
ALLOWED_PHONE_CORES = {"9876543210", "1234567890"}  # last 10 digits of known dummies
_NOT_DIGIT_BEFORE = r"(?<![\d+=/])(?<!\d\.)(?<!\d-)"
_SEP = r"[ .-]?"
# Number with a country code: "+" or "00", then 8 to 14 digits in groups (separators optional).
PHONE = re.compile(
    r"(?<![\w+])(?:\+|00)\d{1,3}"
    + _SEP
    + r"\(?\d{2,5}\)?"
    + _SEP
    + r"\d{3,5}"
    + _SEP
    + r"\d{3,5}(?!\d)"
)
# Indian mobile written locally: optional 0 / 91 / 0091, then 10 digits starting 6-9 as 5-5, 3-3-4
# or 4-3-3. A letter or "." before it (for example "ph.") does not hide it.
LOCAL_PHONE = re.compile(
    _NOT_DIGIT_BEFORE
    + r"(?:(?:0091|91|0)"
    + _SEP
    + r")?(?:[6-9]\d{4}"
    + _SEP
    + r"\d{5}|[6-9]\d{2}"
    + _SEP
    + r"\d{3}"
    + _SEP
    + r"\d{4}|[6-9]\d{3}"
    + _SEP
    + r"\d{3}"
    + _SEP
    + r"\d{3})(?![\d]|[.-]\d)"
)
# The commit id that pins a GitHub Action (`uses: owner/repo@<40 or 64 hex digits>`) can hold 10
# digits that look like a mobile number; it is not one. Only this form is skipped: a hex id anywhere
# else is scanned, so digits cannot hide in a hex-looking string in a doc, a test or a config.
USES_PIN = re.compile(
    r"(\buses:\s*[\w./-]+@)(?=[0-9a-f]*[a-f])(?:[0-9a-f]{64}|[0-9a-f]{40})\b", re.IGNORECASE
)
SECRETS = (
    ("api key", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("api key", re.compile(r"\bsk-[A-Za-z0-9]{20,}")),
    ("token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    (
        "assigned secret (unquoted)",
        re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\s*[:=]\s*[A-Za-z0-9_/+=.-]{24,}"),
    ),
    (
        "assigned secret",
        re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*['\"][^'\"\s]{16,}['\"]"),
    ),
)


def mask(text: str) -> str:
    return text[:2] + "***" + text[-1:] if len(text) > 4 else "***"


def git(*args: str) -> list[str]:
    out = subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


def blocklist() -> list[str]:
    path = Path(
        os.environ.get("JOBAGENT_SCAN_BLOCKLIST", Path.home() / ".job-agent" / "blocklist.txt")
    )
    if not path.is_file():
        return []
    return [
        t.strip().lower()
        for t in path.read_text().splitlines()
        if t.strip() and not t.startswith("#")
    ]


def scan_line(line: str, terms: list[str], honor_ignore: bool = True) -> list[str]:
    if honor_ignore and "scan:ignore" in line:
        return []
    found = []
    for m in EMAIL.finditer(line):
        addr = m.group().lower()
        if addr not in ALLOWED_EMAILS and not addr.endswith(ALLOWED_EMAIL_DOMAINS):
            found.append(f"email {mask(addr)}")
    seen: list[tuple[int, int]] = []
    no_ids = USES_PIN.sub(r"\1pinned", line)
    for m in (*PHONE.finditer(no_ids), *LOCAL_PHONE.finditer(no_ids)):
        if any(m.start() < e and s < m.end() for s, e in seen):
            continue  # the same number matched by both patterns: report it once
        seen.append((m.start(), m.end()))
        if re.sub(r"\D", "", m.group())[-10:] not in ALLOWED_PHONE_CORES:
            found.append(f"phone {mask(m.group())}")
    found += [f"{kind} {mask(m.group())}" for kind, rx in SECRETS for m in rx.finditer(line)]
    low = line.lower()
    found += [f"blocklist term {mask(t)}" for t in terms if t in low]
    return found


def scan_file(path: str, terms: list[str], honor_ignore: bool = True) -> list[str]:
    """`honor_ignore=False` is for outgoing text: nobody may mark a line as exempt."""
    name = Path(path).name
    if name in FORBIDDEN_NAMES or name.endswith(FORBIDDEN_SUFFIXES):
        return [f"{path}: forbidden file type ({name})"]
    if name.endswith(SKIP_CONTENT_SUFFIXES) or not Path(path).is_file():
        return []
    problems = []
    for no, line in enumerate(Path(path).read_text(errors="ignore").splitlines(), 1):
        problems += [f"{path}:{no}: {kind}" for kind in scan_line(line, terms, honor_ignore)]
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--diff", metavar="BASE")
    ap.add_argument("paths", nargs="*", help="scan exactly these files instead of the repo")
    args = ap.parse_args()
    if args.paths:
        files = args.paths
    elif args.staged:
        files = git("diff", "--cached", "--name-only", "--diff-filter=ACMR")
    elif args.diff:
        files = git("diff", "--name-only", "--diff-filter=ACMR", f"{args.diff}...HEAD")
    else:
        files = git("ls-files")
    terms = blocklist()
    problems = [p for f in files for p in scan_file(f, terms)]
    for p in problems:
        print(f"FOUND  {p}")
    print(
        f"scan_personal: {len(files)} files, {len(problems)} findings"
        f" (blocklist: {len(terms)} term{'' if len(terms) == 1 else 's'})"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
