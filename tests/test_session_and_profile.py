import os
import sys

import pytest

from jobagent.browser.linkedin import SessionStatus, classify_session
from jobagent.browser.profile_lock import (
    parse_ps_output,
    singleton_lock_pid,
    stale_singleton_lock,
)

FEED = "https://www.linkedin.com/feed/"


@pytest.mark.parametrize(
    ("url", "form", "text", "expected"),
    [
        (FEED, False, "start a post", SessionStatus.OK),
        ("https://www.linkedin.com/login", True, "sign in", SessionStatus.NOT_LOGGED_IN),
        ("https://www.linkedin.com/uas/login?x=1", False, "", SessionStatus.NOT_LOGGED_IN),
        ("https://www.linkedin.com/authwall", False, "join now", SessionStatus.NOT_LOGGED_IN),
        (FEED, True, "", SessionStatus.NOT_LOGGED_IN),  # login form overrides URL
        ("https://www.linkedin.com/checkpoint/challenge/abc", False, "", SessionStatus.BLOCKED),
        (FEED, False, "Let's do a quick security check", SessionStatus.BLOCKED),
        ("https://www.linkedin.com/in/someone", False, "", SessionStatus.BLOCKED),  # unexpected
        ("https://example.com/feed/", False, "", SessionStatus.BLOCKED),  # left LinkedIn
        ("https://www.linkedin.com/restricted", False, "", SessionStatus.BLOCKED),
    ],
)
def test_classify_session(url, form, text, expected):
    assert classify_session(url, form, text).status is expected


def test_ok_is_never_returned_for_unknown_pages():
    assert (
        classify_session("https://www.linkedin.com/jobs/", False, "").status is not SessionStatus.OK
    )


def test_parse_ps_output(tmp_path):
    udd = tmp_path / "chrome-profile"
    out = (
        f"  111 /Applications/Google Chrome --user-data-dir={udd} --no-first-run\n"
        f"  222 Google Chrome Helper --type=renderer --user-data-dir={udd}\n"
        f"  333 /Applications/Google Chrome --user-data-dir={udd}-other\n"
        "  444 /Applications/Google Chrome\n"
        f"  {os.getpid()} python --user-data-dir={udd}\n"
        "garbage line\n"
    )
    assert parse_ps_output(out, udd) == [111, 222]


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks")
def test_singleton_lock_detection(tmp_path):
    assert singleton_lock_pid(tmp_path) is None
    os.symlink(f"host-{os.getpid()}", tmp_path / "SingletonLock")
    assert singleton_lock_pid(tmp_path) == os.getpid()
    assert not stale_singleton_lock(tmp_path)
    (tmp_path / "SingletonLock").unlink()
    os.symlink("host-999999999", tmp_path / "SingletonLock")
    assert stale_singleton_lock(tmp_path)


def test_safe_goto_turns_playwright_errors_into_navigation_error():
    from playwright.sync_api import Error as PlaywrightError

    from jobagent.browser.session import NavigationError, safe_goto

    class Page:
        def goto(self, *a, **k):
            raise PlaywrightError("net::ERR_INTERNET_DISCONNECTED\nCall log: ...")

    with pytest.raises(NavigationError, match="could not load https://x.test"):
        safe_goto(Page(), "https://x.test")
