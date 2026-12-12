#!/usr/bin/env python3
"""Scan files for personal data and secrets before they reach the public repo.

    python scripts/scan_personal.py              # every tracked file (default; used by CI)
    python scripts/scan_personal.py --staged     # files staged for commit (git hook, Claude hook)
    python scripts/scan_personal.py --diff BASE  # files changed since BASE (e.g. origin/main)

Checks: forbidden file types, email addresses and international phone numbers outside an
allow-list, common secret shapes, and your own terms from a LOCAL blocklist
(`$JOBAGENT_SCAN_BLOCKLIST` or `~/.job-agent/blocklist.txt`, one term per line, never committed:
put your real name, email and phone there). A line containing `scan:ignore` is skipped.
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
ALLOWED_PHONE_DIGITS = {"919876543210", "911234567890", "9876543210", "1234567890"}
PHONE = re.compile(r"(?<![\w+])\+\d{1,3}[ -]?\(?\d{2,5}\)?[ -]?\d{3,5}[ -]?\d{3,5}(?!\d)")
# Local Indian mobile format without a "+": 10 digits starting 6-9, optionally written 5 + 5.
LOCAL_PHONE = re.compile(r"(?<![\w.+-])(?:0|91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?![\w-])")
SECRETS = (
    ("api key", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("api key", re.compile(r"\bsk-[A-Za-z0-9]{20,}")),
    ("token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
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


def scan_line(line: str, terms: list[str]) -> list[str]:
    if "scan:ignore" in line:
        return []
    found = []
    for m in EMAIL.finditer(line):
        addr = m.group().lower()
        if addr not in ALLOWED_EMAILS and not addr.endswith(ALLOWED_EMAIL_DOMAINS):
            found.append(f"email {mask(addr)}")
    found += [
        f"phone {mask(m.group())}"
        for m in (*PHONE.finditer(line), *LOCAL_PHONE.finditer(line))
        if re.sub(r"\D", "", m.group()) not in ALLOWED_PHONE_DIGITS
    ]
    found += [f"{kind} {mask(m.group())}" for kind, rx in SECRETS for m in rx.finditer(line)]
    low = line.lower()
    found += [f"blocklist term {mask(t)}" for t in terms if t in low]
    return found


def scan_file(path: str, terms: list[str]) -> list[str]:
    name = Path(path).name
    if name in FORBIDDEN_NAMES or name.endswith(FORBIDDEN_SUFFIXES):
        return [f"{path}: forbidden file type ({name})"]
    if name.endswith(SKIP_CONTENT_SUFFIXES) or not Path(path).is_file():
        return []
    problems = []
    for no, line in enumerate(Path(path).read_text(errors="ignore").splitlines(), 1):
        problems += [f"{path}:{no}: {kind}" for kind in scan_line(line, terms)]
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--diff", metavar="BASE")
    args = ap.parse_args()
    if args.staged:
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
        f"{'' if terms else ' (no local blocklist found)'}"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
