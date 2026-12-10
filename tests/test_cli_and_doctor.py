import json
import os
import subprocess
import sys

from jobagent import __version__, db, doctor
from jobagent.cli import EXIT_ERROR, EXIT_LOCKED, EXIT_OK, EXIT_STOPPED, main


def run(argv):
    return main(argv)


def test_version_files_agree():
    from pathlib import Path

    assert (Path(__file__).parent.parent / "VERSION").read_text().strip() == __version__


def test_init_is_idempotent(home, capsys):
    assert run(["init"]) == EXIT_OK
    assert "created" in capsys.readouterr().out
    assert run(["init"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "already exists" in out and "already up to date" in out
    assert home.db_file.exists() and home.runs_dir.is_dir()


def test_init_rejects_broken_config(home, capsys):
    run(["init"])
    home.config_file.write_text("{oops")
    assert run(["init"]) == EXIT_ERROR


def test_selftest_runs_and_logs(home, capsys):
    assert run(["selftest", "--steps", "2", "--delay", "0"]) == EXIT_OK
    assert "SELFTEST OK" in capsys.readouterr().out
    run_dirs = list(home.runs_dir.iterdir())
    assert len(run_dirs) == 1
    events = [json.loads(x)["event"] for x in (run_dirs[0] / "run.log").read_text().splitlines()]
    assert events.count("selftest_step") == 2


def test_stop_file_at_start_halts(home, capsys):
    assert run(["stop"]) == EXIT_OK
    assert run(["selftest", "--steps", "5", "--delay", "0"]) == EXIT_STOPPED
    assert "STOPPED" in capsys.readouterr().out
    assert run(["clear-stop"]) == EXIT_OK
    assert run(["selftest", "--steps", "1", "--delay", "0"]) == EXIT_OK


def test_live_lock_blocks_and_stale_lock_is_recovered(home, capsys):
    run(["init"])
    home.lock_file.write_text(
        json.dumps({"pid": os.getpid(), "run_id": "other", "command": "x", "started_at": ""})
    )
    assert run(["selftest", "--steps", "1", "--delay", "0"]) == EXIT_LOCKED
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    home.lock_file.write_text(
        json.dumps({"pid": p.pid, "run_id": "dead", "command": "x", "started_at": ""})
    )
    assert run(["selftest", "--steps", "1", "--delay", "0"]) == EXIT_OK
    assert not home.lock_file.exists()


def test_status_json(home, capsys):
    run(["init"])
    capsys.readouterr()
    run(["selftest", "--steps", "1", "--delay", "0"])
    capsys.readouterr()
    assert run(["status", "--json"]) == EXIT_OK
    info = json.loads(capsys.readouterr().out)
    assert (
        info["schema_version"] == db.LATEST_VERSION and info["runs"] == 1 and info["lock"] == "none"
    )
    assert info["last_run"]["status"] == "ok" and info["stop_file"] is False


def test_doctor_before_and_after_init(home, monkeypatch):
    monkeypatch.setattr(doctor, "find_chrome", lambda: "/fake/chrome")
    monkeypatch.setattr(doctor, "chrome_version", lambda p: "Google Chrome 999")
    before = {r.name: r for r in doctor.run_checks(home)}
    assert before["directories"].status == doctor.FAIL
    assert before["database"].status == doctor.FAIL
    run(["init"])
    after = {r.name: r for r in doctor.run_checks(home)}
    assert after["directories"].status == doctor.PASS
    assert after["database"].status == doctor.PASS
    assert after["config"].status == doctor.PASS
    assert after["chrome"].status == doctor.PASS
    assert after["chrome-profile"].status == doctor.PASS
    assert after["run-lock"].status == doctor.PASS
    assert after["stop-file"].status == doctor.PASS


def test_doctor_flags_stop_file_and_missing_chrome(home, monkeypatch):
    monkeypatch.setattr(doctor, "find_chrome", lambda: None)
    run(["init"])
    home.stop_file.touch()
    res = {r.name: r for r in doctor.run_checks(home)}
    assert res["chrome"].status == doctor.FAIL
    assert res["stop-file"].status == doctor.WARN


def test_doctor_detects_outdated_schema(home, monkeypatch):
    monkeypatch.setattr(doctor, "find_chrome", lambda: "/x")
    run(["init"])
    import sqlite3

    c = sqlite3.connect(home.db_file)
    c.execute("DELETE FROM schema_migrations")
    c.commit()
    c.close()
    res = {r.name: r for r in doctor.run_checks(home)}
    assert res["database"].status == doctor.FAIL
