"""LinkedIn session health check (M0). Reads nothing but the URL, login-form presence and text."""

from __future__ import annotations

import enum
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from ..logging_setup import log_event
from ..runctx import RunContext
from . import selectors as sel
from .session import safe_goto

log = logging.getLogger("jobagent.linkedin")


class SessionStatus(enum.StrEnum):
    OK = "OK"
    NOT_LOGGED_IN = "NOT_LOGGED_IN"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True)
class SessionResult:
    status: SessionStatus
    reason: str
    url: str


def classify_session(
    url: str,
    has_login_form: bool,
    body_text: str,
    ok_prefixes: tuple[str, ...] = sel.LOGGED_IN_PATH_PREFIXES,
    host_suffix: str = "linkedin.com",
) -> SessionResult:
    """Pure decision logic (unit-tested). Anything unexpected is treated as BLOCKED, never OK."""
    parsed = urlparse(url)
    host, path = (parsed.hostname or "").lower(), parsed.path.lower()
    text = body_text.lower()

    if not host.endswith(host_suffix):
        return SessionResult(
            SessionStatus.BLOCKED, f"redirected away from LinkedIn ({host or url})", url
        )
    if any(f in path for f in sel.CHALLENGE_PATH_FRAGMENTS):
        return SessionResult(
            SessionStatus.BLOCKED, f"LinkedIn challenge/restriction page ({path})", url
        )
    if any(t in text for t in sel.CHALLENGE_TEXT):
        return SessionResult(SessionStatus.BLOCKED, "human-verification text on page", url)
    if any(f in path for f in sel.LOGIN_PATH_FRAGMENTS) or has_login_form:
        return SessionResult(SessionStatus.NOT_LOGGED_IN, "login page shown", url)
    if path.startswith(ok_prefixes):
        return SessionResult(SessionStatus.OK, "logged-in page loaded, no login form", url)
    return SessionResult(SessionStatus.BLOCKED, f"unexpected page ({path or '/'})", url)


def check_linkedin_session(context: Any, ctx: RunContext) -> SessionResult:
    """Open the LinkedIn feed in the persistent profile and classify what we land on."""
    page = context.pages[0] if context.pages else context.new_page()
    ctx.check_stop()
    safe_goto(page, sel.LINKEDIN_FEED_URL)
    page.wait_for_timeout(3000)  # let client-side redirects (e.g. to /login) settle
    url = page.url.split("?")[0].split("#")[0]  # never log query strings (may hold tokens)
    try:
        has_form = page.locator(sel.LOGIN_FORM).count() > 0
    except Exception:  # noqa: BLE001
        has_form = False
    try:
        body = page.inner_text("body", timeout=5000)[:4000]
    except Exception:  # noqa: BLE001
        body = ""
    result = classify_session(url, has_form, body)
    ctx.screenshot(page, "check-session")
    log_event(log, "session_checked", status=result.status.value, reason=result.reason, url=url)
    return result
