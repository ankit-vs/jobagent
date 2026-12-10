"""Job persistence for M1: idempotent upsert of Saved Jobs and apply-resolution results."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from .db import tx, utcnow_iso
from .state_machine import InvalidTransition, JobState, can_transition, transition_job

APPLY_UNKNOWN = "unknown"
APPLY_EASY = "easy_apply"
APPLY_EXTERNAL = "external"


@dataclass(frozen=True)
class SavedJob:
    linkedin_job_id: str
    title: str
    company: str
    location: str
    linkedin_url: str
    easy_apply: bool = False
    raw_text: str = ""


def _maybe_skip_easy_apply(
    conn: sqlite3.Connection, job_id: int, state: str, skip: bool, run_id: str | None
) -> bool:
    if skip and can_transition(JobState(state), JobState.SKIPPED_EASY_APPLY):
        transition_job(
            conn, job_id, JobState.SKIPPED_EASY_APPLY, "Easy Apply job (skipped, D-04)", run_id
        )
        return True
    return False


def upsert_saved_job(
    conn: sqlite3.Connection, job: SavedJob, run_id: str | None, skip_easy_apply: bool = True
) -> str:
    """Insert or refresh one Saved job. Returns 'inserted' or 'updated'. Never changes state
    except to skip a newly seen Easy Apply job."""
    now = utcnow_iso()
    apply_type = APPLY_EASY if job.easy_apply else APPLY_UNKNOWN
    with tx(conn):
        row = conn.execute(
            "SELECT id, state, apply_type FROM jobs WHERE linkedin_job_id=?",
            (job.linkedin_job_id,),
        ).fetchone()
        if row is None:
            cur = conn.execute(
                "INSERT INTO jobs(linkedin_job_id, title, company, location, linkedin_url, "
                "apply_type, state, first_seen_at, last_seen_at, created_at, updated_at, "
                "in_saved, raw_text, last_run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
                (
                    job.linkedin_job_id, job.title, job.company, job.location, job.linkedin_url,
                    apply_type, JobState.DISCOVERED.value, now, now, now, now, job.raw_text,
                    run_id,
                ),
            )  # fmt: skip
            job_id = int(cur.lastrowid or 0)
            conn.execute(
                "INSERT INTO events(job_id, run_id, from_state, to_state, reason, ts) "
                "VALUES (?, ?, NULL, 'DISCOVERED', 'found in Saved jobs', ?)",
                (job_id, run_id, now),
            )
            outcome, state, current_type = "inserted", JobState.DISCOVERED.value, apply_type
        else:
            job_id, state, current_type = int(row["id"]), row["state"], row["apply_type"]
            # never downgrade a known apply type; only fill blanks with fresh values
            new_type = current_type
            if job.easy_apply and current_type in (None, APPLY_UNKNOWN):
                new_type = APPLY_EASY
            conn.execute(
                "UPDATE jobs SET title=COALESCE(NULLIF(?, ''), title), "
                "company=COALESCE(NULLIF(?, ''), company), "
                "location=COALESCE(NULLIF(?, ''), location), linkedin_url=?, apply_type=?, "
                "last_seen_at=?, updated_at=?, in_saved=1, raw_text=?, last_run_id=? WHERE id=?",
                (
                    job.title, job.company, job.location, job.linkedin_url, new_type,
                    now, now, job.raw_text, run_id, job_id,
                ),
            )  # fmt: skip
            outcome = "updated"
            current_type = new_type
    if current_type == APPLY_EASY:
        _maybe_skip_easy_apply(conn, job_id, state, skip_easy_apply, run_id)
    return outcome


def mark_unseen_not_in_saved(conn: sqlite3.Connection, seen_ids: set[str]) -> int:
    """After a COMPLETE scan: jobs no longer in Saved get in_saved=0 (state is untouched)."""
    with tx(conn):
        rows = conn.execute("SELECT id, linkedin_job_id FROM jobs WHERE in_saved=1").fetchall()
        gone = [r["id"] for r in rows if r["linkedin_job_id"] not in seen_ids]
        for jid in gone:
            conn.execute("UPDATE jobs SET in_saved=0, updated_at=? WHERE id=?", (utcnow_iso(), jid))
    return len(gone)


def select_resolvable(
    conn: sqlite3.Connection,
    limit: int,
    job_ids: list[str] | None = None,
    force: bool = False,
) -> list[sqlite3.Row]:
    """Jobs whose employer URL still needs resolving (DISCOVERED, in Saved, not Easy Apply)."""
    if job_ids:
        marks = ",".join("?" * len(job_ids))
        return conn.execute(
            f"SELECT * FROM jobs WHERE linkedin_job_id IN ({marks}) ORDER BY id", job_ids
        ).fetchall()
    sql = (
        "SELECT * FROM jobs WHERE state IN ('DISCOVERED','READY') AND in_saved=1 "
        "AND COALESCE(apply_type,'unknown') != 'easy_apply'"
    )
    if not force:
        sql += " AND employer_url IS NULL"
    sql += " ORDER BY id LIMIT ?"
    return conn.execute(sql, (limit,)).fetchall()


def save_resolution(
    conn: sqlite3.Connection,
    job_id: int,
    *,
    status: str,
    apply_type: str | None = None,
    employer_url: str | None = None,
    ats: str | None = None,
    error: str | None = None,
    run_id: str | None = None,
    skip_easy_apply: bool = True,
) -> None:
    """Persist the outcome of a resolve-apply attempt, then apply any state transition."""
    now = utcnow_iso()
    with tx(conn):
        row = conn.execute("SELECT state, apply_type FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise LookupError(f"job {job_id} not found")
        conn.execute(
            "UPDATE jobs SET resolve_status=?, resolve_error=?, "
            "apply_type=COALESCE(?, apply_type), employer_url=COALESCE(?, employer_url), "
            "ats=COALESCE(?, ats), apply_resolved_at=CASE WHEN ? IS NULL THEN apply_resolved_at "
            "ELSE ? END, updated_at=?, last_run_id=COALESCE(?, last_run_id) WHERE id=?",
            (status, error, apply_type, employer_url, ats, employer_url, now, now, run_id, job_id),
        )
        state = row["state"]
    try:
        if status == "easy_apply":
            _maybe_skip_easy_apply(conn, job_id, state, skip_easy_apply, run_id)
        elif status == "closed" and can_transition(JobState(state), JobState.SKIPPED_FILTER):
            transition_job(
                conn,
                job_id,
                JobState.SKIPPED_FILTER,
                "listing closed (no longer accepting)",
                run_id,
            )
        elif status == "already_applied" and can_transition(
            JobState(state), JobState.ALREADY_APPLIED
        ):
            transition_job(
                conn, job_id, JobState.ALREADY_APPLIED, "LinkedIn shows already applied", run_id
            )
    except InvalidTransition:  # pragma: no cover - guarded by can_transition
        pass


def list_jobs(
    conn: sqlite3.Connection, state: str | None = None, limit: int = 50, only_saved: bool = False
) -> list[sqlite3.Row]:
    sql, args = "SELECT * FROM jobs WHERE 1=1", []
    if state:
        sql += " AND state=?"
        args.append(state)
    if only_saved:
        sql += " AND in_saved=1"
    sql += " ORDER BY id LIMIT ?"
    args.append(limit)  # type: ignore[arg-type]
    return conn.execute(sql, args).fetchall()


def ats_histogram(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT ats, COUNT(*) AS n FROM jobs WHERE ats IS NOT NULL GROUP BY ats ORDER BY n DESC"
    ).fetchall()
    return {r["ats"]: r["n"] for r in rows}


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    one = lambda q: int(conn.execute(q).fetchone()[0])  # noqa: E731
    return {
        "total": one("SELECT COUNT(*) FROM jobs"),
        "in_saved": one("SELECT COUNT(*) FROM jobs WHERE in_saved=1"),
        "easy_apply": one("SELECT COUNT(*) FROM jobs WHERE apply_type='easy_apply'"),
        "resolved": one("SELECT COUNT(*) FROM jobs WHERE employer_url IS NOT NULL"),
    }


# --- employer sites: what we learn about each careers/ATS host (metadata only) ----------------


def record_site(
    conn: sqlite3.Connection,
    *,
    host: str,
    ats: str,
    ats_source: str,
    shape: str = "",
    signals: dict[str, object] | None = None,
) -> None:
    """Upsert one host. Never downgrades a known ATS to 'unknown'; keeps up to 5 path shapes;
    merges the newest observed page signals over older ones."""
    if not host:
        return
    now = utcnow_iso()
    with tx(conn):
        row = conn.execute("SELECT * FROM employer_sites WHERE host=?", (host,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO employer_sites(host, ats, ats_source, path_shapes, signals, "
                "first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?)",
                (
                    host, ats, ats_source, json.dumps([shape] if shape else []),
                    json.dumps(signals) if signals else None, now, now,
                ),
            )  # fmt: skip
            return
        shapes: list[str] = json.loads(row["path_shapes"] or "[]")
        if shape and shape not in shapes and len(shapes) < 5:
            shapes.append(shape)
        old_signals = json.loads(row["signals"]) if row["signals"] else {}
        merged = {**old_signals, **(signals or {})}
        keep_old = ats == "unknown" and row["ats"] != "unknown"
        conn.execute(
            "UPDATE employer_sites SET ats=?, ats_source=?, path_shapes=?, signals=?, "
            "last_seen_at=? WHERE host=?",
            (
                row["ats"] if keep_old else ats,
                row["ats_source"] if keep_old else ats_source,
                json.dumps(shapes),
                json.dumps(merged) if merged else None,
                now,
                host,
            ),
        )  # fmt: skip


def refresh_sites_from_jobs(conn: sqlite3.Connection) -> int:
    """Pure database step (no browser): re-detect the ATS of every resolved job from its URL.

    Fixes jobs still marked unknown when the detector has learned the host and keeps employer_sites
    in step. Idempotent. Returns the number of jobs whose ats changed.
    """
    from .engine.detect import detect_ats_source, host_of, path_shape

    changed = 0
    rows = conn.execute(
        "SELECT id, employer_url, ats FROM jobs WHERE employer_url IS NOT NULL"
    ).fetchall()
    for r in rows:
        url = r["employer_url"]
        ats, source = detect_ats_source(url)
        current = r["ats"] or "unknown"
        if current == "unknown" and ats != "unknown":
            with tx(conn):
                conn.execute(
                    "UPDATE jobs SET ats=?, updated_at=? WHERE id=?", (ats, utcnow_iso(), r["id"])
                )
            changed += 1
            current = ats
        record_site(
            conn, host=host_of(url), ats=current if current != "unknown" else ats,
            ats_source=source if ats != "unknown" else "unknown", shape=path_shape(url),
        )  # fmt: skip
    return changed


def list_sites(conn: sqlite3.Connection) -> list[dict[str, object]]:
    from .engine.detect import host_of, is_supported

    per_host: dict[str, int] = {}
    for r in conn.execute("SELECT employer_url FROM jobs WHERE employer_url IS NOT NULL"):
        h = host_of(r["employer_url"])
        per_host[h] = per_host.get(h, 0) + 1
    out: list[dict[str, object]] = []
    for r in conn.execute("SELECT * FROM employer_sites"):
        out.append(
            {
                "host": r["host"],
                "ats": r["ats"],
                "ats_source": r["ats_source"],
                "supported": is_supported(r["ats"]),
                "jobs": per_host.get(r["host"], 0),
                "path_shapes": json.loads(r["path_shapes"] or "[]"),
                "signals": json.loads(r["signals"]) if r["signals"] else {},
                "first_seen_at": r["first_seen_at"],
                "last_seen_at": r["last_seen_at"],
            }
        )
    out.sort(key=lambda d: (-int(str(d["jobs"])), str(d["host"])))
    return out


# --- M2: descriptions, analysis results, decisions ---------------------------------------------


def save_description(
    conn: sqlite3.Connection, job_id: int, text: str, status: str, run_id: str | None = None
) -> None:
    """Store the fetched job description (never overwrites a good one with an empty read)."""
    import hashlib

    now = utcnow_iso()
    with tx(conn):
        if text and status == "ok":
            h = hashlib.sha256(" ".join(text.split()).encode()).hexdigest()[:32]
            conn.execute(
                "UPDATE jobs SET description=?, description_hash=?, description_fetched_at=?, "
                "jd_status='ok', updated_at=?, last_run_id=COALESCE(?, last_run_id) WHERE id=?",
                (text, h, now, now, run_id, job_id),
            )
        else:
            conn.execute(
                "UPDATE jobs SET jd_status=CASE WHEN jd_status='ok' THEN 'ok' ELSE ? END, "
                "updated_at=? "
                "WHERE id=?",
                (status, now, job_id),
            )


def save_analysis(
    conn: sqlite3.Connection,
    job_id: int,
    *,
    country: str | None,
    work_mode: str | None,
    seniority: str | None,
    score: int | None,
    detail: dict[str, object] | None,
) -> None:
    now = utcnow_iso()
    with tx(conn):
        conn.execute(
            "UPDATE jobs SET country=?, work_mode=?, seniority=?, score=?, score_detail=?, "
            "analyzed_at=?, updated_at=? WHERE id=?",
            (
                country, work_mode, seniority, score,
                json.dumps(detail) if detail is not None else None, now, now, job_id,
            ),
        )  # fmt: skip


def set_pending_decision(conn: sqlite3.Connection, job_id: int, kind: str) -> None:
    with tx(conn):
        conn.execute("UPDATE jobs SET decision_kind=? WHERE id=?", (kind, job_id))


def approved_kinds(row: sqlite3.Row) -> set[str]:
    try:
        return set(json.loads(row["approved_kinds"] or "[]"))
    except (ValueError, TypeError):
        return set()


def decide(
    conn: sqlite3.Connection, linkedin_job_id: str, approve: bool, run_id: str | None = None
) -> str:
    """Apply the user's answer for a job in AWAITING_DECISION. Returns a short result string."""
    row = conn.execute("SELECT * FROM jobs WHERE linkedin_job_id=?", (linkedin_job_id,)).fetchone()
    if row is None:
        return "not found"
    if row["state"] != JobState.AWAITING_DECISION.value:
        return f"not waiting for a decision (state {row['state']})"
    kind = row["decision_kind"] or "unknown"
    now = utcnow_iso()
    if approve:
        kinds = sorted(approved_kinds(row) | {kind})
        with tx(conn):
            conn.execute(
                "UPDATE jobs SET approved_kinds=?, decision_at=?, decision_kind=NULL WHERE id=?",
                (json.dumps(kinds), now, row["id"]),
            )
        transition_job(
            conn,
            row["id"],
            JobState.DISCOVERED,
            f"user approved ({kind}); analysis continues",
            run_id,
        )
        return "approved"
    with tx(conn):
        conn.execute(
            "UPDATE jobs SET decision_at=?, decision_kind=NULL WHERE id=?", (now, row["id"])
        )
    transition_job(conn, row["id"], JobState.SKIPPED_FILTER, f"user rejected ({kind})", run_id)
    return "rejected"


