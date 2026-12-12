"""Add a job from a link: a LinkedIn job page or an employer application page (v0.9.3).

A LinkedIn link (`linkedin.com/jobs/view/<id>` or `...currentJobId=<id>`) becomes a normal
DISCOVERED job (same id as the Saved scan, so no duplicate later). An employer link becomes a READY
job with a synthetic id `ext-<hash>` (no LinkedIn page exists for it): it is applied to directly,
without touching LinkedIn.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from . import db, repo
from .browser.form_snapshot import employer_host_ok
from .engine.detect import detect_ats_source
from .state_machine import JobState, transition_job

EXT_PREFIX = "ext-"
_LI_VIEW = re.compile(r"/jobs/view/(?:[^/?#]*-)?(\d{6,})")
_TRACKING = re.compile(r"^(utm_|fbclid$|gclid$|ref$|source$|src$)", re.I)


@dataclass(frozen=True)
class JobLink:
    kind: str  # "linkedin" | "employer"
    job_id: str  # LinkedIn id, or ext-<hash>
    url: str  # cleaned URL


def clean_employer_url(url: str) -> str:
    p = urlparse(url.strip())
    qs = [(k, v) for k, vs in parse_qs(p.query, keep_blank_values=True).items() for v in vs
          if not _TRACKING.match(k)]  # fmt: skip
    query = "&".join(f"{k}={v}" for k, v in qs)
    return p._replace(fragment="", query=query).geturl().rstrip("/") or url


def parse_link(raw: str) -> JobLink | None:
    """None if this is not a usable http(s) link."""
    url = raw.strip().strip("<>\"'")
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    if (p.hostname or "").endswith("linkedin.com"):
        m = _LI_VIEW.search(p.path)
        cur = parse_qs(p.query).get("currentJobId", [""])[0]
        jid = m.group(1) if m else (cur if cur.isdigit() else "")
        if not jid:
            return None
        return JobLink("linkedin", jid, f"https://www.linkedin.com/jobs/view/{jid}/")
    if not employer_host_ok(url):
        return None
    cleaned = clean_employer_url(url)
    key = cleaned.split("?")[0].lower()
    return JobLink("employer", EXT_PREFIX + hashlib.sha1(key.encode()).hexdigest()[:12], cleaned)


def _placeholder_names(url: str) -> tuple[str, str]:
    """(title, company) guessed from a board URL like .../<company>/jobs/<id>."""
    parts = [x for x in urlparse(url).path.split("/") if x]
    company = parts[0] if parts and parts[0] not in ("jobs", "job", "careers") else ""
    ident = parts[-1] if parts else ""
    return (f"Job {ident}".strip(), company or (urlparse(url).hostname or ""))


def add_link(
    conn: sqlite3.Connection, link: JobLink, run_id: str | None = None
) -> tuple[int, bool]:
    """Returns (jobs.id, created). Re-adding the same link changes nothing."""
    row = conn.execute("SELECT id FROM jobs WHERE linkedin_job_id=?", (link.job_id,)).fetchone()
    if row is None and link.kind == "employer":
        row = conn.execute("SELECT id FROM jobs WHERE employer_url=?", (link.url,)).fetchone()
    if row is not None:
        return int(row["id"]), False
    if link.kind == "linkedin":
        jid = db.add_job(conn, link.job_id, linkedin_url=link.url, apply_type=repo.APPLY_UNKNOWN)
        return jid, True
    ats, _src = detect_ats_source(link.url)
    title, company = _placeholder_names(link.url)
    jid = db.add_job(
        conn, link.job_id, title=title, company=company, employer_url=link.url,
        apply_type="external", ats=ats,
    )  # fmt: skip
    for state in (JobState.ANALYZED, JobState.READY):
        transition_job(conn, jid, state, "added by link: you chose this job", run_id)
    return jid, True
