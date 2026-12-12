"""Read the LinkedIn Jobs tracker 'Saved' tab: tabs, rows, show-more/next/scroll loading."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from ..logging_setup import log_event
from ..repo import SavedJob
from ..runctx import RunContext
from . import selectors as sel
from .budget import PageBudget
from .common import dismiss_did_you_apply, ensure_logged_in, require_logged_in_nav
from .pacing import Pacer

log = logging.getLogger("jobagent.saved_jobs")


class ScanError(Exception):
    """The page is not what we expected (selectors need tuning). Never guess; stop."""


# --- in-page JavaScript (kept here, next to the parser that consumes its output) -------------

ROWS_JS = r"""
(src) => {
  const re = new RegExp(src);
  const idOf = (href) => { const m = re.exec(href || ''); return m ? (m[1] || m[2]) : null; };
  const idsIn = (el) => {
    const s = new Set();
    el.querySelectorAll('a[href]').forEach(a => { const i = idOf(a.getAttribute('href')); if (i) s.add(i); });
    return s;
  };
  const deep = (q) => {  // querySelectorAll that also looks inside open shadow roots
    const out = [];
    const walk = (r) => {
      r.querySelectorAll(q).forEach(e => out.push(e));
      r.querySelectorAll('*').forEach(e => { if (e.shadowRoot) walk(e.shadowRoot); });
    };
    walk(document);
    return out;
  };
  const STOP = new Set(['UL', 'OL', 'MAIN', 'SECTION', 'TABLE', 'TBODY', 'BODY', 'HTML']);
  const out = new Map();
  deep('a[href]').forEach(a => {
    const id = idOf(a.getAttribute('href'));
    if (!id || out.has(id)) return;
    let node = a, depth = 0;
    while (node.parentElement && depth < 8) {
      const p = node.parentElement;
      if (STOP.has(p.tagName) || idsIn(p).size > 1) break;
      if ((p.innerText || '').length > 1500) break;
      node = p; depth++;
    }
    const anchors = Array.from(node.querySelectorAll('a[href]')).filter(x => idOf(x.getAttribute('href')) === id);
    if (node === a) anchors.push(a);
    const titles = anchors.map(x => (x.innerText || x.getAttribute('aria-label') || '').trim()).filter(Boolean);
    const text = (node.innerText || '');
    const buttons = Array.from(node.querySelectorAll('button, a[role=button]'))
      .map(b => (b.getAttribute('aria-label') || b.innerText || '').trim()).filter(Boolean).slice(0, 10);
    out.set(id, {
      id,
      href: a.getAttribute('href'),
      titleText: titles[0] || '',
      lines: text.split('\n').map(s => s.trim()).filter(Boolean).slice(0, 40),
      easy: /easy apply/i.test(text) || buttons.some(b => /easy apply/i.test(b)),
      buttons,
    });
  });
  return Array.from(out.values());
}
"""

TABS_JS = r"""
(sel) => {
  // LinkedIn's tracker tabs are plain elements (no role=tab, not a/button), so scan every element
  // and pick the innermost one whose whole text is a tab label ("Saved · 102", "Archived", ...).
  const LABEL = /^(Saved|In Progress|Applied|Interview|Archived)(\s*[·•.|:()-]*\s*\d[\d,]*\)?(\s+jobs?)?)?$/i;
  const deep = (q) => {  // querySelectorAll that also looks inside open shadow roots
    const out = [];
    const walk = (r) => {
      r.querySelectorAll(q).forEach(e => out.push(e));
      r.querySelectorAll('*').forEach(e => { if (e.shadowRoot) walk(e.shadowRoot); });
    };
    walk(document);
    return out;
  };
  const norm = (el) => (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ');
  const found = [];
  deep('*').forEach(el => {
    const text = norm(el);
    if (!text || text.length > 30 || !LABEL.test(text)) return;
    if (Array.from(el.children).some(c => LABEL.test(norm(c)))) return;  // not innermost
    if (el.closest('a[href*="/jobs/view/"]')) return;                    // never inside a job card
    // the visible pill: the element itself or the nearest ancestor with the same text
    let pill = el;
    while (pill.parentElement && norm(pill.parentElement) === text) pill = pill.parentElement;
    // the pills are role=radio: look at the pill, its descendants and 2 ancestors for the checked state
    let anc = pill, ariaChecked = null;
    for (let i = 0; i < 3 && anc && ariaChecked === null; i++, anc = anc.parentElement) {
      if (anc.getAttribute && anc.getAttribute('aria-checked') !== null) ariaChecked = anc.getAttribute('aria-checked');
    }
    const cs = getComputedStyle(pill);
    const flag = (e) => !!e && (e.getAttribute('aria-selected') === 'true'
      || e.getAttribute('aria-pressed') === 'true'
      || e.getAttribute('aria-checked') === 'true'
      || ['true', 'page', 'step', 'location'].includes(e.getAttribute('aria-current'))
      || /\b(active|selected)\b/i.test(typeof e.className === 'string' ? e.className : ''));
    found.push({text, tag: pill.tagName, role: pill.getAttribute('role'),
      bg: cs.backgroundColor, fg: cs.color, ariaChecked,
      attr: ariaChecked === 'true' || flag(pill) || flag(pill.parentElement)
        || !!pill.querySelector('input:checked, [aria-checked="true"]'),
      visible: !!(pill.offsetWidth || pill.offsetHeight || pill.getClientRects().length)});
  });
  const byText = new Map();
  found.forEach(f => { if (!byText.has(f.text) || (f.visible && !byText.get(f.text).visible)) byText.set(f.text, f); });
  const all = Array.from(byText.values());
  const seen = all.filter(f => f.visible);
  const tabs = seen.length >= 2 ? seen : all;  // display:contents / shadow hosts report no box
  const clear = (c) => !c || c === 'transparent' || /rgba\(.*,\s*0\)$/.test(c);
  const count = (key) => tabs.reduce((m, t) => (m[t[key]] = (m[t[key]] || 0) + 1, m), {});
  const bgs = count('bg'), fgs = count('fg');
  return tabs.map(t => {
    // fallback when no aria/class hint: the active pill is the only one with its own fill/text colour
    const anyAria = tabs.some(x => x.ariaChecked !== null && x.ariaChecked !== undefined);
    const styled = !anyAria && tabs.length >= 3 && ((!clear(t.bg) && bgs[t.bg] === 1) || fgs[t.fg] === 1);
    return {text: t.text, selected: t.attr || styled, tag: t.tag, role: t.role, bg: t.bg, fg: t.fg,
      ariaChecked: t.ariaChecked};
  });
}
"""

DIAG_JS = r"""
() => {
  const hits = [];
  const seen = new Set();
  let shadows = 0;
  const walk = (r) => {
    r.querySelectorAll('*').forEach(e => {
      if (e.shadowRoot) { shadows++; walk(e.shadowRoot); }
      const t = (e.innerText || '').trim().replace(/\s+/g, ' ');
      if (t && t.length <= 40 && /saved|applied|progress|interview|archived/i.test(t)
          && !e.closest('a[href*="/jobs/view/"]') && !seen.has(t)) {
        seen.add(t);
        hits.push(e.tagName.toLowerCase() + (e.getAttribute('role') ? '[' + e.getAttribute('role') + ']' : '')
          + ': ' + t);
      }
    });
  };
  walk(document);
  return {url: location.pathname, shadows, frames: window.frames.length,
    body_chars: (document.body.innerText || '').length, hits: hits.slice(0, 15)};
}
"""

SCROLL_LAST_JS = r"""
(src) => {
  const re = new RegExp(src);
  const all = Array.from(document.querySelectorAll('a[href]')).filter(a => re.test(a.getAttribute('href') || ''));
  if (!all.length) return false;
  all[all.length - 1].scrollIntoView({block: 'end'});
  window.scrollTo(0, document.body.scrollHeight);
  return true;
}
"""

# --- parsing (pure, unit-tested) ----------------------------------------------------------------

_NOISE = re.compile(
    r"^(easy apply|apply|applied\b.*|saved\b.*|promoted|actively (recruiting|hiring).*|viewed"
    r"|be an early applicant|\d+\s+(applicants?|connections?|people).*|reposted.*|share|remove"
    r"|unsave|save|more actions|\.\.\.|…|new|top applicant|with verification|verified"
    r"|\d+\s*(minute|hour|day|week|month)s?\s+ago|just now|•|·|\d+)$",
    re.I,
)
_SPLIT = re.compile(r"\s[·•|]\s")
_COUNT = re.compile(r"(\d[\d,]*)")


def _undouble(s: str) -> str:
    """'Role 0Role 0' / 'Role 0 Role 0' -> 'Role 0' (visually-hidden duplicate text)."""
    n = len(s)
    for sep in ("", " "):
        half = (n - len(sep)) // 2
        if half > 0 and 2 * half + len(sep) == n and s[:half] == s[half + len(sep) :]:
            if s[half : half + len(sep)] == sep:
                return s[:half]
    return s


def _clean(s: str) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    s = re.sub(r"\s+with verification$", "", s, flags=re.I)
    return _undouble(s)


_GLUED = re.compile(r"\(Verified job\)|[a-z)](?:Reposted|Posted) \d", re.I)
_POSTED = re.compile(r"\s*(?:Reposted|Posted)\s+\S+\s+ago.*$", re.I)


def split_card_text(text: str) -> tuple[str, str, str] | None:
    """Real tracker cards give ONE glued string: 'T (Verified job)T Company · Place (Hybrid)Posted 1d ago...'.

    Returns (title, company, location), or None if the text does not look like that.
    """
    t = re.sub(r"\s+", " ", text or "").strip()
    if not _GLUED.search(t):
        return None
    if "(Verified job)" in t:
        title, rest = t.split("(Verified job)", 1)
        title, rest = title.strip(), rest.strip()
        if rest.lower().startswith(title.lower()):
            rest = rest[len(title) :].strip()
    else:
        title, rest = "", t
        for n in range(
            6, len(t) // 2 + 1
        ):  # 'T' immediately followed by 'T' (optionally one space)
            if t[n : 2 * n] == t[:n]:
                title, rest = t[:n].strip(), t[2 * n :].strip()
                break
            if t[n : n + 1] == " " and t[n + 1 : 2 * n + 1] == t[:n]:
                title, rest = t[:n].strip(), t[2 * n + 1 :].strip()
                break
        if not title:
            return None
    rest = _POSTED.sub("", rest).strip()
    parts = _SPLIT.split(rest)
    company = parts[0].strip()
    location = parts[1].strip() if len(parts) > 1 else ""
    return (title, company, location) if title else None


def parse_row(raw: dict[str, Any]) -> SavedJob | None:
    """Turn one raw row from ROWS_JS into a SavedJob (None if there is no usable title)."""
    job_id = str(raw.get("id") or "").strip()
    if not job_id:
        return None
    glued = split_card_text(str(raw.get("titleText") or ""))
    if glued:
        gt, gc, gl = glued
        return SavedJob(
            linkedin_job_id=job_id,
            title=gt,
            company=gc,
            location=gl,
            linkedin_url=sel.LINKEDIN_JOB_URL.format(job_id=job_id),
            easy_apply=bool(raw.get("easy")),
            raw_text=_clean(str(raw.get("titleText") or ""))[:600],
        )
    lines: list[str] = []
    for line in raw.get("lines") or []:  # drop consecutive duplicates (visually-hidden copies)
        c = _clean(str(line))
        if c and (not lines or lines[-1].lower() != c.lower()):
            lines.append(c)
    title_src = str(raw.get("titleText") or "").split("\n")[0]
    title = _clean(title_src) or (lines[0] if lines else "")
    if not title:
        return None
    rest = [ln for ln in lines if ln.lower() != title.lower() and not _NOISE.match(ln)]
    company, location = "", ""
    if rest:
        parts = _SPLIT.split(rest[0])
        company = parts[0].strip()
        if len(parts) > 1:
            location = parts[1].strip()
        elif len(rest) > 1:
            location = _SPLIT.split(rest[1])[0].strip()
    return SavedJob(
        linkedin_job_id=job_id,
        title=title,
        company=company,
        location=location,
        linkedin_url=sel.LINKEDIN_JOB_URL.format(job_id=job_id),
        easy_apply=bool(raw.get("easy")),
        raw_text=" | ".join(lines)[:600],
    )


@dataclass(frozen=True)
class Tab:
    name: str
    count: int | None
    selected: bool


def parse_tabs(raw: list[dict[str, Any]]) -> list[Tab]:
    tabs: list[Tab] = []
    for r in raw:
        text = str(r.get("text", ""))
        m = re.match(r"^(Saved|In Progress|Applied|Interview|Archived)\b", text, re.I)
        if not m:
            continue
        digits = _COUNT.search(text[m.end() :])
        tabs.append(
            Tab(
                name=m.group(1).title(),
                count=int(digits.group(1).replace(",", "")) if digits else None,
                selected=bool(r.get("selected")),
            )
        )
    return tabs


def saved_tab_state(tabs: list[Tab]) -> tuple[Tab | None, bool]:
    """(saved_tab, saved_is_the_only_selected_tab)."""
    saved = next((t for t in tabs if t.name == "Saved"), None)
    others_selected = any(t.selected for t in tabs if t.name != "Saved")
    return saved, bool(saved and saved.selected and not others_selected)


# --- page operations ----------------------------------------------------------------------------


def read_tabs(page: Any) -> list[Tab]:
    """Tabs of the main page; if none, of every iframe (LinkedIn may embed the tracker)."""
    tabs = parse_tabs(page.evaluate(TABS_JS, sel.TAB_CANDIDATES))
    if tabs:
        return tabs
    for frame in getattr(page, "frames", [])[1:]:
        try:
            tabs = parse_tabs(frame.evaluate(TABS_JS, sel.TAB_CANDIDATES))
        except Exception:  # noqa: BLE001  (detached / cross-origin frame)
            continue
        if tabs:
            return tabs
    return []


def wait_for_tabs(page: Any, seconds: float = 12.0) -> list[Tab]:
    """The pills render after the page settles: poll instead of reading once."""
    deadline = time.monotonic() + seconds
    while True:
        tabs = read_tabs(page)
        if tabs or time.monotonic() >= deadline:
            return tabs
        page.wait_for_timeout(1500)


def tab_diagnostics(page: Any) -> str:
    """Short text for the error message: what the page shows around the tab labels. No job data."""
    try:
        d = page.evaluate(DIAG_JS)
    except Exception as exc:  # noqa: BLE001
        return f"(diagnostics failed: {exc})"
    hits = "; ".join(d["hits"]) or "none"
    return (
        f"page {d['url']}, text {d['body_chars']} chars, shadow roots {d['shadows']}, "
        f"frames {d['frames']}, texts mentioning saved/applied/...: {hits}"
    )


def read_rows(page: Any) -> list[SavedJob]:
    jobs: list[SavedJob] = []
    for raw in page.evaluate(ROWS_JS, sel.JOB_ID_FROM_HREF):
        job = parse_row(raw)
        if job is None:
            log_event(log, "row_skipped_no_title", logging.WARNING, job_id=raw.get("id"))
            continue
        jobs.append(job)
    return jobs


def _first_actionable(page: Any, candidates: list[Any]) -> Any | None:
    for loc in candidates:
        try:
            n = loc.count()
        except Exception:  # noqa: BLE001
            continue
        for i in range(min(n, 5)):
            item = loc.nth(i)
            try:
                if item.is_visible() and item.is_enabled():
                    return item
            except Exception:  # noqa: BLE001
                continue
    return None


def _click_saved_tab(page: Any) -> bool:
    pattern = re.compile(sel.SAVED_TAB_TEXT, re.I)
    candidates = [
        page.get_by_role("radio").filter(has_text=pattern),  # real tracker: role=radio pills
        page.get_by_role("tab").filter(has_text=pattern),
        page.locator("[role='tablist'] a, [role='tablist'] button").filter(has_text=pattern),
        page.locator("nav a, nav button").filter(has_text=pattern),
        page.locator("a, button").filter(has_text=pattern),
        page.get_by_text(pattern),  # LinkedIn's tracker pills are plain elements
    ]
    item = _first_actionable(page, candidates)
    if item is None:
        return False
    item.click()
    return True


def find_more_control(page: Any) -> Any | None:
    return _first_actionable(
        page,
        [
            page.get_by_role("button", name=re.compile(sel.MORE_BUTTON_NAME, re.I)),
            page.get_by_role("button", name=re.compile(sel.NEXT_BUTTON_NAME, re.I)),
            page.locator(sel.NEXT_CSS),
        ],
    )


@dataclass
class ScanResult:
    jobs: list[SavedJob] = field(default_factory=list)
    expected: int | None = None
    complete: bool = False
    reason: str = ""
    rounds: int = 0


def open_saved_tab(
    page: Any,
    budget: PageBudget,
    ctx: RunContext,
    *,
    tracker_url: str = sel.LINKEDIN_TRACKER_URL,
    host_suffix: str = "linkedin.com",
    trust_saved_tab: bool = False,
    pacer: Pacer | None = None,
) -> int | None:
    """Navigate to the tracker, guard against login/challenge, and make sure the SAVED tab is
    the active one. Returns the count shown on the Saved tab (None if it shows no number)."""
    pacer = pacer or Pacer.default()
    budget.spend("tracker")
    pacer.goto(page, tracker_url)
    ensure_logged_in(page, sel.TRACKER_OK_PATH_PREFIXES, host_suffix)
    dismiss_did_you_apply(page)
    ctx.screenshot(page, "tracker")

    tabs = wait_for_tabs(page)
    saved, active = saved_tab_state(tabs)
    if saved is None:
        require_logged_in_nav(page)  # logged out => BLOCKED (exit 3), not a selector error
        raise ScanError(
            "could not find the 'Saved' tab on the Jobs tracker page (tabs seen: "
            f"{[t.name for t in tabs]}). What the page shows: {tab_diagnostics(page)}. "
            "Run: agent snapshot saved"
        )
    if not active:
        budget.spend("saved-tab-click")
        if not _click_saved_tab(page):
            raise ScanError("found the Saved tab but could not click it. Run: agent snapshot saved")
        pacer.settle(page)
        dismiss_did_you_apply(page)
        saved, active = saved_tab_state(read_tabs(page))
    if not active and not trust_saved_tab:
        raise ScanError(
            "could not confirm the Saved tab is the active tab (refusing to read: reading the "
            "Applied/In Progress tab by mistake would queue already-applied jobs). "
            f"Tabs seen: {[(t.name, t.selected) for t in read_tabs(page)]}. "
            "Run: agent snapshot saved"
        )
    log_event(log, "saved_tab_ready", active_confirmed=active, count=saved.count if saved else None)
    return saved.count if saved else None


def scan_saved_jobs(
    page: Any,
    budget: PageBudget,
    ctx: RunContext,
    *,
    limit: int | None = None,
    trust_saved_tab: bool = False,
    tracker_url: str = sel.LINKEDIN_TRACKER_URL,
    host_suffix: str = "linkedin.com",
    pacer: Pacer | None = None,
    max_rounds: int = 250,
    stall_rounds: int = 3,
) -> ScanResult:
    pacer = pacer or Pacer.default()
    expected = open_saved_tab(
        page, budget, ctx, tracker_url=tracker_url, host_suffix=host_suffix,
        trust_saved_tab=trust_saved_tab, pacer=pacer,
    )  # fmt: skip
    result = ScanResult(expected=expected)
    found: dict[str, SavedJob] = {}
    stalled = 0

    while result.rounds < max_rounds:
        ctx.check_stop()
        result.rounds += 1
        before = len(found)
        for job in read_rows(page):
            found.setdefault(job.linkedin_job_id, job)
        log_event(log, "scan_round", round=result.rounds, found=len(found), expected=expected)

        if limit is not None and len(found) >= limit:
            result.reason = f"stopped at --limit {limit}"
            break
        if expected is not None and len(found) >= expected:
            result.complete = True
            result.reason = "found all jobs shown on the Saved tab"
            break
        stalled = 0 if len(found) > before else stalled + 1

        control = find_more_control(page)
        if control is not None:
            budget.spend("more/next")
            control.click()
            pacer.pagination(page)
            dismiss_did_you_apply(page)
            stalled = max(stalled - 1, 0)  # clicking a control is progress, give the page a round
            continue
        page.evaluate(SCROLL_LAST_JS, sel.JOB_ID_FROM_HREF)
        pacer.pagination(page)
        if stalled >= stall_rounds:
            result.reason = "no more rows loaded (end of list)"
            result.complete = expected is None
            break
    else:
        result.reason = f"stopped after {max_rounds} rounds"

    if not found:
        raise ScanError(
            "the Saved tab is active but no job links were found. Selectors need tuning. "
            "Run: agent snapshot saved"
        )
    result.jobs = list(found.values())
    log_event(log, "scan_finished", found=len(found), expected=expected,
              complete=result.complete, reason=result.reason)  # fmt: skip
    return result
