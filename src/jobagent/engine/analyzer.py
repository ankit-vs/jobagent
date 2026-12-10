"""M2 analyzer: filters first (card data, free), then JD-based scoring (needs the description).

Pure decision logic lives in `decide_card` / `decide_full` so it is unit-testable without a browser
or network. `run_analysis` wires it to the database, an optional JD fetcher and an optional LLM.
Nothing here clicks, applies or touches LinkedIn state.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from .. import repo
from ..browser import selectors as sel
from ..config import Config
from ..llm.client import LLMClient, LLMError
from ..state_machine import JobState, transition_job
from . import jd_analysis
from .locations import LocationInfo, location_allowed, parse_location
from .scoring import ScoreResult, score_job
from .seniority import BELOW, MANAGER, SENIOR_UP, title_level, years_required
from .skills import SkillBook

log = logging.getLogger("jobagent.analyzer")

PASS, SKIP, ASK = "pass", "skip", "ask"


@dataclass(frozen=True)
class Outcome:
    kind: str  # pass | skip | ask
    reason: str = ""
    ask: str | None = None  # 'location' | 'seniority'


def decide_card(
    *, title: str, company: str, location: str, cfg: Config, approved: set[str]
) -> tuple[Outcome, LocationInfo]:
    """Filters that need only the card text. `selection: all` passes everything (D-22)."""
    info = parse_location(location)
    if cfg.selection == "all":
        return Outcome(PASS, "selection=all"), info
    low_company = (company or "").lower()
    for b in cfg.company_blacklist:
        if b.strip() and b.strip().lower() in low_company:
            return Outcome(SKIP, f"blacklisted company: {b}"), info
    low_title = (title or "").lower()
    for kw in cfg.filters.title_exclude_keywords:
        if kw.strip() and kw.strip().lower() in low_title:
            return Outcome(SKIP, f"excluded title keyword: {kw}"), info
    if not location_allowed(info, cfg.filters.locations_allowed) and "location" not in approved:
        why = info.note or f"{info.country or 'country'} is not in your list"
        return Outcome(ASK, f"location outside your list ({why}): {location!r}", "location"), info
    level = title_level(title)
    if level == BELOW:
        return Outcome(SKIP, "title is below the minimum seniority"), info
    if level == MANAGER and "seniority" not in approved:
        return Outcome(ASK, "management-track title: is this wanted?", "seniority"), info
    return Outcome(PASS, ""), info


def decide_seniority_from_jd(
    *, title: str, jd: str, llm_level: str | None, cfg: Config, approved: set[str]
) -> Outcome:
    """For titles without an explicit level: years in the JD, then the LLM, else ask."""
    if cfg.selection == "all" or title_level(title) in (SENIOR_UP, MANAGER):
        return Outcome(PASS)
    if "seniority" in approved:
        return Outcome(PASS, "seniority approved by user")
    years = years_required(jd)
    if years is not None and years >= 5:
        return Outcome(PASS, f"JD asks {years}+ years")
    if years is not None and years <= 3:
        return Outcome(SKIP, f"JD asks only {years} years: below Senior")
    if llm_level in ("senior", "lead", "staff", "principal"):
        return Outcome(PASS, f"LLM reads the role as {llm_level}")
    if llm_level in ("junior", "mid"):
        return Outcome(SKIP, f"LLM reads the role as {llm_level}: below Senior")
    return Outcome(ASK, "seniority unclear from title and description", "seniority")


_CLOSED_RE = re.compile("|".join(sel.CLOSED_TEXT), re.I)


def card_shows_closed(*texts: str) -> bool:
    """Some saved cards already say 'No longer accepting applications': no page load needed."""
    return any(t and _CLOSED_RE.search(t) for t in texts)


@dataclass
class Summary:
    examined: int = 0
    ready: int = 0
    low_score: int = 0
    skipped: int = 0
    awaiting: int = 0
    pending_jd: int = 0
    closed: int = 0
    jd_fetched: int = 0
    llm_calls: int = 0
    llm_cached: int = 0
    llm_failed: int = 0
    lines: list[str] = field(default_factory=list)


Fetcher = Callable[
    [sqlite3.Row], tuple[str, str, bool, bool]
]  # -> (text, jd_status, closed, applied)


def _move(conn: sqlite3.Connection, row_id: int, to: JobState, reason: str, run_id: str | None):
    transition_job(conn, row_id, to, reason, run_id)


_DONE = True  # a stage returns this when it has dealt with the job (move on to the next one)


class _JobRun:
    """One analysis pass. Each stage is a small method: True means 'this job is finished'."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        cfg: Config,
        book: SkillBook,
        *,
        run_id: str | None,
        dry_run: bool,
        out: Summary,
        client: LLMClient | None,
    ) -> None:
        self.conn, self.cfg, self.book = conn, cfg, book
        self.run_id, self.dry_run, self.out, self.client = run_id, dry_run, out, client
        self.llm_alive = client is not None
        self.fetched = 0

    # -- helpers ---------------------------------------------------------------------------
    def _move(self, row: sqlite3.Row, to: JobState, reason: str) -> None:
        if not self.dry_run:
            _move(self.conn, row["id"], to, reason, self.run_id)

    def _save(self, row: sqlite3.Row, info: LocationInfo, **kw) -> None:
        if not self.dry_run:
            repo.save_analysis(self.conn, row["id"], country=info.country,
                               work_mode=info.work_mode, **kw)  # fmt: skip

    def _skip(self, row: sqlite3.Row, tag: str, why: str, info: LocationInfo,
              seniority: str | None, detail: dict | None) -> bool:  # fmt: skip
        self.out.skipped += 1
        self.out.lines.append(f"  SKIP     {tag}: {why}")
        self._save(row, info, seniority=seniority, score=None, detail=detail)
        self._move(row, JobState.SKIPPED_FILTER, why)
        return _DONE

    def _ask(self, row: sqlite3.Row, tag: str, why: str, kind: str) -> bool:
        self.out.awaiting += 1
        self.out.lines.append(f"  ASK      {tag}: {why}")
        if not self.dry_run:
            repo.set_pending_decision(self.conn, row["id"], kind)
        self._move(row, JobState.AWAITING_DECISION, why)
        return _DONE

    # -- stages ----------------------------------------------------------------------------
    def card_stage(self, row, tag, approved, info_holder) -> bool:
        title, company, loc = row["title"] or "", row["company"] or "", row["location"] or ""
        card, info = decide_card(
            title=title, company=company, location=loc, cfg=self.cfg, approved=approved
        )
        info_holder.append(info)
        if card_shows_closed(loc, row["raw_text"] or ""):
            self.out.skipped += 1
            self.out.closed += 1
            self.out.lines.append(f"  CLOSED   {tag}: card says no longer accepting applications")
            self._move(row, JobState.SKIPPED_FILTER, "listing closed (card)")
            return _DONE
        if card.kind == SKIP:
            return self._skip(row, tag, card.reason, info, title_level(title), None)
        if card.kind == ASK:
            return self._ask(row, tag, card.reason, card.ask or "unknown")
        return False

    def description_stage(self, row, tag, fetch, fetch_limit) -> tuple[str, bool]:
        """Return (description, finished). An empty description with finished=True is 'later'."""
        jd = row["description"] or ""
        if jd or fetch is None or self.fetched >= fetch_limit:
            return jd, False
        text, status, closed, applied = fetch(row)
        if status == "not_fetched":  # budget exhausted: leave the job for a later run
            self.out.pending_jd += 1
            self.fetched = fetch_limit
            return "", True
        self.fetched += 1
        self.out.jd_fetched += 1
        if not self.dry_run:
            repo.save_description(self.conn, row["id"], text, status, self.run_id)
        if closed:
            self.out.closed += 1
            self.out.lines.append(f"  CLOSED   {tag}: listing no longer accepts applications")
            self._move(row, JobState.SKIPPED_FILTER, "listing closed")
            return "", True
        if applied:
            self.out.skipped += 1
            self.out.lines.append(f"  APPLIED  {tag}: LinkedIn shows it as already applied")
            self._move(row, JobState.ALREADY_APPLIED, "LinkedIn shows applied")
            return "", True
        return text, False

    def assess(self, row, title, company, jd):
        budget = self.cfg.llm.max_calls_per_run
        if not (self.llm_alive and self.client is not None):
            return None
        if self.out.llm_calls + self.out.llm_cached >= budget:
            return None
        try:
            assessment, cached = jd_analysis.assess(
                self.conn, self.client, title=title, company=company, jd=jd,
                skills=sorted(self.book.have), years=self.cfg.filters.experience_years,
                max_chars=self.cfg.llm.max_input_chars,
            )  # fmt: skip
        except LLMError as e:
            self.out.llm_failed += 1
            self.out.lines.append(f"  (LLM unavailable for {row['linkedin_job_id']}: {e})")
            if e.quota:
                self.llm_alive = False  # stop calling for this run; scores use rules only
            return None
        self.out.llm_cached += int(cached)
        self.out.llm_calls += int(not cached)
        return assessment

    def score_stage(self, row, tag, title, jd, info, assessment) -> None:
        cfg = self.cfg
        req_years = years_required(jd)
        if req_years is None and assessment:
            req_years = assessment.min_years_required
        result: ScoreResult = score_job(
            text=f"{title}\n{jd}", book=self.book, weights=cfg.scoring, required_years=req_years,
            my_years=cfg.filters.experience_years, work_mode=info.work_mode,
            mode_preference=list(cfg.filters.work_mode_preference),
            llm_fit=assessment.role_fit if assessment else None,
            title=title, preferences=cfg.preferences,
        )  # fmt: skip
        detail = result.to_dict()
        if assessment:
            detail["llm"] = assessment.model_dump()
        ok = cfg.selection == "all" or result.total >= cfg.min_score_to_apply
        self.out.ready += int(ok)
        self.out.low_score += int(not ok)
        forced = cfg.selection == "all" and result.total < cfg.min_score_to_apply
        self.out.lines.append(
            f"  {'READY   ' if ok else 'LOW     '} {tag}: score {result.total}"
            f"{' (selection=all)' if forced else ''}"
        )
        if self.dry_run:
            return
        self._save(row, info, seniority=assessment.seniority if assessment else title_level(title),
                   score=result.total, detail=detail)  # fmt: skip
        self._move(row, JobState.ANALYZED, f"scored {result.total}")
        if ok:
            self._move(row, JobState.READY, f"score {result.total} >= threshold")
        else:
            self._move(row, JobState.SKIPPED_LOW_SCORE,
                       f"score {result.total} < {cfg.min_score_to_apply}")  # fmt: skip

    def process(self, row, *, use_jd: bool, fetch: Fetcher | None, fetch_limit: int) -> None:
        title, company = row["title"] or "", row["company"] or ""
        tag = f"{row['linkedin_job_id']} {title[:38]}"
        approved = repo.approved_kinds(row)
        holder: list[LocationInfo] = []
        if self.card_stage(row, tag, approved, holder):
            return
        info = holder[0]
        if not use_jd:
            self.out.pending_jd += 1
            return
        jd, finished = self.description_stage(row, tag, fetch, fetch_limit)
        if finished:
            return
        if not jd:
            self.out.pending_jd += 1
            return
        assessment = self.assess(row, title, company, jd)
        sen = decide_seniority_from_jd(
            title=title, jd=jd, llm_level=assessment.seniority if assessment else None,
            cfg=self.cfg, approved=approved,
        )  # fmt: skip
        if sen.kind == SKIP:
            self._skip(row, tag, sen.reason, info, assessment.seniority if assessment else None,
                       {"seniority_reason": sen.reason})  # fmt: skip
            return
        if sen.kind == ASK:
            self._ask(row, tag, sen.reason, sen.ask or "seniority")
            return
        self.score_stage(row, tag, title, jd, info, assessment)


