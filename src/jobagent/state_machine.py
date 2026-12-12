"""Job state machine: validated transitions, every one logged in the events table."""

from __future__ import annotations

import sqlite3
from enum import StrEnum

from .db import tx, utcnow_iso


class JobState(StrEnum):
    DISCOVERED = "DISCOVERED"
    AWAITING_DECISION = "AWAITING_DECISION"
    ANALYZED = "ANALYZED"
    READY = "READY"
    IN_PROGRESS = "IN_PROGRESS"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    PENDING_INFORMATION = "PENDING_INFORMATION"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    SUBMITTED = "SUBMITTED"
    SUBMITTED_UNVERIFIED = "SUBMITTED_UNVERIFIED"
    VERIFIED = "VERIFIED"
    LINKEDIN_UPDATED = "LINKEDIN_UPDATED"
    SKIPPED_LOW_SCORE = "SKIPPED_LOW_SCORE"
    SKIPPED_FILTER = "SKIPPED_FILTER"
    SKIPPED_EASY_APPLY = "SKIPPED_EASY_APPLY"
    ALREADY_APPLIED = "ALREADY_APPLIED"


S = JobState

ALLOWED: dict[JobState, frozenset[JobState]] = {
    # DISCOVERED may skip straight to SKIPPED_*/ALREADY_APPLIED (known at collect time).
    S.DISCOVERED: frozenset(
        {
            S.ANALYZED,
            S.AWAITING_DECISION,
            S.SKIPPED_EASY_APPLY,
            S.SKIPPED_FILTER,
            S.ALREADY_APPLIED,
        }
    ),
    # D-21: out-of-list location / unclear seniority wait for the user (`agent review`);
    # approve => back to DISCOVERED so analysis continues, reject => SKIPPED_FILTER
    S.AWAITING_DECISION: frozenset({S.DISCOVERED, S.SKIPPED_FILTER}),
    S.ANALYZED: frozenset(
        {S.READY, S.SKIPPED_LOW_SCORE, S.SKIPPED_FILTER, S.SKIPPED_EASY_APPLY, S.ALREADY_APPLIED}
    ),
    # READY -> SKIPPED_LOW_SCORE only via `agent analyze --rescore` (preferences changed)
    S.READY: frozenset({S.IN_PROGRESS, S.ALREADY_APPLIED, S.SKIPPED_LOW_SCORE}),
    # user may override a low score per job (spec risk table)
    S.SKIPPED_LOW_SCORE: frozenset({S.READY}),
    S.SKIPPED_FILTER: frozenset(),
    S.SKIPPED_EASY_APPLY: frozenset(),
    S.ALREADY_APPLIED: frozenset(),
    S.IN_PROGRESS: frozenset(
        {
            S.AWAITING_APPROVAL,
            S.SUBMITTED,
            S.PENDING_INFORMATION,
            S.BLOCKED,
            S.FAILED,
            S.ALREADY_APPLIED,
            S.SKIPPED_FILTER,  # the job turned out to be closed (D-25)
        }
    ),
    S.AWAITING_APPROVAL: frozenset({S.SUBMITTED, S.PENDING_INFORMATION, S.BLOCKED, S.FAILED}),
    S.PENDING_INFORMATION: frozenset({S.IN_PROGRESS, S.BLOCKED, S.FAILED}),
    S.BLOCKED: frozenset({S.IN_PROGRESS, S.READY, S.FAILED, S.SKIPPED_FILTER}),
    S.FAILED: frozenset({S.READY}),  # retry (attempt cap enforced from M5)
    S.SUBMITTED: frozenset({S.VERIFIED, S.SUBMITTED_UNVERIFIED}),
    # never retried automatically; human resolution path arrives with the review queue (M4)
    S.SUBMITTED_UNVERIFIED: frozenset(),
    S.VERIFIED: frozenset({S.LINKEDIN_UPDATED}),
    S.LINKEDIN_UPDATED: frozenset(),
}


class InvalidTransition(Exception):
    pass


def can_transition(src: JobState, dst: JobState) -> bool:
    return dst in ALLOWED[src]


def validate_transition(src: JobState, dst: JobState) -> None:
    if not can_transition(src, dst):
        raise InvalidTransition(f"{src.value} -> {dst.value} is not allowed")


def transition_job(
    conn: sqlite3.Connection,
    job_id: int,
    to_state: JobState,
    reason: str,
    run_id: str | None = None,
) -> None:
    """Validate and apply a transition atomically, writing an event row."""
    if not reason.strip():
        raise ValueError("a transition reason is required")
    with tx(conn):
        row = conn.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise LookupError(f"job {job_id} not found")
        current = JobState(row["state"])
        validate_transition(current, to_state)
        now = utcnow_iso()
        conn.execute(
            "UPDATE jobs SET state=?, state_reason=?, updated_at=? WHERE id=?",
            (to_state.value, reason, now, job_id),
        )
        conn.execute(
            "INSERT INTO events(job_id, run_id, from_state, to_state, reason, ts) "
            "VALUES (?,?,?,?,?,?)",
            (job_id, run_id, current.value, to_state.value, reason, now),
        )
