"""Did the application go through? Reads what the page says, never guesses (decision D-43).

`detect` turns a page snapshot (URL, title, visible text, number of form controls) into a verdict:

* confirmed  - the page says the application was received (phrase match) and the form is gone;
* failed     - the page shows validation / submission errors;
* pending    - the application form is still on screen and nothing says it was sent;
* unclear    - no form, no confirmation wording: the agent asks you.

All wording lives in the two phrase sets below (shared matching module, engine/matching.py), so a
new variant is added in ONE place. Evidence (matched phrase, URL shape, title) is returned with
every verdict and is what gets stored with the attempt.
"""

from __future__ import annotations

import re
import select
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from . import matching

Status = Literal["confirmed", "failed", "pending", "unclear"]

CONFIRM_PHRASES = [
    "thank you for applying", "thanks for applying", "thank you for your application",
    "thanks for your application", "thank you for submitting your application",
    "thank you for your interest", "thank you for applying to",
    "your application has been submitted", "your application has been received",
    "your application was submitted", "your application was successfully submitted",
    "your application has been sent", "your application is complete",
    "application submitted", "application received", "application sent",
    "application complete", "application successfully submitted",
    "we have received your application", "we received your application",
    "we have received your submission", "we have your application",
    "successfully submitted your application", "you have successfully applied",
    "you have applied", "you applied", "you have already applied",
    "your submission has been received", "submission received",
    "we will review your application", "our team will review your application",
    "a member of our team will be in touch", "we will be in touch",
    "we ll be in touch", "someone will review your application",
]  # fmt: skip
ERROR_PHRASES = [
    "this field is required", "please complete this field", "please fill out this field",
    "please fill in this field", "is required", "please fix the errors",
    "please correct the errors", "please correct the following", "there was a problem",
    "there was an error submitting", "something went wrong", "couldnt submit your application",
    "could not submit your application", "failed to submit", "unable to submit",
    "enter a valid", "please enter a valid", "invalid email", "must be completed",
    "please select an option", "please select a", "you must agree", "complete the captcha",
    "please verify you are human", "verification failed",
]  # fmt: skip
URL_HINTS = re.compile(
    r"(thank[-_ ]?you|/thanks|/confirmation|/confirmed|/submitted|/success|/applied|"
    r"/application[-_/]?(?:complete|received|submitted)|[?&]submitted=true)",
    re.I,
)

confirm_set = matching.register("submission.confirm", CONFIRM_PHRASES, threshold=0.9)
error_set = matching.register("submission.error", ERROR_PHRASES, threshold=0.92)

MIN_FORM_CONTROLS = 3  # a page with this many visible inputs still shows an application form


@dataclass
class PageSnap:
    url: str
    title: str
    text: str
    controls: int  # visible text inputs / textareas / selects / file inputs


@dataclass
class Verdict:
    status: Status
    reason: str
    matched: list[str] = field(default_factory=list)
    url_hint: bool = False

    def evidence(self, snap: PageSnap) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "matched": self.matched,
            "url_hint": self.url_hint,
            "url": snap.url.split("?")[0].split("#")[0],
            "title": snap.title[:160],
            "form_controls": snap.controls,
        }


def _strip_url(url: str) -> str:
    return url.split("#")[0]


def detect(snap: PageSnap) -> Verdict:
    """Classify one snapshot. The form being gone is what makes confirmation wording count."""
    text = f"{snap.title}\n{snap.text}"
    form_open = snap.controls >= MIN_FORM_CONTROLS
    ok = confirm_set.search(text)
    bad = error_set.search(snap.text)
    hint = bool(URL_HINTS.search(_strip_url(snap.url)))
    if ok and not form_open:
        names = [h.phrase for h in ok[:3]]
        return Verdict("confirmed", f"page says: '{names[0]}' and the form is gone", names, hint)
    if hint and not form_open and not bad:
        return Verdict(
            "confirmed", "the address looks like a confirmation page and the form is gone", [], True
        )
    if bad and form_open:
        return Verdict("failed", f"the form shows errors: '{bad[0].phrase}'",
                       [h.phrase for h in bad[:3]], hint)  # fmt: skip
    if bad:
        return Verdict("failed", f"the page reports a problem: '{bad[0].phrase}'",
                       [h.phrase for h in bad[:3]], hint)  # fmt: skip
    if form_open:
        why = "the application form is still open"
        if ok:
            why += f" (it mentions '{ok[0].phrase}', but the fields are still there)"
        return Verdict("pending", why, [], hint)
    return Verdict("unclear", "no confirmation wording and no form on the page", [], hint)