def run_analysis(
    conn: sqlite3.Connection,
    cfg: Config,
    book: SkillBook,
    *,
    run_id: str | None,
    limit: int = 500,
    use_jd: bool = True,
    fetch: Fetcher | None = None,
    fetch_limit: int = 0,
    client: LLMClient | None = None,
    dry_run: bool = False,
    summary: Summary | None = None,
) -> Summary:
    out = summary if summary is not None else Summary()
    job = _JobRun(conn, cfg, book, run_id=run_id, dry_run=dry_run, out=out, client=client)
    for row in repo.jobs_to_analyze(conn, limit):
        out.examined += 1
        job.process(row, use_jd=use_jd, fetch=fetch, fetch_limit=fetch_limit)
    return out


def rescore(
    conn: sqlite3.Connection,
    cfg: Config,
    book: SkillBook,
    *,
    run_id: str | None,
    client: LLMClient | None = None,
    dry_run: bool = False,
    summary: Summary | None = None,
) -> Summary:
    """Re-score finished jobs with the CURRENT preferences, weights and threshold.

    No LinkedIn page loads: stored descriptions only. A cached LLM assessment is reused; the
    model is called only for jobs that have none (and only if a client is given). Jobs move
    between READY and SKIPPED_LOW_SCORE when the new score crosses the threshold.
    """
    out = summary if summary is not None else Summary()
    rows = conn.execute(
        "SELECT * FROM jobs WHERE state IN ('READY','SKIPPED_LOW_SCORE') AND in_saved=1 "
        "AND jd_status='ok' AND COALESCE(description,'') != '' ORDER BY id"
    ).fetchall()
    for row in rows:
        out.examined += 1
        title, company = row["title"] or "", row["company"] or ""
        jd = row["description"]
        info = parse_location(row["location"] or "")
        assessment = None
        if client is not None:
            try:
                assessment, cached = jd_analysis.assess(
                    conn, client, title=title, company=company, jd=jd,
                    skills=sorted(book.have), years=cfg.filters.experience_years,
                    max_chars=cfg.llm.max_input_chars,
                )  # fmt: skip
                out.llm_cached += int(cached)
                out.llm_calls += int(not cached)
            except LLMError as e:
                out.llm_failed += 1
                if e.quota:
                    client = None
        req_years = years_required(jd)
        if req_years is None and assessment:
            req_years = assessment.min_years_required
        result = score_job(
            text=f"{title}\n{jd}", book=book, weights=cfg.scoring, required_years=req_years,
            my_years=cfg.filters.experience_years, work_mode=info.work_mode,
            mode_preference=list(cfg.filters.work_mode_preference),
            llm_fit=assessment.role_fit if assessment else None,
            title=title, preferences=cfg.preferences,
        )  # fmt: skip
        ok = cfg.selection == "all" or result.total >= cfg.min_score_to_apply
        was = row["state"]
        new = "READY" if ok else "SKIPPED_LOW_SCORE"
        out.ready += int(ok)
        out.low_score += int(not ok)
        old = row["score"]
        change = "" if was == new else f"  [{was} -> {new}]"
        out.lines.append(
            f"  {old if old is not None else '-':>3} -> {result.total:<3} "
            f"{row['linkedin_job_id']} {title[:40]}{change}"
        )
        if dry_run:
            continue
        detail = result.to_dict()
        if assessment:
            detail["llm"] = assessment.model_dump()
        repo.save_analysis(
            conn, row["id"], country=info.country, work_mode=info.work_mode,
            seniority=assessment.seniority if assessment else row["seniority"],
            score=result.total, detail=detail,
        )  # fmt: skip
        if was != new:
            _move(conn, row["id"], JobState(new), f"re-scored {result.total}", run_id)
    return out
