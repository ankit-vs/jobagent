"""The personal-data scan: what it must catch, what it must leave alone.

Dummy numbers are built by concatenation so this file does not trip the scan itself.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "scan_personal", Path(__file__).resolve().parents[1] / "scripts" / "scan_personal.py"
)
assert _spec and _spec.loader
scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scan)

A, B, C = "98", "123", "45678"  # parts of a made-up local mobile number, joined below
M = A + B + C

CAUGHT = [
    "call +91 " + A + B + " " + C,
    "call +91" + M,
    "call 0091" + M,
    "ph." + M,
    "tel: 0" + M,
    "tel: 0-" + M,
    "call " + A + B + " " + C,
    "call " + M[:3] + "." + M[3:6] + "." + M[6:],
    "call " + M[:3] + "-" + M[3:6] + "-" + M[6:],
    "call " + M[:4] + " " + M[4:7] + " " + M[7:],
    "UK +44 7" + "700 900" + "123",
    "mail me at someone" + "@" + "gmail.com",
    'api_key = "' + "x" * 24 + '"',
]
CLEAN = [
    "job id 4456696595 and 1700000000 at version 0.9.5",
    "https://boards.example.com/jobs?gh_jid=" + M + "&x=1",
    "https://www.linkedin.com/jobs/view/" + M + "/",
    "pi is 3.1415926535",
    "dummy +91 98765 43210 and 98765 43210",
    "dummy 0" + "98765 43210 and +91" + "9876543210",
    "me@example.com, a@b.co",
    "ignored on purpose " + M + "  # scan:ignore",
]


@pytest.mark.parametrize("line", CAUGHT)
def test_caught(line: str) -> None:
    assert scan.scan_line(line, [])


@pytest.mark.parametrize("line", CLEAN)
def test_clean(line: str) -> None:
    assert scan.scan_line(line, []) == []


def test_a_number_matched_by_both_patterns_is_reported_once() -> None:
    assert len(scan.scan_line("call +91 " + A + B + " " + C, [])) == 1


def test_blocklist_terms_are_case_insensitive_and_masked() -> None:
    found = scan.scan_line("Written by Zed Quux today", ["zed quux"])
    assert found and "Zed" not in found[0]


def test_explicit_paths_and_forbidden_names(tmp_path: Path) -> None:
    ok = tmp_path / "note.txt"
    ok.write_text("nothing here\n")
    bad = tmp_path / "profile.yaml"
    bad.write_text("x\n")
    assert scan.scan_file(str(ok), []) == []
    assert scan.scan_file(str(bad), [])


def test_scan_ignore_marker_can_be_refused_for_outgoing_text(tmp_path: Path) -> None:
    f = tmp_path / "out.txt"
    f.write_text("mail " + "someone" + "@" + "gmail.com  scan:ignore\n")
    assert scan.scan_file(str(f), []) == []
    assert scan.scan_file(str(f), [], honor_ignore=False)


@pytest.mark.parametrize(
    "line",
    [
        "-----BEGIN RSA " + "PRIVATE KEY-----",
        "key " + "AKIA" + "ABCDEFGHIJKLMNOP",
        "token = " + "x1" * 14,
    ],
)
def test_more_secret_shapes(line: str) -> None:
    assert scan.scan_line(line, [])


def test_only_the_pinned_ref_of_an_action_may_hold_a_phone_looking_hex_id() -> None:
    # built from pieces so this file does not hold the digits in one run
    sha = "6d4fd22b2046" + "5ccc0f73" + "54476588e8df7c9ca0e0"
    assert scan.scan_line(f"      - uses: actions/setup-python@{sha} # v7.1.0", []) == []
    assert scan.scan_line(f"uses: gitleaks/gitleaks-action@{sha}", []) == []
    for hidden in (f'sha = "{sha}"', f"# commit {sha}", f"run: echo {sha}", f"uses: x {sha}"):
        assert scan.scan_line(hidden, []), hidden  # the same id anywhere else is scanned
    assert scan.scan_line(f"uses: x/y@{sha} call +91 " + A + B + " " + C, [])  # a real number
    assert scan.scan_line("id " + "7354" + "476588", [])  # ten plain digits are still caught
