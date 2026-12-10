import json
import os
import subprocess
import sys

import pytest

from jobagent import db
from jobagent.lock import AlreadyRunning, acquire_lock, lock_state, pid_alive, release_lock
from jobagent.runctx import RunContext, StopRequested


def dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def test_pid_alive():
    assert pid_alive(os.getpid())
    assert not pid_alive(dead_pid())
    assert not pid_alive(0)


def test_lock_blocks_second_holder_and_releases(tmp_path):
    lock = tmp_path / "run.lock"
    assert acquire_lock(lock, "r1", "x") is False
    with pytest.raises(AlreadyRunning):
        acquire_lock(lock, "r2", "y")
    release_lock(lock, "someone-else")  # not the owner: no-op
    assert lock.exists()
    release_lock(lock, "r1")
    assert not lock.exists()


def test_stale_lock_is_cleared(tmp_path):
    lock = tmp_path / "run.lock"
    lock.write_text(
        json.dumps({"pid": dead_pid(), "run_id": "old", "command": "c", "started_at": ""})
    )
    assert lock_state(lock)[0] == "stale"
    assert acquire_lock(lock, "new", "c") is True
    assert lock_state(lock)[0] == "held"


def test_corrupt_lock_is_stale(tmp_path):
    lock = tmp_path / "run.lock"
    lock.write_text("garbage")
    assert acquire_lock(lock, "new", "c") is True


def test_run_creates_folder_log_row_and_releases_lock(home):
    with RunContext(home, "unit") as ctx:
        run_dir, run_id = ctx.run_dir, ctx.run_id
        assert home.lock_file.exists()
        assert ctx.screenshots_dir.is_dir()
    assert not home.lock_file.exists()
    lines = [json.loads(x) for x in (run_dir / "run.log").read_text().splitlines()]
    assert lines[0]["event"] == "run_started" and lines[-1]["event"] == "run_finished"
    assert all(line["run_id"] == run_id for line in lines)
    conn = db.connect(home.db_file)
    row = conn.execute("SELECT status, finished_at FROM runs WHERE run_id=?", (run_id,)).fetchone()
    assert row["status"] == "ok" and row["finished_at"]
    conn.close()


def test_stop_file_halts_run_and_records_stopped(home):
    run_id = None
    with pytest.raises(StopRequested), RunContext(home, "unit") as ctx:
        run_id = ctx.run_id
        ctx.check_stop()  # no STOP yet
        home.stop_file.touch()
        ctx.check_stop()
    assert not home.lock_file.exists()
    conn = db.connect(home.db_file)
    assert (
        conn.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()[0] == "stopped"
    )
    conn.close()
    log_text = (home.runs_dir / run_id / "run.log").read_text()
    assert "stop_requested" in log_text


def test_exception_marks_failed_and_still_releases_lock(home):
    with pytest.raises(RuntimeError), RunContext(home, "unit") as ctx:
        run_id = ctx.run_id
        raise RuntimeError("boom")
    assert not home.lock_file.exists()
    conn = db.connect(home.db_file)
    row = conn.execute("SELECT status, reason FROM runs WHERE run_id=?", (run_id,)).fetchone()
    assert row["status"] == "failed" and "boom" in row["reason"]
    conn.close()


def test_second_run_refused_while_first_active(home):
    with RunContext(home, "first"), pytest.raises(AlreadyRunning), RunContext(home, "second"):
        pass
    assert not home.lock_file.exists()


def test_crashed_run_rows_are_recovered(home):
    with RunContext(home, "a"):
        pass
    conn = db.connect(home.db_file)
    conn.execute(
        "INSERT INTO runs(run_id, command, started_at, status) VALUES ('ghost','x','t','running')"
    )
    conn.close()
    with RunContext(home, "b"):
        pass
    conn = db.connect(home.db_file)
    assert conn.execute("SELECT status FROM runs WHERE run_id='ghost'").fetchone()[0] == "crashed"
    conn.close()


def test_screenshot_is_best_effort(home):
    class Page:
        def screenshot(self, path):
            open(path, "wb").write(b"png")

    class BadPage:
        def screenshot(self, path):
            raise OSError("no")

    with RunContext(home, "unit") as ctx:
        p = ctx.screenshot(Page(), "x")
        assert p is not None and p.exists() and p.name == "001-x.png"
        assert ctx.screenshot(BadPage(), "y") is None
