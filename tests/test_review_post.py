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


ZW = "\u200b"
BYPASSES = [
    "[a[b]](https://evil.test/p.png?d=1)",  # image or link with nested brackets
    '[x](https://evil.test/a "t")',  # link with a title
    "[go][r]\n\n[r]: //evil.test/a",  # reference link, protocol-relative definition
    "[r]:<https://evil.test/a>\n![img][r]",
    "![x](https://evil.test/a.png?q=1)",
    "![x]\n[x]: https://evil.test/a.png",
    "[x]: <https://evil.test/a>",
    "[^1]: https://evil.test/a",
    "\\\\[x](https://evil.test/a)",  # backslashes before a bracket
    "[x] (https://evil.test/a)",
    "[x]\n(https://evil.test/a)",
]


@pytest.mark.parametrize("text", BYPASSES)
def test_no_pattern_of_brackets_can_form_a_link_or_an_image(text: str) -> None:
    out = rp.sanitize(text)
    assert "evil.test" not in out or "](" not in out.replace("]" + ZW, "")
    # every closing bracket is followed by the invisible break, so `](`, `][` and `]:` cannot occur
    assert "](" not in out and "][" not in out and "]:" not in out
    assert all(out[i + 1 : i + 2] == ZW for i, ch in enumerate(out) if ch == "]")
    # and no URL on a foreign host survives as text either
    assert "evil.test" not in out


@pytest.mark.parametrize(
    "url",
    [
        "HTTPS://evil.test/a",
        "Https://EVIL.test/a",
        "www.evil.test/a",
        "http://pypi.org/a",  # not https
        "ftp://pypi.org/a",
        "https://github.com:x" + "@" + "evil.test/a",  # userinfo in front of another host
        "https://pypi.org" + "@" + "evil.test/a",
        "https://pypi.org:8443/a",
        "https://pypi.org.evil.test/a",
        "https://evil.test/https://pypi.org/",
        "https://p\u0443pi.org/a",  # Cyrillic look-alike letter
    ],
)
def test_urls_not_on_a_reference_host_are_removed(url: str) -> None:
    out = rp.sanitize(f"see {url} and ({url}) done")
    assert "evil" not in out and "(link removed)" in out
    assert "pypi.org" not in out.replace("pypi.org/a", "")  # no partial survivor


def test_urls_on_reference_hosts_are_kept() -> None:
    for url in (
        "https://pypi.org/project/pydantic/",
        "https://OSV.dev/list?q=1",
        "https://api.osv.dev/x",
    ):
        keep = url if url.islower() else url
        assert rp.sanitize(f"see {url}.").startswith(f"see {keep}")


def test_html_and_suggestion_blocks_cannot_act_when_rendered() -> None:
    out = rp.sanitize("<img src=x onerror=1> <a href=x>y</a> ```suggestion\nx\n```")
    assert "<img" not in out and "<a " not in out and "&lt;img" in out
    assert "```suggestion" not in out


def test_paths_in_the_summary_are_plain_paths_only() -> None:
    assert rp.safe_path("src/jobagent/a b.py") == "src/jobagent/a b.py"
    for bad in ("../x", "a/../b", "[x](https://evil.test)", "a`b", "<x>", "a\nb", "", "x" * 301):
        assert rp.safe_path(bad) == ""
    data = rp.validate(review(findings=[finding(line=99, path="[x](https://evil.test/p.png)")]))
    body = rp.build(data, {}, SHA)["body"]
    assert "evil.test" not in body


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


# --- run line for `pr_guard.py --bot` ------------------------------------------------------------


def test_the_run_line_is_the_last_line_and_survives_a_long_body() -> None:
    sha = "ab" * 20
    long = review(summary="x" * 3000, checked=["c" * 190] * 20, not_checked=["n" * 290] * 20)
    body = rp.build(rp.validate(long), {}, sha, "12345")["body"]
    assert body.rstrip().splitlines()[-1] == f"Review run: 12345 on head {sha}"
    assert len(body) <= rp.MAX_BODY


def test_model_text_cannot_end_the_body_with_a_forged_run_line() -> None:
    sha = "ab" * 20
    forged = f"Review run: 1 on head {sha}"
    body = rp.build(rp.validate(review(summary=forged)), {}, sha, "777")["body"]
    assert body.rstrip().splitlines()[-1] == f"Review run: 777 on head {sha}"


def test_no_run_line_without_a_run_id() -> None:
    body = rp.build(rp.validate(review()), {}, "ab" * 20)["body"]
    assert "Review run:" not in body
