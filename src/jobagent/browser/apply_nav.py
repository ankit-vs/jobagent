"""Open a saved job's LinkedIn page and (optionally) click external Apply to learn the employer URL.

Nothing is ever submitted or typed. Easy Apply is detected and never clicked (D-04).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from ..engine.detect import (
    UNKNOWN,
    detect_ats_source,
    embedded_ats,
    extract_redirect_target,
    host_of,
    path_shape,
    strip_query,
)
from ..logging_setup import log_event
from ..runctx import RunContext
from . import selectors as sel
from .budget import PageBudget
from .common import dismiss_did_you_apply, ensure_logged_in
from .form_snapshot import wait_rendered
from .job_page import JobPageFacts, read_job_page
from .pacing import Pacer

log = logging.getLogger("jobagent.apply_nav")

# statuses
RESOLVED = "resolved"
DRY_RUN_EXTERNAL = "dry_run_external"
EASY_APPLY = "easy_apply"
ALREADY_APPLIED = "already_applied"
CLOSED = "closed"
NO_APPLY_BUTTON = "no_apply_button"
NO_NAVIGATION = "no_navigation"
FAILURE_STATUSES = {NO_APPLY_BUTTON, NO_NAVIGATION}


@dataclass(frozen=True)
class Resolution:
    status: str
    apply_type: str | None = None
    employer_url: str | None = None
    ats: str | None = None
    detail: str = ""
    ats_source: str = "unknown"
    site: dict[str, Any] | None = None  # observed metadata of the employer page (no page content)
    facts: JobPageFacts | None = None  # description / closed / applied read from the job page


# Observation only, on the employer tab that is already open: counts and hostnames, never page text,
# form values, query strings or personal data. Helps decide how a site could be automated later.
OBSERVE_JS = r"""
() => {
  const hostOf = (v) => {
    try { return new URL(v, location.href).hostname.toLowerCase(); } catch (e) { return ''; }
  };
  const hosts = (sel, attr) => Array.from(new Set(
    Array.from(document.querySelectorAll(sel))
      .map(e => hostOf(e.getAttribute(attr))).filter(Boolean)));
  const text = ((document.body && document.body.innerText) || '').slice(0, 6000).toLowerCase();
  return {
    forms: document.forms.length,
    inputs: document.querySelectorAll('input:not([type=hidden]), textarea, select').length,
    file_inputs: document.querySelectorAll('input[type=file]').length,
    password_inputs: document.querySelectorAll('input[type=password]').length,
    iframe_hosts: hosts('iframe[src]', 'src').slice(0, 12),
    script_hosts: hosts('script[src]', 'src'),
    generator: ((document.querySelector('meta[name=generator]') || {}).content || '').slice(0, 60),
    captcha: !!document.querySelector(
      'iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], ' +
      '.g-recaptcha, .h-captcha'),
    login_hint: /(sign in|log in|create (an )?account|register)/.test(text),
    apply_hint: /(apply now|apply for this|submit application|start application|apply)/.test(text),
  };
}
"""


def observe_employer_page(page: Any, final_url: str) -> tuple[dict[str, Any], str | None]:
    """Return (site metadata, embedded ATS name or None). Never raises."""
    wait_rendered(page, timeout_s=6.0)  # single-page apps render after load
    try:
        raw = page.evaluate(OBSERVE_JS)
    except Exception:  # noqa: BLE001 - page may still be navigating or closed; metadata is optional
        raw = {}
    embedded = embedded_ats([*raw.get("iframe_hosts", []), *raw.get("script_hosts", [])])
    keep = {k: raw[k] for k in raw if k != "script_hosts"}
    keep["host"] = host_of(final_url)
    keep["path_shape"] = path_shape(final_url)
    if embedded:
        keep["embedded_ats"] = embedded
    return keep, embedded


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _is_employer_url(url: str, host_suffix: str = "linkedin.com") -> bool:
    host = _host(url)
    return bool(host) and not host.endswith(host_suffix) and not url.startswith("about:")


def find_apply_control(page: Any) -> tuple[Any, str, str] | None:
    """First visible Apply control in DOM order. Returns (locator, kind, label) where kind is
    'easy' or 'external'."""
    pattern = re.compile(sel.APPLY_BUTTON_NAME, re.I)
    groups = [
        page.get_by_role("button", name=pattern),
        page.get_by_role("link", name=pattern),
        page.locator(sel.APPLY_CSS),
    ]
    for group in groups:
        try:
            n = group.count()
        except Exception:  # noqa: BLE001
            continue
        for i in range(min(n, 6)):
            item = group.nth(i)
            try:
                if not item.is_visible():
                    continue
                label = (item.get_attribute("aria-label") or item.inner_text() or "").strip()
            except Exception:  # noqa: BLE001
                continue
            if not pattern.search(label):
                continue
            kind = "easy" if re.search(r"easy apply", label, re.I) else "external"
            return item, kind, re.sub(r"\s+", " ", label)[:120]
    return None


def _wait_for_employer_url(new_page: Any, timeout_s: float = 20.0) -> str | None:
    waited = 0.0
    while waited < timeout_s:
        url = new_page.url
        target = extract_redirect_target(url)
        if target:
            return target
        if _is_employer_url(url):
            return url
        new_page.wait_for_timeout(500)
        waited += 0.5
    return None


def resolve_apply(
    context: Any,
    page: Any,
    job_id: str,
    budget: PageBudget,
    ctx: RunContext,
    *,
    click: bool,
    pacer: Pacer | None = None,
    job_url: str | None = None,
    host_suffix: str = "linkedin.com",
) -> Resolution:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    pacer = pacer or Pacer.default()
    budget.spend(f"job-{job_id}")
    pacer.goto(page, job_url or sel.LINKEDIN_JOB_URL.format(job_id=job_id))
    ensure_logged_in(page, sel.TRACKER_OK_PATH_PREFIXES, host_suffix)
    dismiss_did_you_apply(page)
    ctx.screenshot(page, f"job-{job_id}")

    facts = read_job_page(page)  # whole page: closed/applied wording can sit past 4000 chars
    if facts.closed:
        return Resolution(CLOSED, detail="job no longer accepting applications", facts=facts)
    if facts.applied:
        return Resolution(
            ALREADY_APPLIED, detail="LinkedIn shows this job as already applied", facts=facts
        )

    found = find_apply_control(page)
    if found is None:
        return Resolution(
            NO_APPLY_BUTTON, detail="no Apply button found on the job page", facts=facts
        )
    control, kind, label = found
    log_event(log, "apply_control_found", job_id=job_id, kind=kind, label=label)
    if kind == "easy":
        return Resolution(EASY_APPLY, apply_type="easy_apply", detail=label, facts=facts)
    if not click:
        return Resolution(
            DRY_RUN_EXTERNAL, apply_type="external", detail=f"would click: {label}", facts=facts
        )

    ctx.check_stop()
    new_page = None
    try:
        with context.expect_page(timeout=12_000) as info:
            control.click()
        new_page = info.value
    except PlaywrightTimeout:
        new_page = None

    employer_url: str | None = None
    site: dict[str, Any] = {}
    embedded: str | None = None
    if new_page is not None:
        employer_url = _wait_for_employer_url(new_page)
        site, embedded = (
            observe_employer_page(new_page, employer_url) if employer_url else ({}, None)
        )
        ctx.screenshot(new_page, f"employer-{job_id}")
        try:
            new_page.close()
        except Exception:  # noqa: BLE001
            pass
    else:  # maybe LinkedIn navigated this tab instead of opening a new one
        page.wait_for_timeout(3000)
        url = extract_redirect_target(page.url) or page.url
        if _is_employer_url(url, host_suffix):
            employer_url = url
            site, embedded = observe_employer_page(page, url)
            ctx.screenshot(page, f"employer-{job_id}")
            try:
                page.go_back(wait_until="domcontentloaded", timeout=20_000)
            except Exception:  # noqa: BLE001
                pass
        else:
            ctx.screenshot(page, f"after-click-{job_id}")

    if not employer_url:
        return Resolution(
            NO_NAVIGATION,
            apply_type="external",
            detail="clicked Apply but no employer page was reached (see screenshot)",
            facts=facts,
        )
    ats, source = detect_ats_source(employer_url)
    if ats == UNKNOWN and embedded:  # custom careers domain that embeds a known ATS
        ats, source = embedded, "embedded"
    log_event(
        log, "employer_url_resolved", job_id=job_id, url=strip_query(employer_url), ats=ats,
        source=source,
    )  # fmt: skip
    return Resolution(
        RESOLVED, apply_type="external", employer_url=employer_url, ats=ats, ats_source=source,
        site=site or None, facts=facts,
    )  # fmt: skip
