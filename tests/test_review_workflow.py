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
    assert TRIGGERS["pull_request"]["types"] == ["opened", "reopened", "ready_for_review"]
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


def test_post_job_runs_the_checked_script() -> None:
    runs = [s.get("run", "") for s in POST["steps"]]
    assert "python3 scripts/review_post.py review.json" in runs
    assert (ROOT / "scripts" / "review_post.py").is_file()


@pytest.mark.parametrize("name", ["review-rubric.md"])
def test_prompt_points_at_files_that_exist(name: str) -> None:
    assert f".claude/{name}" in claude_step()["with"]["prompt"]
    assert (ROOT / ".claude" / name).is_file()