def release_pending(
    conn: sqlite3.Connection, job_id: int, reason: str, *, to_skipped: bool = False
) -> None:
    """AWAITING_DECISION -> DISCOVERED (or SKIPPED_FILTER) without a user decision."""
    with tx(conn):
        conn.execute("UPDATE jobs SET decision_kind=NULL WHERE id=?", (job_id,))
    target = JobState.SKIPPED_FILTER if to_skipped else JobState.DISCOVERED
    transition_job(conn, job_id, target, reason, None)


def refresh_pending(conn: sqlite3.Connection, job_id: int, kind: str, reason: str) -> None:
    """Keep a job waiting but replace a stale question/reason with the current one."""
    with tx(conn):
        conn.execute(
            "UPDATE jobs SET decision_kind=?, state_reason=? WHERE id=?", (kind, reason, job_id)
        )


def pending_decisions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM jobs WHERE state='AWAITING_DECISION' ORDER BY id").fetchall()


def jobs_to_analyze(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    """DISCOVERED jobs still in Saved that are not Easy Apply (those are already SKIPPED)."""
    return conn.execute(
        "SELECT * FROM jobs WHERE state='DISCOVERED' AND in_saved=1 "
        "AND COALESCE(apply_type,'unknown') != 'easy_apply' ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()


def ranked(
    conn: sqlite3.Connection, limit: int = 20, state: str | None = None
) -> list[sqlite3.Row]:
    sql, args = "SELECT * FROM jobs WHERE score IS NOT NULL", []
    if state:
        sql += " AND state=?"
        args.append(state)
    sql += " ORDER BY score DESC, id LIMIT ?"
    args.append(limit)  # type: ignore[arg-type]
    return conn.execute(sql, args).fetchall()


# -- M3: form fields and the question queue -----------------------------------------------------


def save_form_fields(
    conn: sqlite3.Connection,
    job_id: int | None,
    run_id: str,
    host: str,
    results: list,
    step: int = 1,
) -> int:
    """Field-source log: what each field was mapped to, where its value came from, the outcome.

    Typed VALUES are never stored: only the intent, the source reference and the status.
    """
    now = utcnow_iso()
    with tx(conn):
        for r in results:
            conn.execute(
                "INSERT INTO form_fields(job_id, run_id, host, step, ord, label, field_type,"
                " required, intent, via, confidence, action, source, verified, status, detail,"
                " created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    job_id, run_id, host, step, r.ord, r.label[:200], r.type, int(r.required),
                    r.intent, r.via, r.confidence, r.op, r.source, int(r.verified_source),
                    r.status, r.detail[:300], now,
                ),
            )  # fmt: skip
    return len(results)


def queue_question(
    conn: sqlite3.Connection,
    job_id: int,
    host: str,
    label: str,
    field_type: str,
    options: list[str],
    required: bool,
    intent: str | None,
    reason: str,
) -> bool:
    """Add (once per job and question text) a question only the user can answer."""
    from .profile.store import label_key

    key = label_key(label) or f"unlabeled-{field_type}"
    with tx(conn):
        cur = conn.execute(
            "INSERT OR IGNORE INTO pending_questions(job_id, host, label, label_key, field_type,"
            " options, required, intent, reason, state, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, host, label[:300] or "(no label)", key, field_type,
             json.dumps(options[:60]), int(required), intent, reason[:300], "open", utcnow_iso()),
        )  # fmt: skip
        if cur.rowcount == 0:  # already known: refresh an open one's reason/options
            conn.execute(
                "UPDATE pending_questions SET reason=?, options=?, host=? "
                "WHERE job_id=? AND label_key=? AND state='open'",
                (reason[:300], json.dumps(options[:60]), host, job_id, key),
            )
    return bool(cur.rowcount)


