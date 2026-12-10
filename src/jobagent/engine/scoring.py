"""Deterministic score for a job: skills coverage, seniority fit, domain overlap, work mode.

The LLM's `role_fit` (0-100) is blended in only when available. Everything is stored with the
rationale so the ranking can be explained and reproduced.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..config import PreferencesConfig, ScoringConfig
from .skills import SkillBook

_PREFERRED_SPLIT = re.compile(
    r"\n\s*(?:#+\s*)?(?:preferred|nice[- ]to[- ]have|bonus|good to have|plus|desirable|"
    r"what (?:would|will) (?:make|set) you stand out)[^\n]{0,40}\n",
    re.I,
)


@dataclass
class ScoreResult:
    total: int
    parts: dict[str, int | None]
    matched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    jd_skills: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "total": self.total, "parts": self.parts, "matched": self.matched,
            "missing": self.missing, "jd_skills": self.jd_skills, "notes": self.notes,
        }  # fmt: skip


def required_skill_coverage(text: str, book: SkillBook) -> tuple[int | None, list[str], list[str]]:
    """Share of the JD's known skills that the user has ('preferred' ones count half).

    Returns (score, matched, missing); score is None when the JD names fewer than 3 known skills.
    """
    m = _PREFERRED_SPLIT.search(text)
    main, pref = (text[: m.start()], text[m.end() :]) if m else (text, "")
    req = book.find(main)
    nice = book.find(pref) - req
    if len(req | nice) < 3:
        return None, sorted((req | nice) & book.have), sorted((req | nice) - book.have)
    weight = {s: 1.0 for s in req} | {s: 0.5 for s in nice}
    got = sum(w for s, w in weight.items() if s in book.have)
    score = round(100 * got / sum(weight.values()))
    return score, sorted(set(weight) & book.have), sorted(set(weight) - book.have)


def seniority_fit(required_years: int | None, my_years: float) -> int | None:
    if required_years is None:
        return None
    if required_years <= my_years:
        return 100 if required_years >= 4 else 80
    return max(20, round(100 - 15 * (required_years - my_years)))


def domain_overlap(text: str, book: SkillBook) -> int:
    found = book.find(text) & book.core
    return min(100, 25 * len(found))


def work_mode_score(mode: str | None, preference: list[str]) -> int:
    if mode is None:
        return 60
    if mode not in preference:
        return 50
    return {0: 100, 1: 75}.get(preference.index(mode), 45)


def _kw_regex(words: list[str]) -> re.Pattern[str] | None:
    ws = sorted({w.strip().lower() for w in words if w.strip()}, key=len, reverse=True)
    if not ws:
        return None
    alt = "|".join(re.escape(w) for w in ws)
    return re.compile(rf"(?<![a-z0-9])(?:{alt})(?:s)?(?![a-z0-9])", re.I)


def focus_score(title: str, text: str, prefs: PreferencesConfig) -> tuple[int | None, list[str]]:
    """0-100 for how much the job is about your focus topics (agentic AI, GenAI, ...).

    Title: primary hit 45, secondary hit 25 (max 50 together). Description: each distinct primary
    keyword 10 (max 40), each distinct secondary 4 (max 20). None when no focus is configured.
    """
    prim, sec = _kw_regex(prefs.primary_focus), _kw_regex(prefs.secondary_focus)
    if prim is None and sec is None:
        return None, []
    low_title, low_text = (title or "").lower(), (text or "").lower()
    pt = {m.group(0) for m in prim.finditer(low_title)} if prim else set()
    st = {m.group(0) for m in sec.finditer(low_title)} if sec else set()
    pj = {m.group(0) for m in prim.finditer(low_text)} if prim else set()
    sj = {m.group(0) for m in sec.finditer(low_text)} if sec else set()
    pts = min(50, (45 if pt else 0) + (25 if st else 0))
    pts += min(40, 10 * len(pj)) + min(20, 4 * len(sj))
    hits = sorted(pt | pj) + sorted((st | sj) - (pt | pj))
    return min(100, pts), hits


def combine(parts: dict[str, int | None], weights: ScoringConfig) -> int:
    w = {
        "required_skills": weights.required_skills, "seniority_fit": weights.seniority_fit,
        "domain_overlap": weights.domain_overlap, "work_mode": weights.work_mode,
        "llm_fit": weights.llm_fit, "focus": weights.focus,
    }  # fmt: skip
    usable = {k: v for k, v in parts.items() if v is not None and w.get(k, 0) > 0}
    total_w = sum(w[k] for k in usable)
    if not usable or total_w <= 0:
        return 0
    return round(sum(w[k] * v for k, v in usable.items()) / total_w)


def score_job(
    *,
    text: str,
    book: SkillBook,
    weights: ScoringConfig,
    required_years: int | None,
    my_years: float,
    work_mode: str | None,
    mode_preference: list[str],
    llm_fit: int | None,
    title: str = "",
    preferences: PreferencesConfig | None = None,
) -> ScoreResult:
    req, matched, missing = required_skill_coverage(text, book)
    focus, focus_hits = focus_score(title, text, preferences) if preferences else (None, [])
    parts: dict[str, int | None] = {
        "required_skills": req,
        "seniority_fit": seniority_fit(required_years, my_years),
        "domain_overlap": domain_overlap(text, book),
        "work_mode": work_mode_score(work_mode, mode_preference),
        "llm_fit": llm_fit,
        "focus": focus,
    }
    notes = []
    if focus is not None:
        notes.append(f"focus {focus}: {', '.join(focus_hits[:8]) or 'no focus topic found'}")
    if req is None:
        notes.append("JD names fewer than 3 known skills: skills coverage not scored")
    if required_years is not None:
        notes.append(f"JD asks up to {required_years} years; you have {my_years}")
    if llm_fit is None:
        notes.append("no LLM assessment: its weight was redistributed")
    total = combine(parts, weights)
    if parts["domain_overlap"] == 0 and total > 45:
        total = 45  # none of your core skills appear: unscored parts must not make it pass
        notes.append("no core skill of yours appears in the JD: score capped at 45")
    return ScoreResult(
        total=total, parts=parts, matched=matched, missing=missing,
        jd_skills=sorted(book.find(text)), notes=notes,
    )  # fmt: skip
