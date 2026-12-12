"""ATS adapters: thin per-platform knowledge on top of the Universal Form Engine."""

from __future__ import annotations

import re
from typing import Any

from ..engine.fields import APPLY_BUTTON
from ..engine.options import norm


class Adapter:
    name = "generic"
    # M3: only adapters that passed their fixtures may fill without --any-host
    fill_allowed = False

    def matches(self, url: str) -> bool:
        return True

    def target(self, page: Any) -> Any:
        """The Page or Frame that holds the application form."""
        return page

    def wait_for_form(self, page: Any, seconds: float = 15.0) -> None:
        """Give an embedded form (iframe) time to load. Default: nothing to wait for."""

    def open_apply_form(self, page: Any) -> Any:
        """On a job-details page, click the 'Apply' link ONCE to reach the form (not a submit).

        Returns the page to continue on (a new tab if one opened) or None if there is no such
        link. Buttons whose text mentions submit/send are never clicked.
        """
        ctx = page.context
        before = len(ctx.pages)
        for role in ("link", "button"):
            loc = page.get_by_role(role, name=re.compile(r"^\s*apply", re.I))
            for i in range(min(loc.count(), 6)):
                el = loc.nth(i)
                try:
                    text = el.inner_text(timeout=1500).strip()
                except Exception:  # noqa: BLE001
                    continue
                if "submit" in norm(text) or "send" in norm(text) or not APPLY_BUTTON.match(text):
                    continue
                el.click(timeout=4000)
                page.wait_for_timeout(1500)
                return ctx.pages[-1] if len(ctx.pages) > before else page
        return None