def reconcile_questions(conn: sqlite3.Connection, job_id: int, still_asked: set[str]) -> int:
    """Close open questions of this job that the latest run no longer needs (now answerable)."""
    rows = conn.execute(
        "SELECT id, label_key FROM pending_questions WHERE job_id=? AND state='open'", (job_id,)
    ).fetchall()
    gone = [r["id"] for r in rows if r["label_key"] not in still_asked]
    with tx(conn):
        for qid in gone:
            conn.execute(
                "UPDATE pending_questions SET state='resolved', answered_at=? WHERE id=?",
                (utcnow_iso(), qid),
            )
    return len(gone)


def open_questions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT q.*, j.linkedin_job_id, j.title, j.company FROM pending_questions q "
        "LEFT JOIN jobs j ON j.id = q.job_id WHERE q.state='open' ORDER BY q.id"
    ).fetchall()


def get_question(conn: sqlite3.Connection, qid: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM pending_questions WHERE id=?", (qid,)).fetchone()


def close_question(conn: sqlite3.Connection, qid: int, state: str) -> None:
    if state not in ("answered", "dismissed"):
        raise ValueError(state)
    with tx(conn):
        conn.execute(
            "UPDATE pending_questions SET state=?, answered_at=? WHERE id=?",
            (state, utcnow_iso(), qid),
        )


# -- v0.9.0: application attempts ---------------------------------------------------------------


def start_attempt(
    conn: sqlite3.Connection, job_id: int, run_id: str | None, host: str, url: str
) -> int:
    """Open an attempt row (ended_at stays NULL until finish_attempt)."""
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO attempts(job_id, run_id, host, url, started_at) VALUES (?,?,?,?,?)",
            (job_id, run_id, host, url.split("?")[0].split("#")[0][:300], utcnow_iso()),
        )
    return int(cur.lastrowid or 0)


