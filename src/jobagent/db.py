"""SQLite access (WAL) with ordered, re-runnable migrations that preserve data."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path


def utcnow_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


# (version, name, sql). Never edit an applied migration; append a new one.
MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "core_tables",
        """
        CREATE TABLE IF NOT EXISTS runs (
            run_id      TEXT PRIMARY KEY,
            command     TEXT NOT NULL,
            started_at  TEXT NOT NULL,
            finished_at TEXT,
            status      TEXT NOT NULL DEFAULT 'running',
            reason      TEXT,
            pid         INTEGER,
            version     TEXT
        );
        CREATE TABLE IF NOT EXISTS jobs (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            linkedin_job_id  TEXT NOT NULL UNIQUE,
            title            TEXT,
            company          TEXT,
            location         TEXT,
            linkedin_url     TEXT,
            apply_type       TEXT,
            employer_url     TEXT,
            ats              TEXT,
            state            TEXT NOT NULL DEFAULT 'DISCOVERED',
            state_reason     TEXT,
            first_seen_at    TEXT NOT NULL,
            last_seen_at     TEXT NOT NULL,
            created_at       TEXT NOT NULL,
            updated_at       TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_state ON jobs(state);
        CREATE TABLE IF NOT EXISTS events (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id     INTEGER NOT NULL REFERENCES jobs(id),
            run_id     TEXT REFERENCES runs(run_id),
            from_state TEXT,
            to_state   TEXT NOT NULL,
            reason     TEXT,
            ts         TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_job ON events(job_id);
        """,
    ),
    (
        2,
        "m1_saved_jobs_columns",
        """
        ALTER TABLE jobs ADD COLUMN in_saved INTEGER NOT NULL DEFAULT 1;
        ALTER TABLE jobs ADD COLUMN raw_text TEXT;
        ALTER TABLE jobs ADD COLUMN apply_resolved_at TEXT;
        ALTER TABLE jobs ADD COLUMN resolve_status TEXT;
        ALTER TABLE jobs ADD COLUMN resolve_error TEXT;
        ALTER TABLE jobs ADD COLUMN last_run_id TEXT;
        CREATE INDEX IF NOT EXISTS idx_jobs_in_saved ON jobs(in_saved);
        """,
    ),
    (
        3,
        "page_load_log",
        """
        CREATE TABLE IF NOT EXISTS page_loads (
            id     INTEGER PRIMARY KEY AUTOINCREMENT,
            ts     TEXT NOT NULL,
            run_id TEXT,
            why    TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_page_loads_ts ON page_loads(ts);
        """,
    ),
    (
        4,
        "employer_sites",
        """
        CREATE TABLE IF NOT EXISTS employer_sites (
            host        TEXT PRIMARY KEY,
            ats         TEXT NOT NULL DEFAULT 'unknown',
            ats_source  TEXT NOT NULL DEFAULT 'unknown',
            path_shapes TEXT NOT NULL DEFAULT '[]',
            signals     TEXT,
            first_seen_at TEXT NOT NULL,
            last_seen_at  TEXT NOT NULL
        );
        """,
    ),
    (
        5,
        "m2_analysis",
        """
        ALTER TABLE jobs ADD COLUMN description TEXT;
        ALTER TABLE jobs ADD COLUMN description_hash TEXT;
        ALTER TABLE jobs ADD COLUMN description_fetched_at TEXT;
        ALTER TABLE jobs ADD COLUMN jd_status TEXT;
        ALTER TABLE jobs ADD COLUMN country TEXT;
        ALTER TABLE jobs ADD COLUMN work_mode TEXT;
        ALTER TABLE jobs ADD COLUMN seniority TEXT;
        ALTER TABLE jobs ADD COLUMN score INTEGER;
        ALTER TABLE jobs ADD COLUMN score_detail TEXT;
        ALTER TABLE jobs ADD COLUMN analyzed_at TEXT;
        ALTER TABLE jobs ADD COLUMN decision_kind TEXT;
        ALTER TABLE jobs ADD COLUMN approved_kinds TEXT NOT NULL DEFAULT '[]';
        ALTER TABLE jobs ADD COLUMN decision_at TEXT;
        CREATE INDEX IF NOT EXISTS idx_jobs_score ON jobs(score);
        CREATE TABLE IF NOT EXISTS analyses (
            description_hash TEXT NOT NULL,
            provider         TEXT NOT NULL,
            model            TEXT NOT NULL,
            prompt_version   TEXT NOT NULL,
            result           TEXT NOT NULL,
            created_at       TEXT NOT NULL,
            PRIMARY KEY (description_hash, provider, model, prompt_version)
        );
        """,
    ),
    (
        6,
        "m3_forms",
        """
        CREATE TABLE IF NOT EXISTS form_fields (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id      INTEGER REFERENCES jobs(id),
            run_id      TEXT,
            host        TEXT,
            step        INTEGER NOT NULL DEFAULT 1,
            ord         INTEGER,
            label       TEXT,
            field_type  TEXT,
            required    INTEGER NOT NULL DEFAULT 0,
            intent      TEXT,
            via         TEXT,
            confidence  REAL,
            action      TEXT NOT NULL,
            source      TEXT,
            verified    INTEGER,
            status      TEXT NOT NULL,
            detail      TEXT,
            created_at  TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_form_fields_job ON form_fields(job_id);
        CREATE INDEX IF NOT EXISTS idx_form_fields_run ON form_fields(run_id);
        CREATE TABLE IF NOT EXISTS pending_questions (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id      INTEGER REFERENCES jobs(id),
            host        TEXT,
            label       TEXT NOT NULL,
            label_key   TEXT NOT NULL,
            field_type  TEXT,
            options     TEXT NOT NULL DEFAULT '[]',
            required    INTEGER NOT NULL DEFAULT 1,
            intent      TEXT,
            reason      TEXT NOT NULL,
            state       TEXT NOT NULL DEFAULT 'open',
            created_at  TEXT NOT NULL,
            answered_at TEXT,
            UNIQUE (job_id, label_key)
        );
        CREATE INDEX IF NOT EXISTS idx_pending_state ON pending_questions(state);
        """,
    ),
    (
        7,
        "attempts",
        """
        CREATE TABLE IF NOT EXISTS attempts (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id        INTEGER NOT NULL REFERENCES jobs(id),
            run_id        TEXT,
            host          TEXT,
            url           TEXT,
            started_at    TEXT NOT NULL,
            ended_at      TEXT,
            outcome       TEXT,
            reason        TEXT,
            detail        TEXT NOT NULL DEFAULT '{}',
            evidence_path TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_attempts_job ON attempts(job_id);
        """,
    ),
]

LATEST_VERSION = MIGRATIONS[-1][0]


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)  # autocommit; explicit tx
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def schema_version(conn: sqlite3.Connection) -> int:
    has = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not has:
        return 0
    row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
    return int(row["v"] or 0)


def migrate(conn: sqlite3.Connection) -> list[int]:
    """Apply pending migrations. Safe to call any number of times. Returns applied versions."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    done = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied: list[int] = []
    for version, name, sql in MIGRATIONS:
        if version in done:
            continue
        script = (
            "BEGIN IMMEDIATE;\n"
            + sql
            + f"\nINSERT INTO schema_migrations(version, name, applied_at) "
            f"VALUES ({version}, '{name}', '{utcnow_iso()}');\nCOMMIT;"
        )
        try:
            conn.executescript(script)
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        applied.append(version)
    return applied


def integrity_ok(conn: sqlite3.Connection) -> bool:
    return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def journal_mode(conn: sqlite3.Connection) -> str:
    return str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()


def add_job(conn: sqlite3.Connection, linkedin_job_id: str, **fields: str | None) -> int:
    """Insert a job in DISCOVERED state and log the initial event. (M1 builds upsert on this.)"""
    from .state_machine import JobState

    allowed = {"title", "company", "location", "linkedin_url", "apply_type", "employer_url", "ats"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"unknown job fields: {sorted(unknown)}")
    now = utcnow_iso()
    cols = ["linkedin_job_id", "state", "first_seen_at", "last_seen_at", "created_at", "updated_at"]
    vals: list[str | None] = [linkedin_job_id, JobState.DISCOVERED.value, now, now, now, now]
    for k, v in fields.items():
        cols.append(k)
        vals.append(v)
    with tx(conn):
        cur = conn.execute(
            f"INSERT INTO jobs({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals
        )
        job_id = int(cur.lastrowid or 0)
        conn.execute(
            "INSERT INTO events(job_id, run_id, from_state, to_state, reason, ts) "
            "VALUES (?, NULL, NULL, ?, 'created', ?)",
            (job_id, JobState.DISCOVERED.value, now),
        )
    return job_id
