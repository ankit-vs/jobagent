"""CLI behaviour for the M1 commands with the browser layer replaced by fakes."""

import json
from contextlib import contextmanager

import pytest

from jobagent import cli, cli_linkedin, db
from jobagent.browser import apply_nav
from jobagent.browser.common import BlockedError
from jobagent.browser.linkedin import SessionResult, SessionStatus
from jobagent.browser.saved_jobs import ScanError, ScanResult
from jobagent.repo import SavedJob


class FakePage:
    def wait_for_timeout(self, ms):
        pass


class FakeContext:
    pages = [FakePage()]


@pytest.fixture
def fake_browser(monkeypatch):
    @contextmanager
    def fake_launch(cfg, paths):
        yield FakeContext()

    monkeypatch.setattr(cli_linkedin, "launch_agent_chrome", fake_launch)


def job(i, easy=False):
    return SavedJob(
        str(1000000000 + i), f"Role {i}", f"Co {i}", "Pune",
        f"https://www.linkedin.com/jobs/view/{1000000000 + i}/", easy,
    )  # fmt: skip


def scan_returning(jobs, expected, complete=True, reason="done"):
    def fake_scan(page, budget, ctx, **kw):
        return ScanResult(jobs=jobs, expected=expected, complete=complete, reason=reason, rounds=1)

    return fake_scan


def job_rows(home):
    c = db.connect(home.db_file)
    rows = [dict(r) for r in c.execute("SELECT * FROM jobs ORDER BY id")]
    c.close()
    return rows


