"""M3 form engine in real headless Chrome against the SYNTHETIC Greenhouse-like page.

Opt-in (needs Google Chrome): JOBAGENT_BROWSER_TESTS=1 pytest tests/test_m3_browser.py
These prove the executor mechanics only; real Greenhouse boards are verified live by the user.
"""

import argparse
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from jobagent.doctor import find_chrome

pytestmark = pytest.mark.skipif(
    os.environ.get("JOBAGENT_BROWSER_TESTS") != "1" or not find_chrome(),
    reason="set JOBAGENT_BROWSER_TESTS=1 (and have Chrome) to run browser tests",
)

from jobagent import cli_form, repo  # noqa: E402
from jobagent.browser.pacing import Pacer  # noqa: E402
from jobagent.engine import ufe  # noqa: E402
from jobagent.engine.values import JobContext  # noqa: E402
from jobagent.runctx import RunContext  # noqa: E402
from m3_data import empty_bank, make_profile  # noqa: E402

HTML = (Path(__file__).parent / "fixtures" / "forms" / "greenhouse_board.html").read_bytes()
DETAILS = b"<html><body><h1>Senior AI Engineer</h1><a href='/form'>Apply</a></body></html>"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        body = {"/form": HTML, "/job": DETAILS}.get(path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body or b"")

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="chrome", headless=True)
        yield b
        b.close()


@pytest.fixture
def pg(browser):
    context = browser.new_context(viewport={"width": 1000, "height": 900})
    page = context.new_page()
    yield page
    context.close()


JOB = JobContext(country="India", title="Senior AI Engineer")


def counters(page):
    return page.evaluate("[window.__submitted||0, window.__autofill||0]")


def test_dry_run_fills_verifies_and_never_submits(pg, server, tmp_path):
    prof, bank = make_profile(tmp_path), empty_bank(tmp_path)
    pg.goto(f"http://127.0.0.1:{server}/form")
    a, res = ufe.run_page(pg, pg, prof, bank, JOB, execute=True)
    assert a.kind == "application_form" and not a.problems
    st = ufe.summarize_results(res)
    assert st.get("verified", 0) >= 8
    assert st.get("mismatch", 0) == 0 and st.get("failed", 0) == 0
    assert counters(pg) == [0, 0]  # Submit and "Autofill my application" were never clicked
    assert pg.input_value("input[name='first_name']") == "Test"


def test_plan_only_types_nothing(pg, server, tmp_path):
    pg.goto(f"http://127.0.0.1:{server}/form")
    a, res = ufe.run_page(pg, pg, make_profile(tmp_path), empty_bank(tmp_path), JOB, execute=False)
    assert res == [] and a.kind == "application_form"
    assert pg.input_value("input[name='first_name']") == ""
    assert counters(pg) == [0, 0]


def test_rerun_is_idempotent(pg, server, tmp_path):
    prof, bank = make_profile(tmp_path), empty_bank(tmp_path)
    pg.goto(f"http://127.0.0.1:{server}/form")
    _, r1 = ufe.run_page(pg, pg, prof, bank, JOB, execute=True)
    pg.goto(f"http://127.0.0.1:{server}/form")
    _, r2 = ufe.run_page(pg, pg, prof, bank, JOB, execute=True)
    assert [(r.fid, r.status) for r in r1] == [(r.fid, r.status) for r in r2]
    # filling again on the SAME page must not duplicate text or break verification
    _, r3 = ufe.run_page(pg, pg, prof, bank, JOB, execute=True)
    assert ufe.summarize_results(r3).get("mismatch", 0) == 0
    assert pg.input_value("input[name='first_name']") == "Test"


def test_stop_file_halts_the_executor(pg, server, tmp_path, home):
    from jobagent.runctx import StopRequested

    pg.goto(f"http://127.0.0.1:{server}/form")
    with RunContext(home, "t") as ctx:
        home.stop_file.touch()
        with pytest.raises(StopRequested):
            ufe.run_page(pg, pg, make_profile(tmp_path), empty_bank(tmp_path), JOB, execute=True,
                         check_stop=ctx.check_stop)  # fmt: skip
    assert counters(pg) == [0, 0]


def args(**kw):
    base = dict(any_host=True, plan_only=False, pause=False, slow=False, country=None,
                ask=False, learn=False, no_hold=False)  # fmt: skip
    base.update(kw)
    return argparse.Namespace(**base)


def test_one_form_end_to_end_persists_log_and_questions(pg, server, tmp_path, home, conn):
    now = "2026-11-27T00:00:00+00:00"
    conn.execute(
        "INSERT INTO jobs(id, linkedin_job_id, state, first_seen_at, last_seen_at, created_at,"
        " updated_at, country) VALUES (1,'111','READY',?,?,?,?,'India')", (now, now, now, now))  # fmt: skip
    conn.commit()
    prof, bank = make_profile(tmp_path), empty_bank(tmp_path)
    job = {"id": 1, "linkedin_job_id": "111", "title": "Senior AI Engineer", "country": "India"}
    url = f"http://127.0.0.1:{server}/job"  # details page: the adapter clicks 'Apply' once
    for _ in range(2):  # re-run must not duplicate questions
        with RunContext(home, "t") as ctx:
            ok = cli_form._one_form(ctx, pg, job | {"employer_url": url}, url, "127.0.0.1", prof,
                                    bank, args(), None, Pacer.fast(), 1)  # fmt: skip
            assert ok
            assert list((ctx.run_dir / "forms").glob("fill-*.json"))
    n_fields = conn.execute("SELECT COUNT(*) FROM form_fields").fetchone()[0]
    assert n_fields > 0
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM form_fields WHERE detail LIKE '%test.person%'"
        ).fetchone()[0]
        == 0
    )  # typed values are never logged
    qs = repo.open_questions(conn)
    assert len({q["label_key"] for q in qs}) == len(qs)
    assert counters(pg) == [0, 0]


