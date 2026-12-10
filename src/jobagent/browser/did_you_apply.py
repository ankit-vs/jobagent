"""Answer LinkedIn's "Did you apply?" prompt with Yes, only after a verified submission.

Best effort and fail-safe: the dialog is found by its wording, the "Yes" button by its visible
text, and the job is only reported as confirmed when the dialog is seen to close afterwards. If the
prompt is not there (LinkedIn only shows it after an Apply click it saw), NOTHING is clicked and the
result says so. The live DOM has not been observed: selectors follow the M1 style (role + text).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from ..logging_setup import log_event
from . import selectors as sel

log = logging.getLogger("jobagent.did_you_apply")
YES_NAME = re.compile(r"^\s*yes\b", re.I)


@dataclass(frozen=True)
class AnswerResult:
    status: str  # answered | no_prompt | failed
    detail: str


def _dialog(page: Any) -> Any:
    return page.locator("[role='dialog'], [role='alertdialog'], .artdeco-modal").filter(
        has_text=re.compile(sel.DID_YOU_APPLY_TEXT, re.I)
    )


def answer_yes(page: Any) -> AnswerResult:
    """Click Yes in the open 'Did you apply?' dialog (never anything else)."""
    try:
        dlg = _dialog(page)
        if dlg.count() == 0 or not dlg.first.is_visible():
            return AnswerResult("no_prompt", "LinkedIn showed no 'Did you apply?' prompt")
        yes = dlg.first.get_by_role("button", name=YES_NAME)
        if yes.count() == 0:
            return AnswerResult("failed", "the prompt has no button named 'Yes'")
        yes.first.click(timeout=4000)
        page.wait_for_timeout(1200)
        if _dialog(page).count() and _dialog(page).first.is_visible():
            # a follow-up step may remain (e.g. "tell us more"): only a closed dialog counts
            return AnswerResult("failed", "clicked 'Yes' but the prompt is still open")
        log_event(log, "did_you_apply_answered_yes")
        return AnswerResult("answered", "answered 'Yes' on LinkedIn's prompt")
    except Exception as e:  # noqa: BLE001 - never break the run over LinkedIn's page
        return AnswerResult("failed", f"{type(e).__name__}: {str(e).splitlines()[0][:120]}")


_CAPTCHA_JS = """() => {
  const big = (e) => {
    const r = e.getBoundingClientRect();
    return r.width >= 200 && r.height >= 50;
  };
  const sels = ["iframe[src*='recaptcha']", "iframe[src*='hcaptcha']", "iframe[src*='turnstile']",
    ".g-recaptcha", ".h-captcha", ".cf-turnstile"];
  for (const s of sels) {
    for (const e of document.querySelectorAll(s)) {
      if (e.closest('.grecaptcha-badge')) continue;   // the invisible-reCAPTCHA corner badge
      if (big(e)) return true;
    }
  }
  return false;
}"""


def has_captcha(page: Any) -> bool:
    """True if a visible CAPTCHA widget is on the page (the agent never solves or bypasses it)."""
    try:
        return bool(page.evaluate(_CAPTCHA_JS))
    except Exception:  # noqa: BLE001
        return False
