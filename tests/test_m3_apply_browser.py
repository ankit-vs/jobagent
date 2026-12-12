"""v0.9.0 in real headless Chrome on SYNTHETIC pages (watch, 'Did you apply?', CAPTCHA, dropdowns).

Opt-in: JOBAGENT_BROWSER_TESTS=1 pytest tests/test_m3_apply_browser.py. Real employer and LinkedIn
pages are verified live by the user; these prove the mechanics only.
"""

import os

import pytest

from jobagent.doctor import find_chrome

pytestmark = pytest.mark.skipif(
    os.environ.get("JOBAGENT_BROWSER_TESTS") != "1" or not find_chrome(),
    reason="set JOBAGENT_BROWSER_TESTS=1 (and have Chrome) to run browser tests",
)

from jobagent.browser.did_you_apply import answer_yes, has_captcha  # noqa: E402
from jobagent.browser.form_values import changed_dropdowns, dropdown_fingerprint  # noqa: E402
from jobagent.engine import submission  # noqa: E402

FORM = """<html><head><title>Apply to Acme</title></head><body><h1>Apply</h1>
<form onsubmit="return false">
<input name=a><input name=b><input name=c><input type=hidden name=h value=1>
<textarea name=d></textarea>
<button id=go onclick="document.body.innerHTML='<h1>Thank you for applying</h1><p>We have received your application.</p>'">Submit application</button>
</form></body></html>"""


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


def test_snapshot_counts_visible_controls_only(pg):
    pg.set_content(FORM)
    s = submission.snapshot(pg)
    assert s is not None and s.controls == 4  # 3 inputs + textarea; hidden input not counted
    assert submission.detect(s).status == "pending"


def test_watch_sees_the_page_change_after_the_user_submits(pg):
    pg.set_content(FORM)
    clicks = []

    def pressed(_s):  # stands in for the user: press Submit on the second poll
        if len(clicks) == 1:
            pg.click("#go")
        clicks.append(1)
        return False

    res = submission.watch(lambda: [pg], pressed=pressed, interval=0, max_seconds=30)
    assert res.ended == "confirmed"
    assert res.verdict.status == "confirmed" and res.verdict.matched


def test_watch_after_user_closes_chrome_reports_closed(pg):
    pg.set_content(FORM)

    def pressed(_s):
        pg.close()
        return False

    res = submission.watch(lambda: [pg], pressed=pressed, interval=0, max_seconds=30)
    assert res.ended == "closed" and res.verdict.status == "pending"


DIALOG = """<html><body><div role="dialog" id="d"><h2>Did you apply?</h2>
<button id=no onclick="document.getElementById('d').remove()">No, I didn't</button>
<button id=yes onclick="window.__yes=1;document.getElementById('d').remove()">Yes</button>
</div></body></html>"""


def test_answer_yes_clicks_only_yes_and_needs_the_dialog_to_close(pg):
    pg.set_content(DIALOG)
    res = answer_yes(pg)
    assert res.status == "answered" and pg.evaluate("window.__yes") == 1


def test_answer_yes_no_prompt_clicks_nothing(pg):
    pg.set_content("<html><body><button id=yes onclick='window.__yes=1'>Yes</button></body></html>")
    res = answer_yes(pg)
    assert res.status == "no_prompt" and pg.evaluate("window.__yes||0") == 0


def test_answer_yes_dialog_that_stays_open_is_a_failure(pg):
    pg.set_content(
        DIALOG.replace("document.getElementById('d').remove()", "window.__yes=1", 2).replace(
            "window.__yes=1;window.__yes=1", "window.__yes=1"
        )
    )
    res = answer_yes(pg)
    assert res.status == "failed"


def test_captcha_detection(pg):
    pg.set_content("<div class='g-recaptcha' style='width:304px;height:78px'>x</div>")
    assert has_captcha(pg)
    pg.set_content(
        "<div class='grecaptcha-badge'><div class='g-recaptcha' "
        "style='width:256px;height:60px'></div></div>"
    )
    assert not has_captcha(pg)
    pg.set_content("<p>nothing here</p>")
    assert not has_captcha(pg)


