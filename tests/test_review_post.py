"""scripts/review_post.py: the checks between the Claude review job and the public PR comment."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_spec = importlib.util.spec_from_file_location(
    "review_post", Path(__file__).resolve().parents[1] / "scripts" / "review_post.py"
)
assert _spec and _spec.loader
rp = importlib.util.module_from_spec(_spec)
sys.modules["review_post"] = rp
_spec.loader.exec_module(rp)

SHA = "a" * 40
TOKEN = "sk-ant-" + "x" * 24  # built at run time so this file does not trip the secret scan


def finding(**over: Any) -> dict[str, Any]:
    base = {
        "severity": "medium",
        "confidence": "confirmed",
        "path": "src/a.py",
        "line": 3,
        "title": "Unbounded retry",
        "detail": "The loop never stops.",
    }
    return {**base, **over}


def review(**over: Any) -> dict[str, Any]:
    base = {
        "verdict": "no_blocking_issues",
        "summary": "Small change.",
        "findings": [finding()],
        "checked": ["diff"],
        "not_checked": ["live run"],
        "currency": [],
    }
    return {**base, **over}


def write(tmp_path: Path, data: Any) -> Path:
    path = tmp_path / "review.json"
    path.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")
    return path


# --- validation ---------------------------------------------------------------------------


def test_valid_review_passes_and_is_normalised(tmp_path: Path) -> None:
    out = rp.validate(rp.load(write(tmp_path, review())))
    assert out["findings"][0]["pre_existing"] is False
    assert out["findings"][0]["sources"] == []


@pytest.mark.parametrize(
    "bad",
    [
        review(verdict="approve"),
        review(extra="x"),
        review(summary=""),
        review(findings="none"),
        review(findings=[finding(severity="critical")]),
        review(findings=[finding(confidence="sure")]),
        review(findings=[finding(line=True)]),
        review(findings=[finding(line=-1)]),
        review(findings=[finding(extra=1)]),
        review(findings=[finding(title="")]),
        review(findings=[finding()] * 26),
        review(checked=[1]),
        review(currency=[{"package": "x", "oops": "y"}]),
        review(currency=[{"package": "x"}] * 31),
    ],
)
def test_invalid_reviews_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(rp.Invalid):
        rp.validate(bad)


def test_load_rejects_bad_files(tmp_path: Path) -> None:
    with pytest.raises(rp.Invalid):
        rp.load(tmp_path / "missing.json")
    with pytest.raises(rp.Invalid):
        rp.load(write(tmp_path, "{not json"))
    with pytest.raises(rp.Invalid):
        rp.load(write(tmp_path, '{"verdict": "a", "verdict": "b"}'))
    with pytest.raises(rp.Invalid):
        rp.load(write(tmp_path, "[1]"))
    big = tmp_path / "big.json"
    big.write_text(" " * (rp.MAX_FILE_BYTES + 1))
    with pytest.raises(rp.Invalid):
        rp.load(big)
    link = tmp_path / "link.json"
    link.symlink_to(write(tmp_path, review()))
    with pytest.raises(rp.Invalid):
        rp.load(link)


# --- sanitising ----------------------------------------------------------------------------


def test_images_html_and_suggestions_cannot_act_when_rendered() -> None:
    out = rp.sanitize(
        "![x](https://evil.test/a.png?q=1) <img src=x onerror=1> ```suggestion\nx\n```"
    )
    assert "![" not in out and "evil.test" not in out
    assert "<img" not in out and "&lt;img" in out
    assert "```suggestion" not in out


def test_links_are_kept_only_for_reference_hosts() -> None:
    ok = "[PyPI](https://pypi.org/project/pydantic/) and https://osv.dev/list"
    assert rp.sanitize(ok) == ok
    out = rp.sanitize("[click](https://evil.test/x) https://evil.test/y?s=1")
    assert "evil.test" not in out
    assert "click (link removed)" in out
    assert rp.sanitize("[x](http://pypi.org/a)").startswith("x (link removed)")  # http, not https
    assert "evil" not in rp.sanitize("[a](https://pypi.org.evil.test/)")


def test_mentions_and_control_characters_are_neutralised() -> None:
    out = rp.sanitize("ping @someone \x00\u202e done `@code`")
    assert "@someone" not in out and "\x00" not in out and "\u202e" not in out
    assert "`@code`" in out


def test_secrets_and_personal_data_are_found_without_echoing_them() -> None:
    assert rp.leaks(["fine text", f"key {TOKEN}"]) == ["text #1"]
    assert rp.leaks(["mail someone" + "@" + "mail-provider.net"]) == ["text #0"]
    assert rp.leaks(["nothing here\nsecond line"]) == []


# --- diff mapping and rendering -------------------------------------------------------------

PATCH = (
    "@@ -1,3 +1,4 @@\n a\n-b\n+c\n+d\n e\n@@ -20,2 +30,2 @@\n x\n+y\n\\ No newline at end of file"
)


def test_commentable_lines_follow_the_new_side() -> None:
    assert rp.commentable_lines(PATCH) == {1, 2, 3, 4, 30, 31}
    assert rp.commentable_lines("") == set()


def test_findings_on_changed_lines_are_inline_others_go_to_the_body() -> None:
    data = rp.validate(
        review(findings=[finding(line=3), finding(line=99, title="Far away"), finding(path="")])
    )
    payload = rp.build(data, {"src/a.py": {1, 2, 3}}, SHA)
    assert payload["event"] == "COMMENT" and payload["commit_id"] == SHA
    assert [c["line"] for c in payload["comments"]] == [3]
    assert payload["comments"][0]["body"].startswith("[claude-review - medium] (confirmed)")
    assert payload["body"].startswith(rp.MARK)
    assert "Findings not on a changed line" in payload["body"] and "Far away" in payload["body"]


def test_body_counts_verdict_and_currency_table() -> None:
    data = rp.validate(
        review(
            verdict="blocking_issues",
            currency=[{"package": "pydantic", "floor": "2.6", "current": "2.x", "note": "a|b"}],
        )
    )
    body = rp.build(data, {}, SHA)["body"]
    assert "**Verdict: blocking issues.**" in body and "medium 1" in body and SHA[:12] in body
    assert "| pydantic | 2.6 | 2.x | a/b |" in body


def test_oversized_body_is_cut() -> None:
    data = rp.validate(review(summary="x" * 3000, findings=[finding(line=0)] * 25))
    assert len(rp.build(data, {}, SHA)["body"]) <= rp.MAX_BODY


# --- main ------------------------------------------------------------------------------------


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPO", "ankit-vs/jobagent")
    monkeypatch.setenv("PR", "7")
    monkeypatch.setenv("HEAD_SHA", SHA)


def test_main_dry_run_prints_the_payload(
    tmp_path: Path, env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert rp.main([str(write(tmp_path, review())), "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["event"] == "COMMENT"


def test_main_refuses_bad_environment_and_bad_review(
    tmp_path: Path, env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert rp.main([str(write(tmp_path, review(verdict="x")))]) == 1
    monkeypatch.setenv("HEAD_SHA", "abc")
    assert rp.main([str(write(tmp_path, review()))]) == 1
    assert rp.main([]) == 1


def test_main_withholds_text_with_a_secret(
    tmp_path: Path, env: None, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = review(findings=[finding(detail=f"token is {TOKEN}")])
    assert rp.main([str(write(tmp_path, bad)), "--dry-run"]) == 2
    assert TOKEN not in capsys.readouterr().out


def test_main_posts_once_and_skips_stale_or_closed_prs(
    tmp_path: Path, env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    posted: list[dict[str, Any]] = []
    state = {"state": "open", "head": {"sha": SHA}}
    monkeypatch.setattr(rp, "gh_json", lambda *a: state)
    monkeypatch.setattr(rp, "changed_lines", lambda *a: {"src/a.py": {3}})
    monkeypatch.setattr(rp, "post", lambda repo, pr, payload: posted.append(payload))
    path = write(tmp_path, review())
    assert rp.main([str(path)]) == 0 and len(posted) == 1 and len(posted[0]["comments"]) == 1
    state["state"] = "closed"
    assert rp.main([str(path)]) == 0 and len(posted) == 1
    state.update(state="open", head={"sha": "b" * 40})
    assert rp.main([str(path)]) == 0 and len(posted) == 1