def finish_attempt(
    conn: sqlite3.Connection, attempt_id: int, outcome: str, reason: str,
    detail: dict | None = None, evidence_path: str | None = None,
) -> None:  # fmt: skip
    with tx(conn):
        conn.execute(
            "UPDATE attempts SET ended_at=?, outcome=?, reason=?, detail=?, evidence_path=? "
            "WHERE id=?",
            (utcnow_iso(), outcome, reason[:500], json.dumps(detail or {}, default=str)[:4000],
             evidence_path, attempt_id),
        )  # fmt: skip


def close_stale_attempts(conn: sqlite3.Connection) -> int:
    """Attempts left open by a run that crashed or was killed: close them as 'abandoned'.

    Only one run can hold the lock at a time, so any open attempt at the start of a run is stale."""
    with tx(conn):
        cur = conn.execute(
            "UPDATE attempts SET ended_at=?, outcome='abandoned', "
            "reason='the run ended without finishing this attempt (crash, kill, power loss)' "
            "WHERE ended_at IS NULL",
            (utcnow_iso(),),
        )
    return int(cur.rowcount)


def list_attempts(
    conn: sqlite3.Connection, limit: int = 30, linkedin_job_id: str | None = None
) -> list[sqlite3.Row]:
    sql = (
        "SELECT a.*, j.linkedin_job_id, j.title, j.company, j.state AS job_state FROM attempts a "
        "JOIN jobs j ON j.id = a.job_id "
    )
    args: list = []
    if linkedin_job_id:
        sql += "WHERE j.linkedin_job_id = ? "
        args.append(linkedin_job_id)
    sql += "ORDER BY a.id DESC LIMIT ?"
    args.append(limit)
    return conn.execute(sql, args).fetchall()


def note_job(conn: sqlite3.Connection, job_id: int, reason: str, run_id: str | None = None) -> None:
    """Change only a job's state_reason (state unchanged) and log it as an event."""
    now = utcnow_iso()
    with tx(conn):
        row = conn.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            return
        conn.execute("UPDATE jobs SET state_reason=?, updated_at=? WHERE id=?",
                     (reason[:300], now, job_id))  # fmt: skip
        conn.execute(
            "INSERT INTO events(job_id, run_id, from_state, to_state, reason, ts) "
            "VALUES (?,?,?,?,?,?)",
            (job_id, run_id, row["state"], row["state"], reason[:300], now),
        )
