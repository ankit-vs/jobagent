#!/usr/bin/env python3
"""Documentation drift checks and reminders, so nobody has to remember them.

    python scripts/docs_check.py                    # checks; exit 1 on a problem (pytest too)
    python scripts/docs_check.py --reminders-only   # docs the changes should touch
    python scripts/docs_check.py --reminders-only --base origin/main --github   # CI

Checks (blocking, also in `tests/test_docs_sync.py`):
  1. every tooling file (script, hook, slash command, agent, workflow) is named in a doc;
  2. every D-xx cited anywhere is defined in docs/DECISIONS.md, and the ids have no gaps;
  3. every repo path in backticks in the docs exists;
  4. CHANGELOG.md and UPDATE_NOTES.md name the current VERSION;
  5. every guardrail file is covered by the CI "guardrail files changed" warning pattern.
Reminders (advice only, never fail): the docs a set of changed files usually needs.
The project tracker (`plan/03-progress-tracker.md`, in the claude.ai Project) is outside the repo,
so it is only ever a reminder.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".venv", "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache"}
TEXT_SUFFIXES = {".py", ".md", ".sh", ".yml", ".yaml", ".json", ".toml", ".txt"}
MAP_DOCS = ("CLAUDE.md", "docs/ARCHITECTURE.md")  # where the repo map and the guardrail list live
TOP_DIRS = ("src", "tests", "scripts", "docs", ".claude", ".github")
ROOT_FILES = {
    "README.md", "CLAUDE.md", "CHANGELOG.md", "UPDATE_NOTES.md", "VERSION", "pyproject.toml",
    "LICENSE", "config.example.json", "profile.example.yaml", "answers.example.yaml",
}  # fmt: skip
# Not checked for dead references: generated or historical text, and illustrative paths.
HISTORICAL = ("CHANGELOG.md", "UPDATE_NOTES.md", "docs/SCHEMA.md", "docs/changelog/")
# Files that change what is trusted; the CI warning must list every one (check.yml, `pattern`).
GUARDRAIL_FILES = (
    "scripts/pr_guard.py", "scripts/review_post.py", "scripts/scan_personal.py", "scripts/check.sh",
    "scripts/docs_check.py", "scripts/setup_dev.sh", "pyproject.toml", "CLAUDE.md",
)  # fmt: skip
GUARDRAIL_DIRS = (".claude/", "scripts/hooks/", "scripts/githooks/", ".github/")


def tracked_files(root: Path = ROOT) -> list[str]:
    """Repo-relative paths of the files in the project (git when available, else a walk)."""
    try:
        out = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard"],
            cwd=root, capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        found = [p for p in out.splitlines() if (root / p).is_file()]
    except (OSError, subprocess.CalledProcessError):
        found = [
            p.relative_to(root).as_posix()
            for p in root.rglob("*")
            if p.is_file() and not SKIP_DIRS & set(p.relative_to(root).parts)
        ]
    return sorted(p for p in found if not SKIP_DIRS & set(Path(p).parts))


def read(root: Path, rel: str) -> str:
    try:
        return (root / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


# 1. tooling files are documented --------------------------------------------------------------
def _is_tooling(path: str) -> bool:
    p = Path(path)
    if "__pycache__" in p.parts:
        return False
    if len(p.parts) == 2 and p.parts[0] == "scripts":
        return p.suffix in {".py", ".sh"}
    return (
        path.startswith(("scripts/hooks/", "scripts/githooks/", ".claude/hooks/"))
        or (path.startswith((".claude/commands/", ".claude/agents/")) and p.suffix == ".md")
        or path == ".claude/review-rubric.md"
        or (path.startswith(".github/workflows/") and p.suffix == ".yml")
    )


def undocumented_tooling(root: Path, files: Iterable[str]) -> list[str]:
    text = "\n".join(read(root, d) for d in MAP_DOCS)
    words = set(re.findall(r"[\w./*-]+", text))
    globs = {
        w for w in words if "*" in w and len(w.replace("*", "")) >= 3 and not w.startswith("*")
    }
    problems = []
    for path in files:
        if not _is_tooling(path):
            continue
        base = Path(path).name
        names = {base, "/" + Path(path).stem} if path.startswith(".claude/commands/") else {base}
        if any(n in text for n in names) or any(fnmatch.fnmatch(base, g) for g in globs):
            continue
        problems.append(f"{path} is not named in {' or '.join(MAP_DOCS)}")
    return problems


# 2. decision ids ------------------------------------------------------------------------------
def decision_problems(root: Path, files: Iterable[str]) -> list[str]:
    table = read(root, "docs/DECISIONS.md")
    defined = {int(m) for m in re.findall(r"^\| D-(\d+) \|", table, re.M)}
    problems = []
    if defined and defined != set(range(1, max(defined) + 1)):
        missing = sorted(set(range(1, max(defined) + 1)) - defined)
        problems.append(f"docs/DECISIONS.md has gaps in its ids: {missing}")
    for path in files:
        if path == "docs/DECISIONS.md" or Path(path).suffix not in TEXT_SUFFIXES:
            continue
        if path.startswith("docs/changelog/") or path == "tests/test_docs_sync.py":
            continue
        for m in set(re.findall(r"\bD-(\d{2,3})\b", read(root, path))):
            if int(m) not in defined:
                problems.append(f"{path} cites D-{m}, which is not in docs/DECISIONS.md")
    return problems


# 3. dead references ---------------------------------------------------------------------------
_PATH = re.compile("^(?:" + "|".join(re.escape(d) for d in TOP_DIRS) + r")/[\w./-]+$")


def _candidate_paths(text: str) -> set[str]:
    out = set()
    for span in re.findall(r"`([^`\n]+)`", text):
        for word in span.split():
            word = re.sub(r"(?::\d+(?:-\d+)?|::\w+)$", "", word.strip(".,;:()"))
            if any(c in word for c in "*<>{}$~|=") or re.search(r"/m[NX]\b|\bN\.md", word):
                continue
            if word in ROOT_FILES or _PATH.match(word):
                out.add(word.rstrip("/"))
    return out


def dead_references(root: Path, files: Iterable[str]) -> list[str]:
    problems = []
    for path in files:
        if path.endswith(".md") and not path.startswith(HISTORICAL):
            for ref in sorted(_candidate_paths(read(root, path))):
                if not (root / ref).exists():
                    problems.append(f"{path} points at `{ref}`, which does not exist")
    return problems


# 4. version -----------------------------------------------------------------------------------
def version_problems(root: Path) -> list[str]:
    version = read(root, "VERSION").strip()
    problems = []
    first = re.search(r"^## (\d+\.\d+\.\d+)\b", read(root, "CHANGELOG.md"), re.M)
    if not first or first.group(1) != version:
        problems.append(
            f"CHANGELOG.md top entry is {first and first.group(1)}, VERSION is {version}"
        )
    notes = read(root, "UPDATE_NOTES.md").splitlines()
    if f"v{version}" not in (notes[0] if notes else ""):
        problems.append(f"UPDATE_NOTES.md first line does not name v{version}")
    return problems


# 5. guardrail pattern -------------------------------------------------------------------------
def guardrail_problems(root: Path, files: Iterable[str]) -> list[str]:
    m = re.search(r"pattern='([^']+)'", read(root, ".github/workflows/check.yml"))
    if not m:
        return [".github/workflows/check.yml has no guardrail `pattern='...'` line"]
    rx = re.compile(m.group(1))
    names = [f for f in files if f in GUARDRAIL_FILES or f.startswith(GUARDRAIL_DIRS)]
    names += [f for f in GUARDRAIL_FILES if (root / f).exists() and f not in names]
    return [
        f"{f} is a guardrail file but the CI warning pattern misses it"
        for f in sorted(set(names))
        if not rx.match(f)
    ]


def all_problems(root: Path = ROOT) -> list[str]:
    files = tracked_files(root)
    return [
        *undocumented_tooling(root, files),
        *decision_problems(root, files),
        *dead_references(root, files),
        *version_problems(root),
        *guardrail_problems(root, files),
    ]


# Reminders ------------------------------------------------------------------------------------
Rule = tuple[
    Callable[[str, str], bool], str, tuple[str, ...]
]  # (matches (status, path), advice, docs)


def _src(p: str) -> bool:
    return p.startswith("src/jobagent/")


RULES: tuple[Rule, ...] = (
    (lambda s, p: p == "src/jobagent/db.py",
     "a migration or schema change: regenerate the schema doc, add a migrate-from-previous test, "
     "describe the migration in UPDATE_NOTES.md", ("docs/SCHEMA.md", "UPDATE_NOTES.md")),
    (lambda s, p: bool(re.match(r"src/jobagent/cli\w*\.py$", p)),
     "a command changed: the README command table and the generated schema doc",
     ("README.md", "docs/SCHEMA.md")),
    (lambda s, p: p in {"src/jobagent/config.py", "src/jobagent/profile/models.py"},
     "a config or profile model changed: the *.example.* files and the schema doc",
     ("docs/SCHEMA.md",)),
    (lambda s, p: s == "A" and bool(re.match(r"src/jobagent/(engine|ats|browser|llm|profile)/", p)),
     "a new module: the layer map and the matching recipe",
     ("docs/ARCHITECTURE.md", "docs/SCHEMA.md")),
    (lambda s, p: p == "pyproject.toml",
     "dependencies or tool settings: the dependency section of UPDATE_NOTES.md",
     ("UPDATE_NOTES.md",)),
    (lambda s, p: p.startswith((".github/", ".claude/", "scripts/")) and "verify_m" not in p,
     "tooling or guardrails changed: the repo map and the guardrail list",
     ("docs/ARCHITECTURE.md", "CLAUDE.md")),
    (lambda s, p: _src(p) and "/CLAUDE.md" not in p,
     "code changed: for a version, CHANGELOG.md, UPDATE_NOTES.md, VERSION, the verify script",
     ("CHANGELOG.md", "UPDATE_NOTES.md")),
)  # fmt: skip
# (doc that satisfies it, or None, advice)
ALWAYS: tuple[tuple[str | None, str], ...] = (
    (
        "docs/DECISIONS.md",
        "a design decision (a choice between options a later reader would question): add a D-xx "
        "to docs/DECISIONS.md",
    ),
    (
        None,
        "the project tracker (plan/03-progress-tracker.md, claude.ai Project): state, open items, "
        "what was and was NOT verified. It is outside the repo, so nothing can check it",
    ),
)


def reminders(changes: list[tuple[str, str]]) -> list[str]:
    """Docs a change set usually needs and has not touched yet. `changes` = (status, path)."""
    touched = {p for _, p in changes}
    out: list[str] = []
    for matches, advice, docs in RULES:
        hit = [p for s, p in changes if matches(s, p)]
        pending = [d for d in docs if d not in touched]
        if hit and pending:
            more = " ..." if len(hit) > 1 else ""
            out.append(f"{', '.join(pending)}: {advice} (because of {hit[0]}{more})")
    if changes:
        out += [text for doc, text in ALWAYS if doc is None or doc not in touched]
    return out


def changed(root: Path, base: str | None) -> list[tuple[str, str]]:
    """(status, path) for commits since BASE plus uncommitted and untracked files."""

    def git(*args: str) -> list[str]:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
        return r.stdout.splitlines() if r.returncode == 0 else []

    rows: dict[str, str] = {}
    if base:
        for line in git("diff", "--name-status", f"{base}...HEAD"):
            status, _, path = line.partition("\t")
            rows[path.split("\t")[-1]] = status[:1]
    for line in git("diff", "--name-status", "HEAD"):
        status, _, path = line.partition("\t")
        rows.setdefault(path.split("\t")[-1], status[:1])
    for path in git("ls-files", "--others", "--exclude-standard"):
        rows.setdefault(path, "A")
    return [(s, p) for p, s in sorted(rows.items())]


def annotation(message: str) -> str:
    """A GitHub ::warning line; file names come from the PR, so escape what could end the command."""
    safe = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return f"::warning title=Docs to update::{safe}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--reminders-only", action="store_true", help="no checks, never fails")
    ap.add_argument("--base", help="also include commits since this ref (e.g. origin/main)")
    ap.add_argument("--github", action="store_true", help="print GitHub ::warning annotations")
    args = ap.parse_args(argv)
    code = 0
    if not args.reminders_only:
        problems = all_problems()
        for p in problems:
            print(f"DOCS FAIL  {p}")
        print("docs check: " + ("FAILED" if problems else "OK"))
        code = 1 if problems else 0
    if args.reminders_only or args.base:
        items = reminders(changed(ROOT, args.base))
        for r in items:
            print(annotation(r) if args.github else f"DOCS TODO  {r}")
        if not items:
            print("docs reminders: none")
    return code


if __name__ == "__main__":
    sys.exit(main())
