"""Diagnostics for selector tuning: save a structure dump + screenshot of a real page.

The text dump contains job titles/companies and URL paths without query strings. The full
page.html also contains whatever LinkedIn shows (possibly your name): keep it local.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..runctx import RunContext
from . import selectors as sel
from .budget import PageBudget
from .common import dismiss_did_you_apply, ensure_logged_in
from .pacing import Pacer
from .saved_jobs import ROWS_JS, TABS_JS, read_tabs

_ANCESTORS_JS = r"""
(src) => {
  const re = new RegExp(src);
  const a = Array.from(document.querySelectorAll('a[href]')).find(x => re.test(x.getAttribute('href') || ''));
  if (!a) return [];
  const chain = []; let n = a;
  for (let i = 0; i < 9 && n && n.tagName !== 'BODY'; i++, n = n.parentElement) {
    chain.push({
      tag: n.tagName.toLowerCase(),
      role: n.getAttribute('role'),
      cls: (typeof n.className === 'string' ? n.className : '').slice(0, 120),
      data: Array.from(n.attributes).filter(x => x.name.startsWith('data-')).map(x => x.name).slice(0, 8),
      textLen: (n.innerText || '').length,
    });
  }
  return chain;
}
"""

_CONTROLS_JS = r"""
() => Array.from(document.querySelectorAll('button, a, [role=button]'))
  .map(el => ({
    tag: el.tagName.toLowerCase(),
    role: el.getAttribute('role'),
    aria: el.getAttribute('aria-label'),
    text: (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 80),
    cls: (typeof el.className === 'string' ? el.className : '').slice(0, 100),
    href: (el.getAttribute('href') || '').split('?')[0].slice(0, 120),
    visible: !!(el.offsetWidth || el.offsetHeight),
  }))
  .filter(x => /apply/i.test((x.aria || '') + ' ' + x.text))
  .slice(0, 25)
"""


def _write(ctx: RunContext, name: str, text: str) -> Path:
    path = ctx.run_dir / name
    path.write_text(text, encoding="utf-8")
    return path


def snapshot_saved(
    page: Any, budget: PageBudget, ctx: RunContext, pacer: Pacer | None = None
) -> list[Path]:
    pacer = pacer or Pacer.default()
    budget.spend("snapshot-tracker")
    pacer.goto(page, sel.LINKEDIN_TRACKER_URL)
    ensure_logged_in(page)
    dismiss_did_you_apply(page)
    ctx.screenshot(page, "snapshot-tracker")
    lines = ["# Tracker snapshot", f"url: {page.url.split('?')[0]}"]
    lines.append("## tabs (parsed)")
    lines += [f"- {t}" for t in read_tabs(page)]
    lines.append("## tabs (raw)")
    lines.append(json.dumps(page.evaluate(TABS_JS, sel.TAB_CANDIDATES), indent=1))
    rows = page.evaluate(ROWS_JS, sel.JOB_ID_FROM_HREF)
    lines.append(f"## job rows found by the default selectors: {len(rows)}")
    for r in rows[:4]:
        lines.append(json.dumps({**r, "href": str(r.get("href", "")).split("?")[0]}, indent=1))
    lines.append("## ancestor chain of the first job link (inner -> outer)")
    for node in page.evaluate(_ANCESTORS_JS, sel.JOB_ID_FROM_HREF):
        lines.append(json.dumps(node))
    lines.append("## more/next controls visible")
    for name in ("show more", "see more", "load more", "next"):
        n = page.get_by_role("button", name=re.compile(name, re.I)).count()
        lines.append(f"- button '{name}': {n}")
    txt = _write(ctx, "snapshot-saved.txt", "\n".join(lines))
    html = _write(ctx, "snapshot-saved.html", page.content())
    return [txt, html]


def snapshot_job(
    page: Any, budget: PageBudget, ctx: RunContext, job_id: str, pacer: Pacer | None = None
) -> list[Path]:
    pacer = pacer or Pacer.default()
    budget.spend("snapshot-job")
    pacer.goto(page, sel.LINKEDIN_JOB_URL.format(job_id=job_id))
    ensure_logged_in(page)
    dismiss_did_you_apply(page)
    ctx.screenshot(page, f"snapshot-job-{job_id}")
    lines = [
        f"# Job page snapshot {job_id}",
        f"url: {page.url.split('?')[0]}",
        "## apply-like controls",
    ]
    for c in page.evaluate(_CONTROLS_JS):
        lines.append(json.dumps(c))
    txt = _write(ctx, f"snapshot-job-{job_id}.txt", "\n".join(lines))
    html = _write(ctx, f"snapshot-job-{job_id}.html", page.content())
    return [txt, html]
