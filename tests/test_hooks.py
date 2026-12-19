"""scripts/hooks/pre_bash.py: the deterministic tripwires in front of Bash commands."""

from __future__ import annotations

import importlib.util
import json
import sys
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
    "gh api repos/o/r/issues/2/timeline",
    "gh api repos/o/r/issues/2/events",
    "gh api graphql -f query='{repository{pullRequest(number:1){comments{nodes{body}}}}}'",
    "gh pr comment 2 --body hi",
    "gh pr review 2 --approve",
    "gh pr view 2 --comments",
    "gh pr view 2 -c",
    "gh pr view 2 --json comments,reviews",
    "gh pr close 2 --comment bye",
    "gh issue comment 2 --body hi",
    "curl -s https://api.github.com/repos/o/r/pulls/2/comments",
    "wget -qO- https://api.github.com/repos/o/r/pulls/2/reviews",
    "echo hi && gh api repos/o/r/pulls/2/comments",
    "python scripts/pr_guard.py comments 2; gh api repos/o/r/pulls/2/comments",
    "python scripts/pr_guard.py check 7 & gh api repos/o/r/pulls/7/comments",
    "X=1 gh pr review 2 --approve",
    "echo $(gh api repos/o/r/pulls/2/comments)",
    "echo `gh api repos/o/r/pulls/2/comments`",
]
ALLOWED = [
    "python scripts/pr_guard.py comments 2",
    "python3 scripts/pr_guard.py post-review 2 /tmp/review.json",
    "gh api repos/ankit-vs/jobagent/pulls/2 --jq .state",
    "gh pr list",
    "gh issue view 3",
    "gh api graphql -f query='{viewer{login}}'",
    "git status",
    "ls tests",
    "git commit -m 'docs: explain why gh pr review is blocked'",
    "grep -rn 'gh pr review' docs",
    "echo gh api repos/o/r/pulls/2/comments",
]
PHONE = "+91" + "98123" + "45678"


@pytest.fixture(autouse=True)
def _no_real_blocklist(monkeypatch, tmp_path) -> None:
    """The scanner must not read the real ~/.job-agent in tests."""
    monkeypatch.setenv("JOBAGENT_SCAN_BLOCKLIST", str(tmp_path / "none.txt"))


@pytest.mark.parametrize("cmd", BLOCKED)
def test_raw_review_access_is_blocked(cmd: str) -> None:
    assert hook.review_surface_problem(cmd)


@pytest.mark.parametrize("cmd", ALLOWED)
def test_guard_and_ordinary_commands_pass(cmd: str) -> None:
    assert hook.review_surface_problem(cmd) is None


def test_guard_name_in_text_does_not_skip_the_scan() -> None:
    rc, _ = hook.outbound_text_findings(
        f"gh issue create --body 'see scripts/pr_guard.py, call {PHONE}'"
    )
    assert rc


@pytest.mark.parametrize(
    "cmd",
    [
        "gh api repos/ankit-vs/jobagent/pulls -f body='call me {p}'",
        "gh pr create --body 'a; call {p}'",
        "gh pr create --body 'a | call {p}'",
        "git commit -m \"$(cat <<'EOF'\nfeat: x\n\ncall {p}\nEOF\n)\"",
        "echo ok && git commit -m 'note {p}'",
        "GH_PAGER= gh pr create --title t --body 'call {p}'",
    ],
    ids=["field", "semicolon", "pipe", "heredoc", "and-chain", "env-prefix"],
)
def test_personal_data_anywhere_in_posted_text_is_found(cmd: str) -> None:
    assert hook.outbound_text_findings(cmd.format(p=PHONE))[0]


@pytest.mark.parametrize(
    "opt", ["--body-file {f}", "--body-file={f}", "--notes-file {f}", "-F {f}", "-F body=@{f}"]
)
def test_referenced_files_are_scanned(tmp_path: Path, opt: str) -> None:
    f = tmp_path / "body.dat"
    f.write_text("reach me at " + PHONE)
    assert hook.outbound_text_findings("gh pr create " + opt.format(f=f))[0]
    assert hook.outbound_text_findings(f"git commit -F {f}")[0]


def test_clean_text_passes() -> None:
    assert hook.outbound_text_findings("gh pr create --title 'chore: x' --body 'tidy'")[0] == 0


def test_blocklist_from_the_environment_is_honoured(tmp_path, monkeypatch) -> None:
    (tmp_path / "bl.txt").write_text("tidy\n")
    monkeypatch.setenv("JOBAGENT_SCAN_BLOCKLIST", str(tmp_path / "bl.txt"))
    assert hook.outbound_text_findings("gh pr create --body 'tidy'")[0] != 0


def _run_main(monkeypatch, command: str) -> int:
    import io

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_input": {"command": command}})))
    return hook.main()


def test_a_crashing_scanner_blocks_the_command(monkeypatch, tmp_path) -> None:
    broken = tmp_path / "scan_crash.py"
    broken.write_text("import sys\nsys.exit(1)\n")
    monkeypatch.setattr(hook, "SCAN", broken)
    assert _run_main(monkeypatch, "git push origin feat/x") == 2
    assert _run_main(monkeypatch, "gh pr create --body 'hello'") == 2
    assert _run_main(monkeypatch, "ls") == 0


def test_main_blocks_raw_review_access(monkeypatch) -> None:
    assert _run_main(monkeypatch, "gh pr review 3 --approve") == 2
    assert _run_main(monkeypatch, "python scripts/pr_guard.py comments 3") == 0
