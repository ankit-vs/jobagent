"""The agent never clicks Submit, Next or Autofill (CLAUDE.md, project rule 3).

Every call in src/ that can click, press a key, type, or send a request is counted below. A new one
(or a second call inside an already listed function) fails this test until it is added here, which
is a visible change in review. Auto-submit (planned v0.10.0, opt-in per ATS) must be added to this
list deliberately, with its own decision record.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path
from typing import Any

from jobagent.ats.base import Adapter

SRC = Path(__file__).resolve().parents[1] / "src" / "jobagent"
ACTIONS = {
    "click", "dblclick", "tap", "press", "press_sequentially", "dispatch_event", "submit",
    "requestSubmit", "down", "up", "type", "insert_text", "set_checked", "post", "fetch",
}  # fmt: skip

# (file, function, action): number of calls, and why it is safe
ALLOWED = Counter(
    {
        ("ats/base.py", "open_apply_form", "click"): 1,  # employer "Apply" link; skips submit/send
        ("browser/apply_nav.py", "resolve_apply", "click"): 1,  # LinkedIn "Apply" to the employer
        ("browser/common.py", "dismiss_did_you_apply", "press"): 1,  # Escape
        ("browser/common.py", "dismiss_did_you_apply", "click"): 1,  # close a LinkedIn dialog
        ("browser/did_you_apply.py", "answer_yes", "click"): 1,  # "Did you apply?" Yes (VERIFIED)
        ("browser/saved_jobs.py", "_click_saved_tab", "click"): 1,  # Saved tab on LinkedIn
        ("browser/saved_jobs.py", "scan_saved_jobs", "click"): 1,  # next page of the Saved list
        ("engine/executor.py", "_open_list", "click"): 1,  # open a dropdown
        ("engine/executor.py", "_open_list", "press"): 1,  # ArrowDown
        ("engine/executor.py", "_click_option", "click"): 1,  # pick a dropdown option
        ("engine/executor.py", "_typeahead", "click"): 1,  # pick a suggestion
        ("engine/executor.py", "_typeahead", "press_sequentially"): 1,  # type into a combobox
        ("engine/executor.py", "_escape", "press"): 1,  # Escape
    }
)
ALLOWED_KEYS = {"Escape", "ArrowDown"}  # never Enter or Tab: Enter can submit a form
PAGE_SCRIPT_BAD = re.compile(
    r"\.click\s*\(|\[\s*['\"]click['\"]\s*\]|requestSubmit|\.submit\s*\(|dispatchEvent"
    r"|\bfetch\s*\(|XMLHttpRequest|sendBeacon|method\s*:\s*['\"]POST|new\s+\w*Event\s*\("
)


def _walk(node: ast.AST, fn: str, rel: str, sites: Counter, keys: set[str], odd: list[str]) -> None:
    for child in ast.iter_child_nodes(node):
        name = child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else fn
        if isinstance(child, ast.Call):
            f = child.func
            if isinstance(f, ast.Attribute) and f.attr in ACTIONS:
                sites[(rel, fn or "<module>", f.attr)] += 1
                if f.attr == "press" and child.args:
                    a = child.args[0]
                    keys.add(a.value if isinstance(a, ast.Constant) else "<dynamic>")
            if isinstance(f, ast.Name) and f.id == "getattr" and len(child.args) > 1:
                a = child.args[1]
                if isinstance(a, ast.Constant) and a.value in ACTIONS:
                    odd.append(f"{rel}:{child.lineno} getattr({a.value!r})")
            if isinstance(f, ast.Subscript):
                key = f.slice
                if isinstance(key, ast.Constant) and key.value in ACTIONS:
                    odd.append(f"{rel}:{child.lineno} [{key.value!r}]()")
        _walk(child, name, rel, sites, keys, odd)


def _scan() -> tuple[Counter, set[str], list[str]]:
    sites: Counter = Counter()
    keys: set[str] = set()
    odd: list[str] = []
    for f in sorted(SRC.rglob("*.py")):
        _walk(ast.parse(f.read_text()), "", f.relative_to(SRC).as_posix(), sites, keys, odd)
    return sites, keys, odd


def test_only_listed_calls_click_press_or_send() -> None:
    sites, _, _ = _scan()
    assert sites == ALLOWED, f"new: {dict(sites - ALLOWED)}  gone: {dict(ALLOWED - sites)}"


def test_no_dynamic_way_around_the_list() -> None:
    assert _scan()[2] == []


def test_only_safe_keys_are_pressed() -> None:
    assert _scan()[1] <= ALLOWED_KEYS


def test_no_page_script_clicks_submits_or_sends() -> None:
    """Embedded page JavaScript lives in string constants; none may click, submit or send."""
    for f in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                m = PAGE_SCRIPT_BAD.search(node.value)
                assert not m, f"{f.relative_to(SRC)}: page script contains {m.group()!r}"


class _El:
    def __init__(self, text: str) -> None:
        self.text, self.clicked = text, False

    def inner_text(self, timeout: int = 0) -> str:
        return self.text

    def click(self, timeout: int = 0) -> None:
        self.clicked = True


class _Loc:
    def __init__(self, els: list[_El]) -> None:
        self.els = els

    def count(self) -> int:
        return len(self.els)

    def nth(self, i: int) -> _El:
        return self.els[i]


class _Page:
    def __init__(self, links: list[str], buttons: list[str]) -> None:
        self.by_role = {"link": [_El(t) for t in links], "button": [_El(t) for t in buttons]}
        self.context: Any = type("C", (), {"pages": []})()
        self.context.pages.append(self)

    def get_by_role(self, role: str, name: re.Pattern[str]) -> _Loc:
        return _Loc([e for e in self.by_role[role] if name.search(e.text)])

    def wait_for_timeout(self, ms: int) -> None:
        pass


def test_open_apply_form_clicks_apply_but_never_submit_or_send() -> None:
    page = _Page(
        links=["Apply and submit", "Apply to send", "Apply now"],
        buttons=["Apply & send my application"],
    )
    assert Adapter().open_apply_form(page) is page
    clicked = [e.text for els in page.by_role.values() for e in els if e.clicked]
    assert clicked == ["Apply now"]


def test_open_apply_form_clicks_nothing_when_only_submit_like_buttons_exist() -> None:
    page = _Page(links=["Apply and submit"], buttons=["Apply & send my application"])
    assert Adapter().open_apply_form(page) is None
    assert not any(e.clicked for els in page.by_role.values() for e in els)
