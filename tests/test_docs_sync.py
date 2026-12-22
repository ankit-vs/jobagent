"""The documentation checks of scripts/docs_check.py, on the real repo and on synthetic ones."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("docs_check", ROOT / "scripts" / "docs_check.py")
assert _spec and _spec.loader
dc = importlib.util.module_from_spec(_spec)
sys.modules["docs_check"] = dc
_spec.loader.exec_module(dc)

PATTERN = r"^(\.claude/|scripts/hooks/|scripts/githooks/|scripts/docs_check\.py|\.github/|CLAUDE\.md|pyproject\.toml)"


def test_the_real_repo_has_no_documentation_drift() -> None:
    assert dc.all_problems(ROOT) == []


def put(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    put(tmp_path, "VERSION", "1.2.3\n")
    put(tmp_path, "CHANGELOG.md", "# Changelog\n\n## 1.2.3 - x\n- y\n")
    put(tmp_path, "UPDATE_NOTES.md", "# jobagent v1.2.3 (applies over v1.2.2)\n")
    put(
        tmp_path, "docs/DECISIONS.md", "| ID | D |\n|---|---|\n| D-01 | a | x |\n| D-02 | b | x |\n"
    )
    put(tmp_path, "docs/ARCHITECTURE.md", "map: `scripts/tool.py`, `docs/DECISIONS.md`\n")
    put(tmp_path, "CLAUDE.md", "rules\n")
    put(tmp_path, "scripts/tool.py", "# D-02\n")
    put(tmp_path, ".github/workflows/check.yml", f"run: |\n  pattern='{PATTERN}'\n")
    return tmp_path


def problems(root: Path) -> list[str]:
    files = dc.tracked_files(root)
    return [
        *dc.undocumented_tooling(root, files),
        *dc.decision_problems(root, files),
        *dc.dead_references(root, files),
        *dc.version_problems(root),
        *dc.guardrail_problems(root, files),
    ]


def test_a_clean_synthetic_repo_passes(repo: Path) -> None:
    assert [p for p in problems(repo) if "check.yml" not in p] == []


def test_an_unnamed_script_hook_or_workflow_is_reported(repo: Path) -> None:
    put(repo, "scripts/new_tool.py", "")
    put(repo, ".claude/hooks/guard.py", "")
    got = problems(repo)
    assert any("scripts/new_tool.py" in p for p in got)
    assert any(".claude/hooks/guard.py" in p for p in got)


def test_a_bare_asterisk_in_the_docs_does_not_document_everything(repo: Path) -> None:
    put(repo, "docs/ARCHITECTURE.md", "**bold** and * and `scripts/tool.py`\n")
    put(repo, "scripts/other.py", "")
    assert any("scripts/other.py" in p for p in problems(repo))


def test_a_glob_in_the_docs_documents_a_family_of_files(repo: Path) -> None:
    put(repo, "docs/ARCHITECTURE.md", "`scripts/tool.py` and `verify_m*.sh`\n")
    put(repo, "scripts/verify_m9.sh", "")
    assert not any("verify_m9" in p for p in problems(repo))


def test_a_decision_id_that_does_not_exist_or_leaves_a_gap_is_reported(repo: Path) -> None:
    put(repo, "src/jobagent/x.py", "# see D-07\n")
    assert any("D-07" in p for p in problems(repo))
    put(repo, "docs/DECISIONS.md", "| ID | D |\n|---|---|\n| D-01 | a | x |\n| D-03 | b | x |\n")
    assert any("gaps" in p for p in problems(repo))


def test_a_dead_path_in_the_docs_is_reported_but_illustrative_ones_are_not(repo: Path) -> None:
    put(
        repo,
        "docs/ARCHITECTURE.md",
        "`scripts/tool.py` `scripts/gone.py` `docs/changelog/mN.md` `scripts/verify_<x>.sh`\n",
    )
    got = " ".join(problems(repo))
    assert "scripts/gone.py" in got
    assert "mN.md" not in got and "verify_<x>" not in got


def test_a_version_missing_from_the_changelog_or_notes_is_reported(repo: Path) -> None:
    put(repo, "VERSION", "1.3.0\n")
    got = problems(repo)
    assert any("CHANGELOG.md" in p for p in got)
    assert any("UPDATE_NOTES.md" in p for p in got)


def test_a_guardrail_file_the_ci_pattern_misses_is_reported(repo: Path) -> None:
    put(repo, "scripts/pr_guard.py", "")
    assert any("pr_guard.py" in p and "pattern" in p for p in problems(repo))


def test_reminders_list_only_docs_not_yet_touched() -> None:
    got = dc.reminders([("M", "src/jobagent/db.py")])
    assert any("docs/SCHEMA.md" in r for r in got)
    assert any("project tracker" in r for r in got)
    after = dc.reminders(
        [("M", "src/jobagent/db.py"), ("M", "docs/SCHEMA.md"), ("M", "UPDATE_NOTES.md")]
    )
    assert not any(r.startswith("docs/SCHEMA.md") or "UPDATE_NOTES.md:" in r for r in after)
    assert dc.reminders([]) == []


def test_a_new_workflow_or_script_asks_for_the_repo_map() -> None:
    got = dc.reminders([("A", ".github/workflows/x.yml")])
    assert any("docs/ARCHITECTURE.md" in r and "CLAUDE.md" in r for r in got)


def test_the_decision_reminder_goes_away_once_decisions_changed() -> None:
    got = dc.reminders([("M", "scripts/pr_guard.py"), ("M", "docs/DECISIONS.md")])
    assert not any("D-xx" in r for r in got)
    assert any("project tracker" in r for r in got)  # never satisfiable from the repo


def test_annotations_escape_newlines_from_file_names() -> None:
    line = dc.annotation("x\n::error::boom 100%")
    assert "\n" not in line and "%0A::error::boom 100%25" in line
