import pytest

from jobagent import repo
from jobagent.repo import SavedJob


@pytest.fixture(autouse=True)
def _runs(conn):
    """events.run_id is a foreign key to runs, so the fake run ids used below must exist."""
    for r in ("r1", "r2", "r3"):
        conn.execute("INSERT INTO runs(run_id, command, started_at) VALUES (?, 't', 'now')", (r,))


def sj(i, easy=False, title=None):
    return SavedJob(
        linkedin_job_id=str(1000000000 + i),
        title=title or f"Role {i}",
        company=f"Co {i}",
        location="Pune",
        linkedin_url=f"https://www.linkedin.com/jobs/view/{1000000000 + i}/",
        easy_apply=easy,
        raw_text="x",
    )


def state_of(conn, job_id):
    return conn.execute("SELECT state FROM jobs WHERE linkedin_job_id=?", (job_id,)).fetchone()[0]


def test_upsert_is_idempotent(conn):
    jobs = [sj(i) for i in range(5)]
    assert [repo.upsert_saved_job(conn, j, "r1") for j in jobs] == ["inserted"] * 5
    assert [repo.upsert_saved_job(conn, j, "r2") for j in jobs] == ["updated"] * 5
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 5
    # one creation event per job, no extra events on re-run
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 5


def test_rerun_refreshes_text_but_never_state(conn):
    repo.upsert_saved_job(conn, sj(1), "r1")
    conn.execute("UPDATE jobs SET state='READY'")
    repo.upsert_saved_job(conn, sj(1, title="Renamed"), "r2")
    row = conn.execute("SELECT title, state, last_run_id FROM jobs").fetchone()
    assert (row["title"], row["state"], row["last_run_id"]) == ("Renamed", "READY", "r2")


def test_empty_fields_do_not_erase_good_values(conn):
    repo.upsert_saved_job(conn, sj(1), "r1")
    blank = SavedJob("1000000001", "", "", "", "https://www.linkedin.com/jobs/view/1000000001/")
    repo.upsert_saved_job(conn, blank, "r2")
    row = conn.execute("SELECT title, company, location FROM jobs").fetchone()
    assert (row["title"], row["company"], row["location"]) == ("Role 1", "Co 1", "Pune")


def test_easy_apply_is_flagged_and_skipped(conn):
    repo.upsert_saved_job(conn, sj(1, easy=True), "r1", skip_easy_apply=True)
    row = conn.execute("SELECT apply_type, state FROM jobs").fetchone()
    assert (row["apply_type"], row["state"]) == ("easy_apply", "SKIPPED_EASY_APPLY")
    ev = conn.execute("SELECT to_state FROM events ORDER BY id").fetchall()
    assert [e[0] for e in ev] == ["DISCOVERED", "SKIPPED_EASY_APPLY"]


def test_easy_apply_not_skipped_when_config_off(conn):
    repo.upsert_saved_job(conn, sj(1, easy=True), "r1", skip_easy_apply=False)
    assert state_of(conn, "1000000001") == "DISCOVERED"


def test_easy_apply_discovered_on_rerun(conn):
    repo.upsert_saved_job(conn, sj(1), "r1")
    repo.upsert_saved_job(conn, sj(1, easy=True), "r2")
    assert state_of(conn, "1000000001") == "SKIPPED_EASY_APPLY"
    repo.upsert_saved_job(conn, sj(1), "r3")  # later scan without the flag must not downgrade
    assert conn.execute("SELECT apply_type FROM jobs").fetchone()[0] == "easy_apply"


def test_mark_unseen(conn):
    for i in range(4):
        repo.upsert_saved_job(conn, sj(i), "r1")
    gone = repo.mark_unseen_not_in_saved(conn, {"1000000000", "1000000001"})
    assert gone == 2
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE in_saved=1").fetchone()[0] == 2
    repo.upsert_saved_job(conn, sj(3), "r2")  # reappears in Saved
    assert (
        conn.execute("SELECT in_saved FROM jobs WHERE linkedin_job_id='1000000003'").fetchone()[0]
        == 1
    )


def test_select_resolvable_filters(conn):
    for i in range(6):
        repo.upsert_saved_job(conn, sj(i, easy=(i == 0)), "r1")
    conn.execute("UPDATE jobs SET employer_url='https://x.test' WHERE linkedin_job_id='1000000001'")
    conn.execute("UPDATE jobs SET in_saved=0 WHERE linkedin_job_id='1000000002'")
    ids = [r["linkedin_job_id"] for r in repo.select_resolvable(conn, 10)]
    assert ids == ["1000000003", "1000000004", "1000000005"]
    assert len(repo.select_resolvable(conn, 2)) == 2
    forced = [r["linkedin_job_id"] for r in repo.select_resolvable(conn, 10, force=True)]
    assert "1000000001" in forced and "1000000000" not in forced  # easy apply never resolvable
    picked = repo.select_resolvable(conn, 10, job_ids=["1000000005"])
    assert [r["linkedin_job_id"] for r in picked] == ["1000000005"]


def test_save_resolution_resolved_then_failure_keeps_url(conn):
    repo.upsert_saved_job(conn, sj(1), "r1")
    jid = conn.execute("SELECT id FROM jobs").fetchone()[0]
    repo.save_resolution(
        conn, jid, status="resolved", apply_type="external",
        employer_url="https://jobs.lever.co/a/1", ats="lever", run_id="r2",
    )  # fmt: skip
    repo.save_resolution(conn, jid, status="no_navigation", error="boom", run_id="r3")
    row = conn.execute("SELECT * FROM jobs").fetchone()
    assert row["employer_url"] == "https://jobs.lever.co/a/1" and row["ats"] == "lever"
    assert row["resolve_status"] == "no_navigation" and row["resolve_error"] == "boom"
    assert row["apply_resolved_at"] is not None and row["state"] == "DISCOVERED"


def test_save_resolution_easy_and_already_applied_transition(conn):
    repo.upsert_saved_job(conn, sj(1), "r1")
    repo.upsert_saved_job(conn, sj(2), "r1")
    ids = [r[0] for r in conn.execute("SELECT id FROM jobs ORDER BY id")]
    repo.save_resolution(conn, ids[0], status="easy_apply", apply_type="easy_apply")
    repo.save_resolution(conn, ids[1], status="already_applied")
    states = [r[0] for r in conn.execute("SELECT state FROM jobs ORDER BY id")]
    assert states == ["SKIPPED_EASY_APPLY", "ALREADY_APPLIED"]


def test_stats_helpers(conn):
    for i in range(3):
        repo.upsert_saved_job(conn, sj(i, easy=(i == 0)), "r1")
    conn.execute("UPDATE jobs SET ats='lever', employer_url='u' WHERE linkedin_job_id='1000000001'")
    assert repo.counts(conn) == {"total": 3, "in_saved": 3, "easy_apply": 1, "resolved": 1}
    assert repo.ats_histogram(conn) == {"lever": 1}
    assert len(repo.list_jobs(conn, state="DISCOVERED")) == 2
