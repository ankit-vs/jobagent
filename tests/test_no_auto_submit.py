"""The agent never clicks Submit, Next or Autofill (CLAUDE.md, project rule 3).

Every place in src/ that can click or press a key is listed below. A new one fails this test until
it is added here, which is a visible change in review. Auto-submit (planned v0.10.0, opt-in per
ATS) must be added to this list deliberately, with its own decision record.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "jobagent"
ACTIONS = {"click", "dblclick", "tap", "press", "dispatch_event", "submit", "requestSubmit"}
ACTIONS |= {"press_sequentially"}

# (file, function, action): why it is safe
ALLOWED = {
    ("ats/base.py", "open_apply_form", "click"),  # employer "Apply" link; skips submit/send text
    ("browser/apply_nav.py", "resolve_apply", "click"),  # LinkedIn "Apply" to reach the employer
    ("browser/common.py", "dismiss_did_you_apply", "press"),  # Escape
    ("browser/common.py", "dismiss_did_you_apply", "click"),  # close button of a LinkedIn dialog
    ("browser/did_you_apply.py", "answer_yes", "click"),  # LinkedIn "Did you apply?" Yes (VERIFIED)
    ("browser/saved_jobs.py", "_click_saved_tab", "click"),  # Saved tab on LinkedIn
    ("browser/saved_jobs.py", "scan_saved_jobs", "click"),  # next page of the Saved list
    ("engine/executor.py", "_open_list", "click"),  # open a dropdown
    ("engine/executor.py", "_open_list", "press"),  # ArrowDown
    ("engine/executor.py", "_click_option", "click"),  # pick a dropdown option
    ("engine/executor.py", "_typeahead", "click"),  # pick a suggestion
    ("engine/executor.py", "_typeahead", "press_sequentially"),  # type into a combobox
    ("engine/executor.py", "_escape", "press"),  # Escape
}
ALLOWED_KEYS = {"Escape", "ArrowDown"}  # never Enter or Tab: Enter can submit a form


def _walk(
    node: ast.AST, fn: str, rel: str, sites: set[tuple[str, str, str]], keys: set[str]
) -> None:
    for child in ast.iter_child_nodes(node):
        name = child.name if isinstance(child, ast.FunctionDef) else fn
        if (
            isinstance(child, ast.Call)
            and isinstance(child.func, ast.Attribute)
            and child.func.attr in ACTIONS
        ):
            sites.add((rel, fn or "<module>", child.func.attr))
            if child.func.attr == "press" and child.args:
                arg = child.args[0]
                keys.add(arg.value if isinstance(arg, ast.Constant) else "<dynamic>")
        _walk(child, name, rel, sites, keys)


def _sites() -> tuple[set[tuple[str, str, str]], set[str]]:
    sites: set[tuple[str, str, str]] = set()
    keys: set[str] = set()
    for f in sorted(SRC.rglob("*.py")):
        _walk(ast.parse(f.read_text()), "", f.relative_to(SRC).as_posix(), sites, keys)
    return sites, keys


def test_only_listed_places_click_or_press() -> None:
    sites, _ = _sites()
    assert sites == ALLOWED, f"new: {sorted(sites - ALLOWED)}  gone: {sorted(ALLOWED - sites)}"


def test_only_safe_keys_are_pressed() -> None:
    _, keys = _sites()
    assert keys <= ALLOWED_KEYS, keys


def test_no_page_script_clicks_or_submits() -> None:
    """Embedded page JavaScript lives in string constants; none may click or submit."""
    bad = re.compile(r"\.click\(\)|requestSubmit|\.submit\(\)|dispatchEvent\(\s*new MouseEvent")
    for f in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not bad.search(node.value), f"{f.relative_to(SRC)} clicks from page script"


def test_apply_link_clicker_skips_submit_and_send() -> None:
    text = (SRC / "ats" / "base.py").read_text()
    assert '"submit" in norm(text)' in text and '"send" in norm(text)' in text
