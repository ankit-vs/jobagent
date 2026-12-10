"""ATS detection from an employer apply URL (URL patterns only; DOM fingerprints in M3)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import parse_qs, unquote, urlparse

# The five platforms the agent will eventually support (spec section 10).
SUPPORTED_ATS = ("greenhouse", "lever", "ashby", "workday", "smartrecruiters")
UNKNOWN = "unknown"

# (name, host regex). Order matters only for readability; first match wins.
_HOST_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("greenhouse", re.compile(r"(^|\.)greenhouse\.io$")),
    ("lever", re.compile(r"(^|\.)lever\.co$")),
    ("ashby", re.compile(r"(^|\.)ashbyhq\.com$")),
    ("workday", re.compile(r"(^|\.)(myworkdayjobs|myworkdaysite|workday)\.com$")),
    ("smartrecruiters", re.compile(r"(^|\.)smartrecruiters\.com$")),
    # recognised for statistics only (which ATSs do the saved jobs use?); no handler planned
    ("icims", re.compile(r"(^|\.)icims\.com$")),
    ("taleo", re.compile(r"(^|\.)taleo\.net$")),
    (
        "successfactors",
        re.compile(r"(^|\.)(successfactors\.(com|eu)|sapsf\.(com|eu)|jobs2web\.com)$"),
    ),
    ("bamboohr", re.compile(r"(^|\.)bamboohr\.com$")),
    ("workable", re.compile(r"(^|\.)workable\.com$")),
    ("jobvite", re.compile(r"(^|\.)jobvite\.com$")),
    ("recruitee", re.compile(r"(^|\.)recruitee\.com$")),
    ("teamtailor", re.compile(r"(^|\.)teamtailor\.com$")),
    ("breezy", re.compile(r"(^|\.)breezy\.hr$")),
    ("personio", re.compile(r"(^|\.)personio\.(de|com)$")),
    ("oraclecloud", re.compile(r"(^|\.)oraclecloud\.com$")),
    ("jobadder", re.compile(r"(^|\.)jobadder\.com$")),
    ("brassring", re.compile(r"(^|\.)brassring\.com$")),
    ("avature", re.compile(r"(^|\.)avature\.net$")),
    ("phenom", re.compile(r"(^|\.)(phenompeople\.com|phenom\.com)$")),
    ("eightfold", re.compile(r"(^|\.)eightfold\.ai$")),
    ("dayforce", re.compile(r"(^|\.)dayforce(hcm|hiring)?\.com$")),
    ("adp", re.compile(r"(^|\.)adp\.com$")),
    ("ukg", re.compile(r"(^|\.)(ultipro|ukg)\.(com|net)$")),
    ("cornerstone", re.compile(r"(^|\.)csod\.com$")),
    ("jazzhr", re.compile(r"(^|\.)(applytojob\.com|jazz\.co)$")),
    ("pinpoint", re.compile(r"(^|\.)pinpointhq\.com$")),
    ("comeet", re.compile(r"(^|\.)comeet\.(co|com)$")),
    ("rippling", re.compile(r"(^|\.)rippling\.com$")),
    ("gem", re.compile(r"(^|\.)gem\.com$")),
    ("freshteam", re.compile(r"(^|\.)freshteam\.com$")),
    ("zohorecruit", re.compile(r"(^|\.)zohorecruit\.(com|in|eu)$")),
    ("paylocity", re.compile(r"(^|\.)paylocity\.com$")),
    ("radancy", re.compile(r"(^|\.)(radancy\.net|talentbrew\.com|tmpwebeng\.com)$")),
    ("linkedin", re.compile(r"(^|\.)linkedin\.com$")),  # still on LinkedIn (not an employer site)
]

# Custom careers domains that embed a known ATS usually carry its job-id query parameter.
_QUERY_HINTS: list[tuple[str, str]] = [
    ("gh_jid", "greenhouse"),
    ("ashby_jid", "ashby"),
    ("lever-source", "lever"),
    ("lever-origin", "lever"),
]


def detect_ats_source(url: str) -> tuple[str, str]:
    """(ats, source). source: 'host' (known ATS domain), 'query' (job-id parameter) or 'unknown'."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return UNKNOWN, "unknown"
    host = (parsed.hostname or "").lower()
    for name, pattern in _HOST_RULES:
        if host and pattern.search(host):
            return name, "host"
    query = parse_qs(parsed.query)
    for key, name in _QUERY_HINTS:
        if key in query:
            return name, "query"
    return UNKNOWN, "unknown"


def detect_ats(url: str) -> str:
    """Return a lower-case ATS name or 'unknown'."""
    return detect_ats_source(url)[0]


def embedded_ats(hosts: Iterable[str]) -> str | None:
    """A custom careers domain often embeds a known ATS (iframe or script from its domain).

    `hosts` are hostnames only. Supported ATSs win over statistics-only names; LinkedIn is ignored.
    """
    found: list[str] = []
    for h in hosts:
        name = detect_ats("https://" + h.strip().lower() + "/")
        if name not in (UNKNOWN, "linkedin") and name not in found:
            found.append(name)
    for name in found:
        if is_supported(name):
            return name
    return found[0] if found else None


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


_ID_SEGMENT = re.compile(r"\d|^[0-9a-f]{8}-[0-9a-f]{4}-|^[A-Za-z0-9_-]{20,}$")


def path_shape(url: str) -> str:
    """URL path with job-specific segments replaced by '*'.

    '/job/Bangalore-Lead/1455064833/' -> '/job/*/*'.

    Segments containing a digit, uuids and long tokens become '*'. No query string, no ids kept.
    """
    try:
        path = urlparse(url).path
    except ValueError:
        return ""
    parts = [seg for seg in path.split("/") if seg]
    out = []
    for seg in parts[:6]:
        out.append("*" if _ID_SEGMENT.search(seg) or len(seg) > 24 else seg.lower())
    return "/" + "/".join(out)


def is_supported(ats: str) -> bool:
    return ats in SUPPORTED_ATS


def extract_redirect_target(url: str) -> str | None:
    """LinkedIn sometimes routes through linkedin.com/safety/go/?url=<encoded employer URL>.

    Returns the decoded target if `url` is such a redirect, else None.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host.endswith("linkedin.com"):
        return None
    if "/safety/go" not in parsed.path and "/redir/redirect" not in parsed.path:
        return None
    values = parse_qs(parsed.query).get("url")
    if not values:
        return None
    target = unquote(values[0])
    return target if target.startswith(("http://", "https://")) else None


def strip_query(url: str) -> str:
    """For logging: never log query strings (they may hold tokens)."""
    return url.split("?", 1)[0].split("#", 1)[0]
