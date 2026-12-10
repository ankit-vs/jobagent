import pytest

from jobagent import db
from jobagent.state_machine import (
    ALLOWED,
    InvalidTransition,
    JobState,
    can_transition,
    transition_job,
)

S = JobState


def test_every_state_has_an_entry():
    assert set(ALLOWED) == set(JobState)


def test_linkedin_updated_only_reachable_from_verified():
    preds = {s for s, nxt in ALLOWED.items() if S.LINKEDIN_UPDATED in nxt}
    assert preds == {S.VERIFIED}


def test_verified_only_reachable_from_submitted():
    preds = {s for s, nxt in ALLOWED.items() if S.VERIFIED in nxt}
    assert preds == {S.SUBMITTED}


def test_submitted_unverified_is_terminal_never_auto_retried():
    assert ALLOWED[S.SUBMITTED_UNVERIFIED] == frozenset()
    assert not can_transition(S.SUBMITTED_UNVERIFIED, S.READY)
    assert not can_transition(S.SUBMITTED_UNVERIFIED, S.IN_PROGRESS)


def test_cannot_submit_without_going_through_in_progress():
    assert not can_transition(S.READY, S.SUBMITTED)
    assert not can_transition(S.DISCOVERED, S.SUBMITTED)


def test_happy_path_is_valid():
    path = [
        S.DISCOVERED, S.ANALYZED, S.READY, S.IN_PROGRESS, S.AWAITING_APPROVAL,
        S.SUBMITTED, S.VERIFIED, S.LINKEDIN_UPDATED,
    ]  # fmt: skip
    for a, b in zip(path, path[1:], strict=False):
        assert can_transition(a, b), (a, b)


def test_transition_writes_state_and_event(conn):
    jid = db.add_job(conn, "123", title="t", company="c")
    transition_job(conn, jid, S.ANALYZED, "scored 80")
    row = conn.execute("SELECT state, state_reason FROM jobs WHERE id=?", (jid,)).fetchone()
    assert (row["state"], row["state_reason"]) == ("ANALYZED", "scored 80")
    evs = conn.execute("SELECT from_state,to_state,reason FROM events ORDER BY id").fetchall()
    assert [(e["from_state"], e["to_state"]) for e in evs] == [
        (None, "DISCOVERED"),
        ("DISCOVERED", "ANALYZED"),
    ]


def test_invalid_transition_raises_and_changes_nothing(conn):
    jid = db.add_job(conn, "456")
    with pytest.raises(InvalidTransition):
        transition_job(conn, jid, S.LINKEDIN_UPDATED, "nope")
    assert (
        conn.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()["state"]
        == "DISCOVERED"
    )
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1  # only the creation event


def test_reason_required_and_unknown_job(conn):
    jid = db.add_job(conn, "789")
    with pytest.raises(ValueError):
        transition_job(conn, jid, S.ANALYZED, "  ")
    with pytest.raises(LookupError):
        transition_job(conn, 9999, S.ANALYZED, "x")


def test_duplicate_linkedin_job_id_rejected(conn):
    import sqlite3

    db.add_job(conn, "dup")
    with pytest.raises(sqlite3.IntegrityError):
        db.add_job(conn, "dup")
