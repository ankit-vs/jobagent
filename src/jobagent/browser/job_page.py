"""Read facts from an already-open LinkedIn job page: description text, closed / applied hints.

Read-only: nothing is clicked. The description selectors are best-effort (written without the live
DOM, like the M1 selectors were): `agent snapshot job --job-id N` shows what to tune if jd_status
comes back 'empty'.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from . import selectors as sel

JD_JS = r"""
() => {
  const clean = (s) => (s || '').replace(/ /g, ' ').replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n').trim();
  const sels = ['#job-details', '.jobs-description__content', '.jobs-description',
    '.jobs-box__html-content', '[class*="description__text"]'];
  for (const s of sels) {
    const el = document.querySelector(s);
    if (el && (el.innerText || '').trim().length > 200) return {text: clean(el.innerText), via: s};
  }
  const heads = Array.from(document.querySelectorAll('h1,h2,h3,h4,span,div,p'))
    .filter(e => e.children.length <= 1 && /^\s*about the job\s*$/i.test(e.innerText || ''));
  for (const h of heads) {
    let n = h;
    for (let i = 0; i < 6 && n.parentElement; i++) {
      n = n.parentElement;
      const t = n.innerText || '';
      if (t.length > 400) return {text: clean(t.replace(/^\s*about the job\s*/i, '')), via: 'heading'};
    }
  }
  return {text: '', via: ''};
}
"""

_TAIL_CUT = re.compile(
    r"\n\s*(set alert for similar jobs|similar jobs|about the company|meet the hiring team|"
    r"more jobs|show less|people also viewed)\b.*",
    re.I | re.S,
)
MAX_CHARS = 20000


@dataclass(frozen=True)
class JobPageFacts:
    description: str
    jd_status: str  # ok | empty
    closed: bool
    applied: bool
    via: str = ""


def clean_description(text: str) -> str:
    return _TAIL_CUT.sub("", text or "").strip()[:MAX_CHARS]


def closed_or_applied(body_text: str) -> tuple[bool, bool]:
    low = (body_text or "").lower()
    closed = any(re.search(p, low) for p in sel.CLOSED_TEXT)
    applied = any(re.search(p, low) for p in sel.ALREADY_APPLIED_TEXT)
    return closed, applied


def read_job_page(page: Any) -> JobPageFacts:
    """Whole-page text is scanned for closed/applied wording (page_signals only keeps 4000 chars)."""
    try:
        body = page.inner_text("body", timeout=8000)
    except Exception:  # noqa: BLE001
        body = ""
    closed, applied = closed_or_applied(body)
    try:
        got = page.evaluate(JD_JS) or {}
    except Exception:  # noqa: BLE001
        got = {}
    text = clean_description(str(got.get("text", "")))
    return JobPageFacts(
        description=text,
        jd_status="ok" if len(text) >= 200 else "empty",
        closed=closed,
        applied=applied,
        via=str(got.get("via", "")),
    )