def test_dropdown_fingerprint_is_read_only_and_detects_a_reset(pg):
    pg.set_content("""<label>Country <select id=c><option>Select...</option>
<option selected>India</option></select></label>
<div><input role=combobox aria-label="Gender" value="Male"></div>""")
    before = dropdown_fingerprint(pg)
    assert any(v == "India" for v in before.values()) and any(v == "Male" for v in before.values())
    assert changed_dropdowns(before, dropdown_fingerprint(pg)) == []  # reading changes nothing
    pg.evaluate("document.getElementById('c').selectedIndex = 0")
    changed = changed_dropdowns(before, dropdown_fingerprint(pg))
    assert changed and changed[0][1] == "India" and changed[0][2] == "Select..."


# -- the whole `agent apply` attempt on a synthetic Greenhouse-like form ------------------------

import io  # noqa: E402
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from jobagent import cli_apply  # noqa: E402
from jobagent.browser.budget import PageBudget  # noqa: E402
from jobagent.browser.pacing import Pacer  # noqa: E402
from jobagent.config import Config  # noqa: E402
from jobagent.runctx import RunContext  # noqa: E402
from m3_data import empty_bank, make_profile  # noqa: E402

BOARD = (Path(__file__).parent / "fixtures" / "forms" / "greenhouse_board.html").read_text()
THANKS = (
    "<script>document.getElementById('submit').addEventListener('click',()=>{"
    "document.body.innerHTML='<h1>Thank you for applying</h1><p>We have received your "
    "application.</p>';});</script></body>"
)
PAGES = {
    "/job": b"<html><body><h1>Senior AI Engineer</h1><a href='/form'>Apply</a></body></html>",
    "/form": BOARD.replace("</body>", THANKS).encode(),
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path.split("?")[0])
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


class Tty(io.StringIO):
    def isatty(self):
        return True


def _attempt(pg, server, tmp_path, home, conn, press, stdin="", mode="manual"):
    now = "2026-11-27T00:00:00+00:00"
    url = f"http://127.0.0.1:{server}/job"
    conn.execute(
        "INSERT INTO jobs(id, linkedin_job_id, state, first_seen_at, last_seen_at, created_at,"
        " updated_at, country, employer_url) VALUES (1,'111','READY',?,?,?,?,'India',?)",
        (now, now, now, now, url),
    )
    job = dict(conn.execute("SELECT * FROM jobs WHERE id=1").fetchone())
    args = SimpleNamespace(
        ask=False,
        learn=False,
        ai=False,
        any_host=False,
        plan_only=False,
        job_id=["111"],
        timeout=1.0,
        no_linkedin=True,
        country=None,
        no_resume=True,
        show_prompt=False,
    )
    cfg = Config(mode=mode)
    cli_apply.PRESS = press
    try:
        with RunContext(home, "apply-test") as ctx:
            row = cli_apply._attempt_one(
                ctx,
                pg.context,
                pg,
                job,
                1,
                1,
                make_profile(tmp_path),
                empty_bank(tmp_path),
                args,
                None,
                cfg,
                Pacer.fast(),
                PageBudget(10),
            )
    finally:
        from jobagent.engine import submission as sub

        cli_apply.PRESS = sub.enter_pressed
    state = conn.execute("SELECT state, state_reason FROM jobs WHERE id=1").fetchone()
    att = conn.execute("SELECT * FROM attempts ORDER BY id DESC").fetchone()
    return row, state, att


def test_apply_user_submits_and_page_confirms(pg, server, tmp_path, home, conn, monkeypatch):
    n = []

    def press(_s):
        if not n:
            pg.click("#submit")
            n.append(1)
        return False

    row, state, att = _attempt(pg, server, tmp_path, home, conn, press)
    assert state["state"] == "VERIFIED" and att["outcome"] == "verified"
    assert att["ended_at"] and att["evidence_path"] and Path(att["evidence_path"]).exists()
    assert row[3] == "verified"


def test_apply_enter_without_submit_then_no(pg, server, tmp_path, home, conn, monkeypatch):
    monkeypatch.setattr("sys.stdin", Tty("n\n"))
    row, state, att = _attempt(pg, server, tmp_path, home, conn, lambda s: True)
    assert state["state"] in ("IN_PROGRESS", "PENDING_INFORMATION")
    assert att["outcome"] in ("not_submitted", "pending_information")
    assert att["ended_at"] and "not submitted" in att["reason"]


