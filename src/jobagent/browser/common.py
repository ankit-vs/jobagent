"""Shared page helpers: login/challenge guard and the 'Did you apply?' dialog."""

from __future__ import annotations

import logging
import re
from typing import Any

from ..logging_setup import log_event
from . import selectors as sel
from .linkedin import SessionResult, SessionStatus, classify_session

log = logging.getLogger("jobagent.page")


class BlockedError(Exception):
    """Logged out, challenged, or on an unexpected page: stop the run (never work around it)."""

    def __init__(self, result: SessionResult) -> None:
        super().__init__(f"{result.status.value}: {result.reason}")
        self.result = result


def page_signals(page: Any) -> tuple[str, bool, str]:
    url = page.url.split("?")[0].split("#")[0]  # never keep query strings (may hold tokens)
    try:
        has_form = page.locator(sel.LOGIN_FORM).count() > 0
    except Exception:  # noqa: BLE001
        has_form = False
    try:
        body = page.inner_text("body", timeout=5000)[:4000]
    except Exception:  # noqa: BLE001
        body = ""
    return url, has_form, body


def ensure_logged_in(
    page: Any,
    ok_prefixes: tuple[str, ...] = sel.TRACKER_OK_PATH_PREFIXES,
    host_suffix: str = "linkedin.com",
) -> SessionResult:
    """Raise BlockedError unless the current page is a normal logged-in LinkedIn page."""
    url, has_form, body = page_signals(page)
    result = classify_session(url, has_form, body, ok_prefixes, host_suffix)
    if result.status is not SessionStatus.OK:
        raise BlockedError(result)
    return result


def require_logged_in_nav(page: Any) -> None:
    """Fail closed: BlockedError unless the signed-in nav ("My Network", "Messaging") is shown.

    Used when the page has no tabs: a logged-out visitor can be served the same URL with no
    login redirect, which classify_session alone would call OK.
    """
    url, _form, body = page_signals(page)
    if re.search(r"\bMy Network\b", body) and re.search(r"\bMessaging\b", body):
        return
    raise BlockedError(
        SessionResult(
            SessionStatus.NOT_LOGGED_IN,
            "LinkedIn's signed-in navigation is not shown (logged out, or the page changed). "
            "Run: agent check-session",
            url,
        )
    )


def dismiss_did_you_apply(page: Any) -> bool:
    """If LinkedIn's 'Did you apply?' dialog is open, close it WITHOUT answering.

    The agent only ever answers Yes after a verified submission (M4); never in M1.
    """
    try:
        dialog = page.locator("[role='dialog'], [role='alertdialog'], .artdeco-modal").filter(
            has_text=re.compile(sel.DID_YOU_APPLY_TEXT, re.I)
        )
        if dialog.count() == 0 or not dialog.first.is_visible():
            return False
        log_event(log, "did_you_apply_dialog_dismissed")
        page.keyboard.press("Escape")
        page.wait_for_timeout(600)
        if dialog.count() and dialog.first.is_visible():
            close = dialog.first.locator(
                "button[aria-label*='dismiss' i], button[aria-label*='close' i]"
            )
            if close.count():
                close.first.click()
                page.wait_for_timeout(400)
        return True
    except Exception as e:  # noqa: BLE001 - best effort
        log_event(log, "dialog_check_failed", logging.DEBUG, error=str(e).splitlines()[0])
        return False
