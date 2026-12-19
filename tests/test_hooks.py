"""scripts/hooks/pre_bash.py: the deterministic tripwires in front of Bash commands."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "pre_bash", Path(__file__).resolve().parents[1] / "scripts" / "hooks" / "pre_bash.py"
)
assert _spec and _spec.loader
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

BLOCKED = [
    "gh api repos/ankit-vs/jobagent/pulls/2/comments",
    "gh api --paginate repos/ankit-vs/jobagent/issues/2/comments",
    "gh api repos/ankit-vs/jobagent/pulls/2/reviews --input r.json",
    "gh api graphql -f query=x",
    "gh pr comment 2 --body hi",
    "gh pr review 2 --approve",
    "gh pr view 2 --comments",
    "echo hi && gh api repos/o/r/pulls/2/comments",
    "python scripts/pr_guard.py comments 2; gh api repos/o/r/pulls/2/comments",
]
ALLOWED = [
    "python scripts/pr_guard.py comments 2",
    "python3 scripts/pr_guard.py post-review 2 /tmp/review.json",
    "gh api repos/ankit-vs/jobagent/pulls/2 --jq .state",
    "gh pr list",
    "git status",
    "ls tests",
]


@pytest.mark.parametrize("cmd", BLOCKED)
def test_raw_review_access_is_blocked(cmd: str) -> None:
    assert hook.review_surface_problem(cmd)


@pytest.mark.parametrize("cmd", ALLOWED)
def test_guard_and_ordinary_commands_pass(cmd: str) -> None:
    assert hook.review_surface_problem(cmd) is None


def test_personal_data_in_posted_text_is_found(tmp_path: Path) -> None:
    phone = "+91" + "98123" + "45678"
    cmd = f"gh api repos/ankit-vs/jobagent/pulls -f body='call me {phone}'"
    assert hook.outbound_text_findings(cmd)
    f = tmp_path / "body.txt"
    f.write_text("reach me at " + phone)
    assert hook.outbound_text_findings(f"gh pr create --body-file {f}")
    assert hook.outbound_text_findings(f"git commit -m 'note {phone}'")


def test_clean_text_passes() -> None:
    assert not hook.outbound_text_findings("gh pr create --title 'chore: x' --body 'tidy'")