_SNAP_JS = r"""
() => {
  const vis = (e) => { const r = e.getBoundingClientRect();
    const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const n = Array.from(document.querySelectorAll(
    "input:not([type=hidden]):not([type=submit]):not([type=button]), textarea, select")).filter(vis)
    .length;
  return {text: (document.body ? document.body.innerText : '') || '', controls: n};
}
"""


def snapshot(page: Any) -> PageSnap | None:
    """Read the page; None if it is closed or cannot be read."""
    try:
        if page.is_closed():
            return None
        got = dict(page.evaluate(_SNAP_JS) or {})
        for fr in list(getattr(page, "frames", []))[1:]:  # embedded boards show the result inside
            try:
                sub = fr.evaluate(_SNAP_JS) or {}
            except Exception:  # noqa: BLE001  (frame navigating or detached)
                continue
            got["text"] = f"{got.get('text', '')}\n{sub.get('text', '')}"
            got["controls"] = int(got.get("controls", 0)) + int(sub.get("controls", 0))
        try:
            title = page.title()
        except Exception:  # noqa: BLE001
            title = ""
        return PageSnap(str(page.url), title, str(got.get("text", ""))[:60000],
                        int(got.get("controls", 0)))  # fmt: skip
    except Exception:  # noqa: BLE001 - navigating or closed: try again on the next poll
        return None


_RANK = {"confirmed": 3, "failed": 2, "pending": 1, "unclear": 0}


def best_of(snaps: list[PageSnap]) -> tuple[Verdict, PageSnap] | None:
    """The most informative verdict across open pages (the form can open a new tab)."""
    best: tuple[Verdict, PageSnap] | None = None
    for s in snaps:
        v = detect(s)
        if best is None or _RANK[v.status] > _RANK[best[0].status]:
            best = (v, s)
    return best


@dataclass
class WatchResult:
    ended: Literal["confirmed", "user_done", "closed", "timeout"]
    verdict: Verdict | None
    snap: PageSnap | None


def enter_pressed(wait_seconds: float) -> bool:
    """True if the user pressed Enter within `wait_seconds` (consumes the line)."""
    if not sys.stdin or not sys.stdin.isatty():
        time.sleep(wait_seconds)
        return False
    ready, _, _ = select.select([sys.stdin], [], [], wait_seconds)
    if ready:
        sys.stdin.readline()
        return True
    return False


def watch(
    get_pages: Callable[[], list[Any]],
    pressed: Callable[[float], bool] = enter_pressed,
    *, interval: float = 2.0, max_seconds: float = 1800.0,
    check_stop: Callable[[], None] = lambda: None,
    clock: Callable[[], float] = time.monotonic,
    on_tick: Callable[[Verdict | None], None] | None = None,
) -> WatchResult:  # fmt: skip
    """Poll the open pages until: confirmation shows, you press Enter, Chrome closes, time is up.

    The last readable verdict is kept, so closing Chrome right after submitting still counts."""
    started = clock()
    last: tuple[Verdict, PageSnap] | None = None
    while True:
        check_stop()
        snaps = [s for s in (snapshot(p) for p in get_pages()) if s is not None]
        if snaps:
            last = best_of(snaps) or last
            if on_tick:
                on_tick(last[0] if last else None)
            if last and last[0].status == "confirmed":
                return WatchResult("confirmed", last[0], last[1])
        elif not _any_open(get_pages):
            return WatchResult("closed", last[0] if last else None, last[1] if last else None)
        if clock() - started > max_seconds:
            return WatchResult("timeout", last[0] if last else None, last[1] if last else None)
        if pressed(interval):
            snaps = [s for s in (snapshot(p) for p in get_pages()) if s is not None]
            if snaps:
                last = best_of(snaps) or last
            return WatchResult("user_done", last[0] if last else None, last[1] if last else None)


def _any_open(get_pages: Callable[[], list[Any]]) -> bool:
    try:
        return any(not p.is_closed() for p in get_pages())
    except Exception:  # noqa: BLE001
        return False
