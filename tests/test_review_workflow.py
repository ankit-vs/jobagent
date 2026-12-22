"""Pins the safety properties of .github/workflows/review.yml (the Claude review action).

The review job holds the Claude token and may use the web, so it must stay unable to write, run
commands or post. The post job writes comments and must never see the Claude token. A change that
loosens either fails here and then needs the user's decision.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / ".github" / "workflows" / "review.yml").read_text(encoding="utf-8")
WF: dict[str, Any] = yaml.safe_load(TEXT)
TRIGGERS = WF.get("on") or WF[True]  # YAML 1.1 reads the key `on` as True
REVIEW, POST = WF["jobs"]["review"], WF["jobs"]["post"]

_spec = importlib.util.spec_from_file_location("review_post", ROOT / "scripts" / "review_post.py")
assert _spec and _spec.loader
rp = importlib.util.module_from_spec(_spec)
sys.modules["review_post"] = rp
_spec.loader.exec_module(rp)


def claude_step() -> dict[str, Any]:
    (step,) = [s for s in REVIEW["steps"] if "claude-code-action" in s.get("uses", "")]
    return step


def args() -> dict[str, str]:
    """claude_args as {flag: value} (a flag without a value maps to an empty string)."""
    words = shlex.split(claude_step()["with"]["claude_args"])
    out: dict[str, str] = {}
    for i, word in enumerate(words):
        if word.startswith("--"):
            nxt = words[i + 1] if i + 1 < len(words) and not words[i + 1].startswith("--") else ""
            out[word] = nxt
    return out


def split_tools(value: str) -> list[str]:
    return re.findall(r"(?:[^,(]|\([^)]*\))+", value)


def test_every_action_is_pinned_to_a_full_commit_sha() -> None:
    uses = [s["uses"] for job in (REVIEW, POST) for s in job["steps"] if "uses" in s]
    assert uses
    for ref in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), ref


def test_trigger_and_gate() -> None:
    assert set(TRIGGERS) == {"pull_request"}  # never pull_request_target
    assert TRIGGERS["pull_request"]["types"] == [
        "opened", "reopened", "ready_for_review", "labeled"
    ]  # fmt: skip
    cond = " ".join(REVIEW["if"].split())
    assert (
        "head.repo.full_name == github.repository" in cond
        and "!github.event.pull_request.draft" in cond
    )
    assert WF["permissions"] == {}
    assert WF["concurrency"]["cancel-in-progress"] is True
    assert REVIEW["timeout-minutes"] <= 30 and POST["timeout-minutes"] <= 10


def test_review_job_can_only_read() -> None:
    assert REVIEW["permissions"] == {"contents": "read", "pull-requests": "read"}
    assert claude_step()["with"]["github_token"] == "${{ github.token }}"


def test_post_job_writes_comments_only_and_never_sees_the_claude_secret() -> None:
    assert POST["permissions"] == {"contents": "read", "pull-requests": "write"}
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in yaml.safe_dump(POST)
    checkout = POST["steps"][0]
    assert checkout["with"]["ref"] == "${{ github.event.pull_request.base.sha }}"  # trusted script


def test_the_secret_appears_only_in_the_gate_variable_and_the_claude_step() -> None:
    for step in REVIEW["steps"]:
        if step is claude_step():
            continue
        assert "CLAUDE_CODE_OAUTH_TOKEN" not in yaml.safe_dump(step)
    assert REVIEW["env"] == {"HAS_TOKEN": "${{ secrets.CLAUDE_CODE_OAUTH_TOKEN != '' }}"}


def test_checkouts_do_not_keep_credentials() -> None:
    for job in (REVIEW, POST):
        for s in job["steps"]:
            if s.get("uses", "").startswith("actions/checkout"):
                assert s["with"]["persist-credentials"] is False


def test_untrusted_pr_text_never_reaches_a_shell_line() -> None:
    for job in (REVIEW, POST):
        for s in job["steps"]:
            run = s.get("run", "")
            assert not re.search(
                r"\$\{\{\s*github\.event\.pull_request\.(title|body|head\.ref)", run
            )
            assert not re.search(r"\$\{\{\s*steps\.", run)


def test_claude_has_no_shell_no_write_and_no_posting_tool() -> None:
    a = args()
    allowed = split_tools(a["--allowedTools"])
    assert {"Read", "Grep", "Glob", "WebSearch"} <= set(allowed)
    for tool in allowed:
        assert tool.split("(")[0] in {"Read", "Grep", "Glob", "WebSearch", "WebFetch"}, tool
    assert not any(t.startswith("mcp__") for t in allowed)
    denied = set(split_tools(a["--disallowedTools"]))
    assert {"Bash", "Write", "Edit", "NotebookEdit", "Task"} <= denied
    for path in ("//proc/**", "//etc/**", "~/.claude/**", "//home/runner/work/_temp/**"):
        assert f"Read({path})" in denied
    assert a["--permission-mode"] == "default"
    assert 1 <= int(a["--max-turns"]) <= 60
    assert a["--model"].startswith("claude-")


def test_web_fetch_is_limited_to_the_reference_sites_the_poster_also_allows() -> None:
    domains = {
        m.group(1)
        for t in split_tools(args()["--allowedTools"])
        if (m := re.fullmatch(r"WebFetch\(domain:([^)]+)\)", t))
    }
    assert "WebFetch" not in split_tools(args()["--allowedTools"])  # no unrestricted fetch
    assert domains == set(rp.ALLOWED_LINK_HOSTS)


def test_schema_matches_what_the_poster_accepts() -> None:
    schema = json.loads(args()["--json-schema"])
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == {
        "verdict", "summary", "findings", "checked", "not_checked", "currency"
    }  # fmt: skip
    item = schema["properties"]["findings"]["items"]
    assert set(item["properties"]) == rp.FINDING_FIELDS
    assert item["additionalProperties"] is False
    assert schema["properties"]["findings"]["maxItems"] == rp.MAX_FINDINGS
    assert tuple(schema["properties"]["verdict"]["enum"]) == rp.VERDICTS
    assert tuple(item["properties"]["severity"]["enum"]) == rp.SEVERITIES


def test_the_web_guard_hook_is_wired_and_fails_closed() -> None:
    settings = json.loads(claude_step()["with"]["settings"])
    (entry,) = settings["hooks"]["PreToolUse"]
    assert entry["matcher"] == "WebFetch"
    (hook,) = entry["hooks"]
    assert ".claude/hooks/review_web_guard.py" in hook["command"]
    assert hook["command"].endswith("|| exit 2")  # a crash or a missing file blocks, not allows
    spec = importlib.util.spec_from_file_location(
        "review_web_guard", ROOT / ".claude" / "hooks" / "review_web_guard.py"
    )
    assert spec and spec.loader
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    assert set(guard.ALLOWED_HOSTS) == set(rp.ALLOWED_LINK_HOSTS)


def test_the_run_is_skipped_when_the_base_lacks_the_files_it_needs() -> None:
    gate = next(s for s in REVIEW["steps"] if s.get("id") == "gate")
    for needed in (
        "scripts/review_post.py", ".claude/review-rubric.md",
        ".claude/hooks/review_web_guard.py", "docs/STANDARDS.md",
    ):  # fmt: skip
        assert needed in gate["run"]
    later = [s for s in REVIEW["steps"][2:] if s.get("id") != "gate"]
    assert later
    for step in later:  # the upload runs only after the save step, which needs the gate
        assert (
            "steps.gate.outputs.ok == 'true'" in step["if"]
            or "steps.save.outputs.ran" in step["if"]
        )


def test_the_diff_is_never_cut_silently_and_the_rules_come_from_base() -> None:
    prepare = next(s for s in REVIEW["steps"] if s.get("name", "").startswith("Prepare"))
    run = prepare["run"]
    assert "TRUNCATED" in run and "head -c 400000" in run
    assert 'git show "$BASE_SHA:docs/STANDARDS.md"' in run and ".review/base/" in run
    assert "TRUNCATED" in (ROOT / ".claude" / "review-rubric.md").read_text()


def test_post_job_runs_the_checked_script() -> None:
    runs = [s.get("run", "") for s in POST["steps"]]
    assert "python3 scripts/review_post.py review.json" in runs
    assert (ROOT / "scripts" / "review_post.py").is_file()


@pytest.mark.parametrize("name", ["review-rubric.md"])
def test_prompt_points_at_files_that_exist(name: str) -> None:
    assert f".claude/{name}" in claude_step()["with"]["prompt"]
    assert (ROOT / ".claude" / name).is_file()


def test_dependency_lookups_are_mandatory_and_allowed() -> None:
    """A probe PR once passed with 'no web lookup was done' for two old pins (D-review)."""
    prompt = claude_step()["with"]["prompt"]
    assert "MUST look each one up" in prompt
    assert "not_checked" in prompt
    rubric = (ROOT / ".claude" / "review-rubric.md").read_text(encoding="utf-8")
    assert "Lookups are mandatory" in rubric
    assert "pypi.org/pypi/NAME/VERSION/json" in rubric
    assert "exact error text" in rubric
    domains = {
        m.group(1)
        for t in split_tools(args()["--allowedTools"])
        if (m := re.fullmatch(r"WebFetch\(domain:([^)]+)\)", t))
    }
    assert {"pypi.org", "api.github.com", "osv.dev"} <= domains  # the sources the rubric names


def test_only_the_review_label_reruns_it_and_other_labels_cannot_cancel_a_run() -> None:
    assert "label.name == 'review'" in " ".join(REVIEW["if"].split())
    group = WF["concurrency"]["group"]
    assert "label.name != 'review'" in group and "github.run_id" in group


def test_post_job_passes_the_run_id_and_only_removes_the_review_label() -> None:
    post_step = next(
        s for s in POST["steps"] if s.get("run", "").startswith("python3 scripts/review_post.py")
    )
    assert post_step["env"]["RUN_ID"] == "${{ github.run_id }}"
    label = next(s for s in POST["steps"] if "labels" in s.get("run", ""))
    assert label["continue-on-error"] is True
    assert "github.event.action == 'labeled'" in label["if"]
    assert label["run"].strip() == 'gh api -X DELETE "repos/$REPO/issues/$PR/labels/review"'
