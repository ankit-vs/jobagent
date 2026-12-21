"""Every workflow: Actions pinned to a full commit SHA with the version in a comment, token
read-only by default, and no `pull_request_target` (it would run PR code with write access)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = sorted((Path(__file__).resolve().parents[1] / ".github" / "workflows").glob("*.yml"))
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)(?:\s+#\s*(v\d\S*))?\s*$")


def test_workflows_exist() -> None:
    assert WORKFLOWS


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_actions_are_pinned_with_a_version_comment(path: Path) -> None:
    found = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if "uses:" not in line or line.lstrip().startswith("#"):
            continue
        m = USES.match(line)
        assert m, f"{path.name}: unreadable uses line: {line.strip()}"
        found += 1
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", m.group(1)), line.strip()
        assert m.group(2), f"{path.name}: add the version as a comment: {line.strip()}"
    assert found


# The only places a token may write: (workflow file, job) -> permissions. A new one needs a decision.
ALLOWED_WRITE = {("review.yml", "post"): {"pull-requests"}}


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_token_is_read_only_by_default_and_no_pull_request_target(path: Path) -> None:
    wf = yaml.safe_load(path.read_text(encoding="utf-8"))
    triggers = wf.get("on") or wf[True]  # YAML 1.1 reads the key `on` as True
    assert "pull_request_target" not in (triggers if isinstance(triggers, (dict, list)) else [])
    top = wf.get("permissions")
    assert isinstance(top, dict), f"{path.name}: set `permissions` at the top level"
    assert all(v in ("read", "none") for v in top.values()), (
        f"{path.name}: top level must not write"
    )
    for name, job in wf["jobs"].items():
        writes = {k for k, v in (job.get("permissions") or {}).items() if v == "write"}
        assert writes <= ALLOWED_WRITE.get((path.name, name), set()), (
            f"{path.name}: job {name} may write {sorted(writes)}"
        )


def test_a_write_permission_outside_the_allow_list_is_caught(tmp_path: Path) -> None:
    job = {"permissions": {"contents": "write"}}
    writes = {k for k, v in job["permissions"].items() if v == "write"}
    assert not writes <= ALLOWED_WRITE.get(("check.yml", "check"), set())
