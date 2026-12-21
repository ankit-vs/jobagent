"""The PreToolUse hook that limits the review action's WebFetch to the reference hosts."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "review_web_guard", ROOT / ".claude" / "hooks" / "review_web_guard.py"
)
assert _spec and _spec.loader
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


@pytest.mark.parametrize(
    "url",
    ["https://pypi.org/pypi/pydantic/json", "https://api.osv.dev/v1/query", " https://osv.dev/x "],
)
def test_reference_hosts_are_allowed(url: str) -> None:
    assert guard.allowed(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://pypi.org/x",
        "https://evil.test/?d=1",
        "https://pypi.org.evil.test/",
        "https://pypi.org" + "@" + "evil.test/",
        "https://evil.test" + "@" + "pypi.org/",  # userinfo, host is pypi.org: still refused
        "https://pypi.org:8443/",
        "https://docs.python.org.evil.test/",
        "//pypi.org/x",
        "file:///etc/passwd",
        "",
        None,
        42,
    ],
)
def test_other_urls_are_blocked(url: object) -> None:
    assert not guard.allowed(url)


def run(monkeypatch: pytest.MonkeyPatch, raw: str) -> int:
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw))
    return int(guard.main())


def test_main_exit_codes_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    ok = json.dumps({"tool_name": "WebFetch", "tool_input": {"url": "https://pypi.org/x"}})
    bad = json.dumps({"tool_name": "WebFetch", "tool_input": {"url": "https://evil.test/x"}})
    assert run(monkeypatch, ok) == 0
    assert run(monkeypatch, bad) == 2
    for raw in ("", "not json", "[]", "{}", json.dumps({"tool_input": {}}), "null"):
        assert run(monkeypatch, raw) == 2