def last_run_status(home):
    c = db.connect(home.db_file)
    s = c.execute("SELECT status FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    c.close()
    return s


def test_saved_jobs_writes_then_rerun_adds_no_duplicates(home, fake_browser, monkeypatch, capsys):
    jobs = [job(i, easy=(i == 2)) for i in range(5)]
    monkeypatch.setattr(cli_linkedin, "scan_saved_jobs", scan_returning(jobs, 5))
    assert cli.main(["saved-jobs"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "found 5 of 5" in out and "COUNT MATCH" in out and "easy_apply flagged: 1" in out
    assert len(job_rows(home)) == 5
    assert cli.main(["saved-jobs"]) == cli.EXIT_OK
    assert len(job_rows(home)) == 5
    assert "new: 0   updated: 5" in capsys.readouterr().out
    states = sorted(r["state"] for r in job_rows(home))
    assert states.count("SKIPPED_EASY_APPLY") == 1 and states.count("DISCOVERED") == 4


def test_saved_jobs_marks_removed_jobs_only_on_complete_scan(home, fake_browser, monkeypatch):
    monkeypatch.setattr(
        cli_linkedin, "scan_saved_jobs", scan_returning([job(i) for i in range(4)], 4)
    )
    cli.main(["saved-jobs"])
    monkeypatch.setattr(cli_linkedin, "scan_saved_jobs", scan_returning([job(0), job(1)], 2))
    cli.main(["saved-jobs"])
    assert sorted(r["in_saved"] for r in job_rows(home)) == [0, 0, 1, 1]
    # a partial scan must not mark anything as gone
    monkeypatch.setattr(
        cli_linkedin, "scan_saved_jobs", scan_returning([job(0)], 9, complete=False)
    )
    assert cli.main(["saved-jobs"]) == cli.EXIT_ERROR
    assert sorted(r["in_saved"] for r in job_rows(home)) == [0, 0, 1, 1]
    assert last_run_status(home) == "partial"


def test_saved_jobs_dry_run_writes_nothing(home, fake_browser, monkeypatch, capsys):
    monkeypatch.setattr(cli_linkedin, "scan_saved_jobs", scan_returning([job(1)], 1))
    assert cli.main(["saved-jobs", "--dry-run"]) == cli.EXIT_OK
    assert "DRY RUN" in capsys.readouterr().out
    assert job_rows(home) == []


def test_saved_jobs_limit_is_ok_not_partial(home, fake_browser, monkeypatch):
    monkeypatch.setattr(
        cli_linkedin,
        "scan_saved_jobs",
        scan_returning([job(1)], 50, complete=False, reason="limit"),
    )
    assert cli.main(["saved-jobs", "--limit", "1"]) == cli.EXIT_OK
    assert len(job_rows(home)) == 1


def test_trust_saved_tab_requires_exact_count(home, fake_browser, monkeypatch, capsys):
    monkeypatch.setattr(cli_linkedin, "scan_saved_jobs", scan_returning([job(1), job(2)], 3))
    assert cli.main(["saved-jobs", "--trust-saved-tab"]) == cli.EXIT_ERROR
    assert job_rows(home) == []
    monkeypatch.setattr(cli_linkedin, "scan_saved_jobs", scan_returning([job(1), job(2)], 2))
    assert cli.main(["saved-jobs", "--trust-saved-tab"]) == cli.EXIT_OK
    assert len(job_rows(home)) == 2


def test_logged_out_run_stops_with_blocked(home, fake_browser, monkeypatch, capsys):
    def boom(*a, **k):
        raise BlockedError(SessionResult(SessionStatus.NOT_LOGGED_IN, "login page shown", "u"))

    monkeypatch.setattr(cli_linkedin, "scan_saved_jobs", boom)
    assert cli.main(["saved-jobs"]) == cli.EXIT_BLOCKED
    assert "BLOCKED: not logged in" in capsys.readouterr().out
    assert last_run_status(home) == "blocked"
    assert not home.lock_file.exists()


def test_scan_error_is_a_clean_failure(home, fake_browser, monkeypatch, capsys):
    def boom(*a, **k):
        raise ScanError("could not find the 'Saved' tab")

    monkeypatch.setattr(cli_linkedin, "scan_saved_jobs", boom)
    assert cli.main(["saved-jobs"]) == cli.EXIT_ERROR
    assert "Saved' tab" in capsys.readouterr().err
    assert last_run_status(home) == "failed"


def test_stop_file_halts_saved_jobs(home, fake_browser, monkeypatch):
    cli.main(["stop"])
    monkeypatch.setattr(cli_linkedin, "scan_saved_jobs", scan_returning([job(1)], 1))
    assert cli.main(["saved-jobs"]) == cli.EXIT_STOPPED
    assert job_rows(home) == []


def test_jobs_listing_and_stats(home, fake_browser, monkeypatch, capsys):
    cli.main(["init"])
    monkeypatch.setattr(
        cli_linkedin, "scan_saved_jobs", scan_returning([job(1), job(2, easy=True)], 2)
    )
    cli.main(["saved-jobs"])
    capsys.readouterr()
    assert cli.main(["jobs"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "Role 1" in out and "(2 shown)" in out
    assert cli.main(["jobs", "--stats", "--json"]) == cli.EXIT_OK
    stats = json.loads(capsys.readouterr().out)
    assert stats["total"] == 2 and stats["easy_apply"] == 1
    assert stats["states"] == {"DISCOVERED": 1, "SKIPPED_EASY_APPLY": 1}


def test_jobs_without_db(home, capsys):
    assert cli.main(["jobs"]) == cli.EXIT_ERROR


def seeded(home, fake_browser, monkeypatch, n=3):
    monkeypatch.setattr(
        cli_linkedin, "scan_saved_jobs", scan_returning([job(i) for i in range(n)], n)
    )
    cli.main(["saved-jobs"])


def test_resolve_apply_dry_run_then_click(home, fake_browser, monkeypatch, capsys):
    seeded(home, fake_browser, monkeypatch)
    seen = []

    def fake_resolve(context, page, job_id, budget, ctx, *, click, **kw):
        seen.append((job_id, click))
        if click:
            return apply_nav.Resolution(
                apply_nav.RESOLVED, "external", f"https://jobs.lever.co/a/{job_id}", "lever"
            )
        return apply_nav.Resolution(apply_nav.DRY_RUN_EXTERNAL, "external", detail="would click")

    monkeypatch.setattr(cli_linkedin.apply_nav, "resolve_apply", fake_resolve)
    assert cli.main(["resolve-apply", "--limit", "2"]) == cli.EXIT_OK
    assert all(click is False for _, click in seen) and len(seen) == 2
    assert all(r["employer_url"] is None for r in job_rows(home))
    assert "DRY RUN" in capsys.readouterr().out

    seen.clear()
    assert cli.main(["resolve-apply", "--limit", "2", "--click"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "LIVE" in out and "Did you apply?" in out
    rows = job_rows(home)
    assert sum(r["employer_url"] is not None for r in rows) == 2
    assert {r["ats"] for r in rows if r["ats"]} == {"lever"}

    # re-run only touches the remaining unresolved job (idempotent)
    seen.clear()
    cli.main(["resolve-apply", "--click"])
    assert len(seen) == 1


def test_resolve_apply_failure_exit_code_and_easy_apply_skip(
    home, fake_browser, monkeypatch, capsys
):
    seeded(home, fake_browser, monkeypatch, n=2)
    outcomes = iter(
        [
            apply_nav.Resolution(apply_nav.EASY_APPLY, "easy_apply", detail="Easy Apply"),
            apply_nav.Resolution(apply_nav.NO_NAVIGATION, "external", detail="stayed on LinkedIn"),
        ]
    )
    monkeypatch.setattr(cli_linkedin.apply_nav, "resolve_apply", lambda *a, **k: next(outcomes))
    assert cli.main(["resolve-apply", "--click"]) == cli.EXIT_ERROR
    rows = job_rows(home)
    assert rows[0]["state"] == "SKIPPED_EASY_APPLY" and rows[0]["apply_type"] == "easy_apply"
    assert rows[1]["resolve_status"] == "no_navigation" and rows[1]["resolve_error"]


def test_resolve_apply_blocked_mid_run(home, fake_browser, monkeypatch, capsys):
    seeded(home, fake_browser, monkeypatch)

    def boom(*a, **k):
        raise BlockedError(SessionResult(SessionStatus.BLOCKED, "challenge page", "u"))

    monkeypatch.setattr(cli_linkedin.apply_nav, "resolve_apply", boom)
    assert cli.main(["resolve-apply"]) == cli.EXIT_BLOCKED
    assert last_run_status(home) == "blocked"


def test_resolve_apply_nothing_to_do(home, fake_browser, capsys):
    cli.main(["init"])
    assert cli.main(["resolve-apply"]) == cli.EXIT_OK
    assert "nothing to do" in capsys.readouterr().out