def test_apply_user_says_yes_but_page_unclear_is_submitted_unverified(
    pg, server, tmp_path, home, conn, monkeypatch
):
    monkeypatch.setattr("sys.stdin", Tty("y\n"))
    row, state, att = _attempt(pg, server, tmp_path, home, conn, lambda s: True)
    assert state["state"] == "SUBMITTED_UNVERIFIED" and att["outcome"] == "submitted_unverified"


def test_apply_automatic_mode_stops_at_consent_boxes(pg, server, tmp_path, home, conn):
    # if the form has no consent box the attempt proceeds to the watch (here: Enter, no stdin)
    row, state, att = _attempt(pg, server, tmp_path, home, conn, lambda s: True, mode="automatic")
    assert att["ended_at"] and att["outcome"] in ("blocked", "not_submitted", "pending_information")


def test_confirm_on_linkedin_uses_the_open_tab_and_answers_yes(pg, home, conn):
    pg.set_content(DIALOG)
    now = "2026-11-27T00:00:00+00:00"
    conn.execute(
        "INSERT INTO jobs(id, linkedin_job_id, state, first_seen_at, last_seen_at, created_at,"
        " updated_at) VALUES (1,'111','VERIFIED',?,?,?,?)",
        (now, now, now, now),
    )
    job = dict(conn.execute("SELECT * FROM jobs WHERE id=1").fetchone())
    with RunContext(home, "t") as ctx:
        st, why = cli_apply.confirm_on_linkedin(
            ctx, pg.context, ctx.conn, job, PageBudget(10), Pacer.fast(), pg
        )
    assert st == "answered", why
    assert (
        conn.execute("SELECT state FROM jobs WHERE id=1").fetchone()["state"] == "LINKEDIN_UPDATED"
    )


# -- embedded Greenhouse board on a careers page (v0.9.5) -------------------------------------

_BOARD = """<html><body><h1>Application</h1><form onsubmit="return false">
<label>First Name<input name=f></label><label>Email<input type=email name=e></label>
<label>Last Name<input name=l></label><input type=file>
<button id=go onclick="document.body.innerHTML='<h1>Thank you for applying</h1>'">Submit</button>
</form></body></html>"""
_CAREERS = """<html><body><header><a href=/login>Sign in</a> <input placeholder=Search></header>
<h1>Senior Engineer</h1><button>Apply</button>
<script>setTimeout(()=>{const f=document.createElement('iframe');
f.src='https://job-boards.greenhouse.io/embed/job_app?for=x&token=1';
document.body.appendChild(f);},2500);</script></body></html>"""


def _route_board(pg):
    pg.route(
        "https://job-boards.greenhouse.io/**",
        lambda r: r.fulfill(status=200, content_type="text/html", body=_BOARD),
    )
    pg.route(
        "https://careers.example.com/**",
        lambda r: r.fulfill(status=200, content_type="text/html", body=_CAREERS),
    )


def test_greenhouse_adapter_waits_for_the_embedded_board(pg):
    from jobagent.ats.greenhouse import GreenhouseAdapter

    _route_board(pg)
    pg.goto("https://careers.example.com/jobs?gh_jid=123")
    ad = GreenhouseAdapter()
    assert ad.target(pg) is pg  # nothing yet
    ad.wait_for_form(pg, seconds=12)
    tgt = ad.target(pg)
    assert tgt is not pg and "greenhouse.io" in tgt.url


def test_snapshot_reads_the_confirmation_inside_the_iframe(pg):
    from jobagent.ats.greenhouse import GreenhouseAdapter

    _route_board(pg)
    pg.goto("https://careers.example.com/jobs?gh_jid=123")
    ad = GreenhouseAdapter()
    ad.wait_for_form(pg, seconds=12)
    before = submission.snapshot(pg)
    assert before is not None and before.controls >= 3
    ad.target(pg).click("#go")
    after = submission.snapshot(pg)
    assert after is not None and submission.detect(after).status == "confirmed"