def test_ask_second_pass_types_only_the_answered_field(pg, server, tmp_path):
    from jobagent.engine.learn import askable, merge_results
    from jobagent.engine.options import norm

    prof, bank = make_profile(tmp_path), empty_bank(tmp_path)
    pg.goto(f"http://127.0.0.1:{server}/form")
    a, r1 = ufe.run_page(pg, pg, prof, bank, JOB, execute=True)
    why = "Why do you want to work at Acme?*"
    items = [i for i in askable(a, r1) if i.label.startswith("Why do you want")]
    assert items and pg.input_value("#q_why") == ""
    pg.fill("input[name='first_name']", "Edited by hand")  # a second pass must not touch it
    # the real form re-renders after the first fill (19 -> 18 fields): positions shift
    pg.evaluate("document.querySelector('#cover_letter').closest('.field').remove()")
    typed = {norm(items[0].label): "Because the work is interesting."}
    a2, r2 = ufe.run_page(pg, pg, prof, bank, JOB, execute=True, session=typed,
                          only_labels=set(typed))  # fmt: skip
    assert [r.label for r in r2] == [items[0].label] and r2[0].status == "verified"
    assert pg.input_value("#q_why") == "Because the work is interesting."
    assert pg.input_value("input[name='first_name']") == "Edited by hand"
    assert counters(pg) == [0, 0]
    merged = merge_results(r1, r2, a.fields)
    assert len(merged) == len(r1) and why


def test_learn_reads_hand_typed_values_and_saves_after_confirmation(
    pg, server, tmp_path, monkeypatch
):
    import io

    from jobagent import cli_interactive
    from jobagent.browser.form_extract import extract
    from jobagent.browser.form_values import read_values
    from jobagent.engine.fields import fields_from_data
    from jobagent.engine.learn import learn_candidates
    from jobagent.engine.ufe import _drop_companions

    class Tty(io.StringIO):
        def isatty(self):
            return True

    prof, bank = make_profile(tmp_path), empty_bank(tmp_path)
    pg.goto(f"http://127.0.0.1:{server}/form")
    a, r1 = ufe.run_page(pg, pg, prof, bank, JOB, execute=True)
    pg.evaluate("document.querySelector('#cover_letter').closest('.field').remove()")  # re-render
    pg.fill("#q_why", "I like the mission.")  # typed by the user in the browser
    fresh = _drop_companions(fields_from_data(extract(pg)))
    vals = read_values(pg, fresh)
    assert "I like the mission." in vals.values()
    assert any(i.label.startswith("Why do you want") for i, _ in learn_candidates(fresh, vals, r1))
    # nothing is read or saved before the user presses Enter and says yes
    assert bank.find_by_label("Why do you want to work at Acme?") is None
    monkeypatch.setattr("sys.stdin", Tty("\ny\n"))  # Enter (done in browser), then 'y' save
    n = cli_interactive.learn_from_browser(pg, a, r1, bank)
    assert n == 1
    hit = bank.find_by_label("Why do you want to work at Acme?")
    assert hit and hit[1]["value"] == "I like the mission." and hit[1]["source"] == "terminal"


def test_one_form_with_ask_types_the_terminal_answer_and_remembers_it(
    pg, server, tmp_path, home, conn, monkeypatch
):
    import io

    class Tty(io.StringIO):
        def isatty(self):
            return True

    now = "2026-11-27T00:00:00+00:00"
    conn.execute(
        "INSERT INTO jobs(id, linkedin_job_id, state, first_seen_at, last_seen_at, created_at,"
        " updated_at, country) VALUES (1,'111','READY',?,?,?,?,'India')", (now, now, now, now))  # fmt: skip
    conn.commit()
    prof, bank = make_profile(tmp_path), empty_bank(tmp_path)
    job = {"id": 1, "linkedin_job_id": "111", "title": "Senior AI Engineer", "country": "India"}
    url = f"http://127.0.0.1:{server}/job"
    # the required 'Why do you want...' textarea comes first: paragraph, '.', Enter = save; rest skipped
    monkeypatch.setattr("sys.stdin", Tty("Because I like it.\n.\n\n" + "\n" * 40))
    with RunContext(home, "t") as ctx:
        ok = cli_form._one_form(ctx, pg, job | {"employer_url": url}, url, "127.0.0.1", prof,
                                bank, args(ask=True), None, Pacer.fast(), 1)  # fmt: skip
        assert ok
    assert pg.input_value("#q_why") == "Because I like it."
    hit = bank.find_by_label("Why do you want to work at Acme?")
    assert hit and hit[1]["value"] == "Because I like it."
    assert counters(pg) == [0, 0]
