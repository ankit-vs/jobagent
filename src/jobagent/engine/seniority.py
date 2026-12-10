"""Seniority from a job title, and years of experience from a job description."""

from __future__ import annotations

import re

SENIOR_UP = "senior_up"  # senior / lead / staff / principal / architect
BELOW = "below"  # junior / intern / entry / mid-level: under the minimum
MANAGER = "manager"  # management track (manager, director, head, VP): ask the user
UNKNOWN = "unknown"  # no level in the title: judge from the description

_JUNIOR = re.compile(
    r"\b(intern(ship)?|trainee|junior|jr\.?|graduate|entry[- ]level|fresher|apprentice|"
    r"mid[- ]level)\b",
    re.I,
)
# "Software Engineer I/II" is a junior grade only when the title has no senior word.
_JUNIOR_GRADE = re.compile(r"\b(engineer|developer|scientist)\s+(i|ii|1|2)\b", re.I)
_MANAGER = re.compile(r"\b(manager|director|head of|vp|vice president|chief|cto|cio)\b", re.I)
_SENIOR = re.compile(
    r"\b(senior|sr\.?|lead|staff|principal|architect|distinguished|fellow)\b", re.I
)

_YEARS = re.compile(
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|to|–)?\s*(?:\d{1,2})?\s*\+?\s*(?:years?|yrs?)"
    r"(?:\s+of)?\s+(?:[a-z-]+\s+){0,3}?(?:experience|exp)\b",
    re.I,
)
_YEARS_MIN = re.compile(
    r"(?:minimum|at least|min\.?)\s+(?:of\s+)?(\d{1,2})\s*\+?\s*(?:years?|yrs?)", re.I
)


def title_level(title: str) -> str:
    t = title or ""
    if _JUNIOR.search(t):
        return BELOW
    if _JUNIOR_GRADE.search(t) and not _SENIOR.search(t):
        return BELOW
    if _SENIOR.search(t):
        # "Lead ... Manager" is still a manager role
        return MANAGER if _MANAGER.search(t) and not re.search(r"\blead\b", t, re.I) else SENIOR_UP
    if _MANAGER.search(t):
        return MANAGER
    return UNKNOWN


def years_required(text: str) -> int | None:
    """Largest 'N years of experience' style requirement (overall experience is usually the largest
    number mentioned). None if the text states none."""
    found = [int(m.group(1)) for m in _YEARS.finditer(text or "")]
    found += [int(m.group(1)) for m in _YEARS_MIN.finditer(text or "")]
    found = [n for n in found if 0 < n <= 25]
    return max(found) if found else None
