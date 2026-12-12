"""Greenhouse reference adapter (M3, dry run only: it never submits).

Facts it relies on (from the real Greenhouse snapshot, 2026-11-25, and Greenhouse's public board
markup): the form is inline on boards.greenhouse.io / job-boards.greenhouse.io pages, or inside a
greenhouse.io iframe when embedded in a company site; select-like questions are placeholder-style
comboboxes whose options exist only after opening; a reCAPTCHA iframe is present (a submit-time
concern for M4, never touched here); an 'Autofill my application' button exists and is NEVER
clicked (it would send the resume to a third party).
"""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..engine.detect import host_of
from .base import Adapter

NEVER_CLICK = ("autofill", "submit", "send application")


class GreenhouseAdapter(Adapter):
    name = "greenhouse"
    fill_allowed = True

    def matches(self, url: str) -> bool:
        host = host_of(url)
        if host.endswith("greenhouse.io"):
            return True
        return "gh_jid" in parse_qs(urlparse(url).query)

    def wait_for_form(self, page: Any, seconds: float = 15.0) -> None:
        """Careers pages embed the board in an iframe that loads after the page: wait for it.

        Only when the page is not itself a greenhouse.io board. Scrolls once (lazy iframes)."""
        if host_of(page.url).endswith("greenhouse.io"):
            return
        deadline = time.monotonic() + seconds
        scrolled = False
        while time.monotonic() < deadline:
            if self.target(page) is not page:
                return
            if not scrolled:
                scrolled = True
                try:
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                except Exception:  # noqa: BLE001
                    pass
            page.wait_for_timeout(1000)

    def target(self, page: Any) -> Any:
        """A greenhouse.io iframe with inputs (embedded board) if there is one, else the page."""
        for fr in page.frames:
            if fr is page.main_frame:
                continue
            if "greenhouse.io" in (fr.url or "").lower():
                try:
                    if fr.locator("input, textarea, select").count() >= 3:
                        return fr
                except Exception:  # noqa: BLE001 - frame navigating
                    continue
        return page
