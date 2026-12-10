from jobagent import db


def test_migrate_creates_schema_and_is_rerunnable(home):
    conn = db.connect(home.db_file)
    assert db.schema_version(conn) == 0
    assert db.migrate(conn) == [1, 2, 3, 4, 5, 6, 7]
    assert db.migrate(conn) == []  # second run applies nothing
    assert db.schema_version(conn) == db.LATEST_VERSION
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"runs", "jobs", "events", "schema_migrations"} <= tables
    conn.close()


def test_migrate_preserves_existing_data(home):
    conn = db.connect(home.db_file)
    db.migrate(conn)
    db.add_job(conn, "keep-me", title="Staff Engineer")
    conn.close()
    conn = db.connect(home.db_file)
    assert db.migrate(conn) == []
    row = conn.execute("SELECT title FROM jobs WHERE linkedin_job_id='keep-me'").fetchone()
    assert row["title"] == "Staff Engineer"
    conn.close()


def test_wal_and_integrity(conn):
    assert db.journal_mode(conn) == "wal"
    assert db.integrity_ok(conn)


def test_failed_migration_rolls_back(home, monkeypatch):
    conn = db.connect(home.db_file)
    db.migrate(conn)
    bad = (8, "bad", "CREATE TABLE ok_table(x); CREATE TABLE ok_table(x);")  # second fails
    monkeypatch.setattr(db, "MIGRATIONS", [*db.MIGRATIONS, bad])
    try:
        db.migrate(conn)
    except Exception:
        pass
    assert db.schema_version(conn) == 7
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "ok_table" not in names
    assert not conn.in_transaction
    conn.close()


def test_upgrade_from_v1_keeps_rows_and_adds_columns(home, monkeypatch):
    """A user's existing v0.1.0 database (schema v1) must upgrade without losing data."""
    conn = db.connect(home.db_file)
    monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:1])
    assert db.migrate(conn) == [1]
    db.add_job(conn, "old-job", title="Kept", company="Acme")
    monkeypatch.undo()
    assert db.migrate(conn) == [2, 3, 4, 5, 6, 7]
    row = conn.execute("SELECT title, company, in_saved, raw_text FROM jobs").fetchone()
    assert (row["title"], row["company"], row["in_saved"], row["raw_text"]) == (
        "Kept",
        "Acme",
        1,
        None,
    )
    assert db.migrate(conn) == []
    conn.close()
