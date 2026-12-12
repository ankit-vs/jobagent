"""Scanner / apply-navigation tests in real headless Chrome against SYNTHETIC local pages.

Opt-in (needs Google Chrome): JOBAGENT_BROWSER_TESTS=1 pytest tests/test_scanner_browser.py
"""

import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jobagent.doctor import find_chrome

pytestmark = pytest.mark.skipif(
    os.environ.get("JOBAGENT_BROWSER_TESTS") != "1" or not find_chrome(),
    reason="set JOBAGENT_BROWSER_TESTS=1 (and have Chrome) to run browser tests",
)

import synthetic_pages as sp  # noqa: E402
from jobagent.browser import apply_nav  # noqa: E402
from jobagent.browser.budget import BudgetExceeded, PageBudget  # noqa: E402
from jobagent.browser.common import BlockedError, dismiss_did_you_apply  # noqa: E402
from jobagent.browser.pacing import Pacer  # noqa: E402
from jobagent.browser.saved_jobs import ScanError, scan_saved_jobs  # noqa: E402
from jobagent.runctx import RunContext  # noqa: E402

PAGES: dict[str, str] = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/status/"):  # /status/429 etc: respond with that HTTP status
            self.send_response(int(path.rsplit("/", 1)[1]))
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html>throttled</html>")
            return
        html = PAGES.get(path)
        self.send_response(200 if html is not None else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((html or "<html>not found</html>").encode())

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
    context = browser.new_context(viewport={"width": 1000, "height": 700})
    page = context.new_page()
    yield context, page
    context.close()


def scan(page, home, port, path, **kw):
    PAGES.setdefault(path, "")
    with RunContext(home, "t") as ctx:
        return scan_saved_jobs(
            page, PageBudget(200), ctx,
            tracker_url=f"http://127.0.0.1:{port}{path}", host_suffix="127.0.0.1",
            pacer=Pacer.fast(), **kw,
        )  # fmt: skip


def check_all(res, total, base=1000000000):
    assert len(res.jobs) == total
    assert [j.linkedin_job_id for j in res.jobs] == sorted({j.linkedin_job_id for j in res.jobs})
    first = res.jobs[0]
    assert first.linkedin_job_id == str(base) and first.title == "Role 0"
    assert first.company == "Company 0" and first.location == "City 0, India"
    assert first.easy_apply is True  # i % 5 == 0 pages flag easy apply on 0,5,10...


def test_show_more_loading(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.show_more_page(25)
    res = scan(pg[1], home, server, "/jobs-tracker/")
    check_all(res, 25)
    assert res.complete and res.expected == 25
    assert sum(j.easy_apply for j in res.jobs) == 5


def test_pagination_next_button(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.paginated_page(25)
    res = scan(pg[1], home, server, "/jobs-tracker/")
    assert len(res.jobs) == 25 and res.complete
    assert res.jobs[0].title == "Role 0" and res.jobs[-1].title == "Role 24"


def test_infinite_scroll(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.infinite_scroll_page(30)
    res = scan(pg[1], home, server, "/jobs-tracker/")
    assert len(res.jobs) == 30 and res.complete


def test_count_mismatch_is_reported_incomplete(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.show_more_page(25, shown_total=40)
    res = scan(pg[1], home, server, "/jobs-tracker/")
    assert len(res.jobs) == 25 and res.expected == 40
    assert res.complete is False


def test_limit_stops_early(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.show_more_page(25)
    res = scan(pg[1], home, server, "/jobs-tracker/", limit=5)
    assert 5 <= len(res.jobs) <= 10 and not res.complete


def test_clicks_saved_tab_and_never_reads_applied_tab(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.tab_switch_page(clickable=True)
    res = scan(pg[1], home, server, "/jobs-tracker/")
    assert len(res.jobs) == 6
    assert all(j.linkedin_job_id.startswith("1000") for j in res.jobs)


def test_refuses_when_saved_tab_cannot_be_confirmed(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.tab_switch_page(clickable=False)
    with pytest.raises(ScanError, match="could not confirm the Saved tab"):
        scan(pg[1], home, server, "/jobs-tracker/")


def test_no_rows_is_an_error_not_an_empty_success(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.empty_saved_page()
    with pytest.raises(ScanError, match="no job links"):
        scan(pg[1], home, server, "/jobs-tracker/")


def test_logged_out_login_page_blocks(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.login_page()
    with pytest.raises(BlockedError) as e:
        scan(pg[1], home, server, "/jobs-tracker/")
    assert e.value.result.status.value == "NOT_LOGGED_IN"


def test_redirect_to_login_path_blocks(server, pg, home):
    PAGES["/login"] = sp.login_page()
    with pytest.raises(BlockedError):
        scan(pg[1], home, server, "/login")


def test_budget_is_enforced(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.paginated_page(40)
    with RunContext(home, "t") as ctx, pytest.raises(BudgetExceeded):
        scan_saved_jobs(
            pg[1], PageBudget(2), ctx, tracker_url=f"http://127.0.0.1:{server}/jobs-tracker/",
            host_suffix="127.0.0.1", pacer=Pacer.fast(),
        )  # fmt: skip


def test_stop_file_interrupts_scan(server, pg, home):
    from jobagent.runctx import StopRequested

    PAGES["/jobs-tracker/"] = sp.show_more_page(25)
    with RunContext(home, "t") as ctx:
        home.stop_file.touch()
        with pytest.raises(StopRequested):
            scan_saved_jobs(
                pg[1], PageBudget(50), ctx, tracker_url=f"http://127.0.0.1:{server}/jobs-tracker/",
                host_suffix="127.0.0.1", pacer=Pacer.fast(),
            )  # fmt: skip


def test_did_you_apply_dialog_is_dismissed_not_answered(server, pg):
    _, page = pg
    PAGES["/dya"] = sp.did_you_apply_dialog()
    page.goto(f"http://127.0.0.1:{server}/dya")
    assert dismiss_did_you_apply(page) is True
    assert page.locator("#d").count() == 0
    assert dismiss_did_you_apply(page) is False


# --- apply navigation ----------------------------------------------------------------------------


def resolve(server, pg, home, kind, click=True, job="1000000001", employer_html=None):
    context, page = pg
    PAGES[f"/jobs/view/{job}/"] = sp.job_page(
        kind, f"http://localhost:{server}/employer/greenhouse"
    )
    PAGES["/employer/greenhouse"] = (
        employer_html or "<html><body>Employer application form</body></html>"
    )
    with RunContext(home, "t") as ctx:
        return apply_nav.resolve_apply(
            context, page, job, PageBudget(20), ctx, click=click, pacer=Pacer.fast(),
            job_url=f"http://127.0.0.1:{server}/jobs/view/{job}/", host_suffix="127.0.0.1",
        )  # fmt: skip


def test_easy_apply_is_detected_and_never_clicked(server, pg, home):
    res = resolve(server, pg, home, "easy")
    assert res.status == apply_nav.EASY_APPLY and res.apply_type == "easy_apply"
    assert res.employer_url is None


def test_dry_run_detects_external_without_clicking(server, pg, home):
    res = resolve(server, pg, home, "external_new_tab", click=False)
    assert res.status == apply_nav.DRY_RUN_EXTERNAL and res.employer_url is None
    assert len(pg[0].pages) == 1


def test_external_apply_new_tab_captures_url_and_closes_tab(server, pg, home):
    res = resolve(server, pg, home, "external_new_tab")
    assert res.status == apply_nav.RESOLVED
    assert res.employer_url == f"http://localhost:{server}/employer/greenhouse"
    assert res.apply_type == "external"
    assert len(pg[0].pages) == 1  # the employer tab was closed again


def test_external_apply_same_tab_navigation(server, pg, home):
    res = resolve(server, pg, home, "external_same_tab")
    assert res.status == apply_nav.RESOLVED
    assert res.employer_url.endswith("/employer/greenhouse")


def test_click_with_no_navigation_is_reported(server, pg, home, monkeypatch):
    res = resolve(server, pg, home, "external_nothing")
    assert res.status == apply_nav.NO_NAVIGATION


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        ("none", apply_nav.NO_APPLY_BUTTON),
        ("closed", apply_nav.CLOSED),
        ("applied", apply_nav.ALREADY_APPLIED),
    ],
)
def test_other_job_page_states(server, pg, home, kind, status):
    assert resolve(server, pg, home, kind).status == status


def test_logged_out_job_page_blocks(server, pg, home):
    context, page = pg
    PAGES["/login"] = sp.login_page()
    with RunContext(home, "t") as ctx, pytest.raises(BlockedError):
        apply_nav.resolve_apply(
            context, page, "1", PageBudget(5), ctx, click=False, pacer=Pacer.fast(),
            job_url=f"http://127.0.0.1:{server}/login", host_suffix="127.0.0.1",
        )  # fmt: skip


@pytest.mark.parametrize("status", [429, 999])
def test_throttle_status_stops_with_blocked(server, pg, home, status):
    with RunContext(home, "t") as ctx, pytest.raises(BlockedError, match="rate limited"):
        scan_saved_jobs(
            pg[1], PageBudget(10), ctx, tracker_url=f"http://127.0.0.1:{server}/status/{status}",
            host_suffix="127.0.0.1", pacer=Pacer.fast(),
        )  # fmt: skip


def test_real_linkedin_style_tabs_and_glued_cards(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.linkedin_like_page("Saved", 12)
    res = scan(pg[1], home, server, "/jobs-tracker/")
    assert len(res.jobs) == 12 and res.complete and res.expected == 12
    assert res.jobs[0].title == "Role 0" and res.jobs[0].company == "Company 0"
    assert res.jobs[0].location == "City 0 (Hybrid)"


def test_real_linkedin_style_clicks_saved_pill_when_applied_active(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.linkedin_like_page("Applied", 12)
    res = scan(pg[1], home, server, "/jobs-tracker/")
    assert len(res.jobs) == 12 and all(j.linkedin_job_id.startswith("1000") for j in res.jobs)


def test_logged_out_page_without_redirect_is_blocked_not_a_selector_error(server, pg, home):
    # seen live: a fresh profile gets the same URL with no tabs and no login redirect
    PAGES["/jobs-tracker/"] = sp.page(
        "<header><a>Sign in</a> <a>Join now</a></header><h1>Job tracker</h1>"
    )
    with pytest.raises(BlockedError):
        scan(pg[1], home, server, "/jobs-tracker/")


def test_signed_in_page_without_tabs_is_a_scan_error_with_snapshot_hint(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.page(
        "<nav>Home My Network Jobs Messaging Notifications Me</nav><h1>Job tracker</h1>"
    )
    with pytest.raises(ScanError):
        scan(pg[1], home, server, "/jobs-tracker/")


def test_employer_page_metadata_and_embedded_ats_are_observed(server, pg, home):
    html = (
        "<html><body><h1>Careers</h1><iframe src='https://boards.greenhouse.io/embed/job_app?for=x'>"
        "</iframe><form><input name=a><input type=file name=cv></form>"
        "<p>Sign in or create account to apply</p></body></html>"
    )
    res = resolve(server, pg, home, "external_new_tab", employer_html=html)
    assert res.status == apply_nav.RESOLVED
    assert res.ats == "greenhouse" and res.ats_source == "embedded"  # custom domain embedding GH
    site = res.site
    assert site["forms"] == 1 and site["file_inputs"] == 1 and site["login_hint"] is True
    assert site["embedded_ats"] == "greenhouse" and site["host"] == "localhost"
    assert "script_hosts" not in site and "?" not in site["path_shape"]


def test_plain_employer_page_stays_unknown(server, pg, home):
    res = resolve(server, pg, home, "external_new_tab")
    assert res.ats == "unknown" and res.ats_source == "unknown"
    assert res.site["forms"] == 0 and res.site["captcha"] is False


FORM_HTML = """<html><head><title>Apply</title></head><body><h1>Apply for Role</h1>
<form>
<label for=a>First name *</label><input id=a name=first required value="SECRETVALUE-123">
<label for=b>Email</label><input id=b type=email autocomplete=email>
<label for=c>Resume</label><input id=c type=file accept=".pdf">
<label for=d>Country</label><select id=d><option>Select</option><option>India</option><option>UK</option></select>
<fieldset><legend>Are you authorised to work here?</legend>
<label><input type=radio name=w value=y>Yes</label><label><input type=radio name=w value=n>No</label></fieldset>
<label><input type=checkbox name=t>I agree to the terms</label>
<textarea aria-label="Why us?"></textarea>
<button type=submit>Submit application</button></form>
<iframe src="https://www.google.com/recaptcha/api2/anchor"></iframe></body></html>"""


def test_form_snapshot_structure_only(server, pg, home):
    from jobagent.browser.form_snapshot import FORM_JS, render_text, summarize

    page = pg[1]
    PAGES["/apply"] = FORM_HTML
    page.goto(f"http://127.0.0.1:{server}/apply")
    data = page.evaluate(FORM_JS)
    data["summary"] = summarize(data)
    by_label = {c["label"]: c for c in data["controls"]}
    assert by_label["First name"]["required"] is True
    assert by_label["Resume"]["type"] == "file" and by_label["Resume"]["accept"] == ".pdf"
    assert by_label["Country"]["options"] == ["Select", "India", "UK"]
    grp = by_label["Are you authorised to work here?"]
    assert grp["type"] == "radio-group" and grp["options"] == ["Yes", "No"]
    assert by_label["Email"]["autocomplete"] == "email"
    assert by_label["Why us?"]["type"] == "textarea"
    assert data["captcha"] is True and "Submit application" in data["buttons"]
    blob = str(data) + render_text("x", data)
    assert "SECRETVALUE" not in blob  # values are never captured


def test_wait_rendered_spa(server, pg):
    from jobagent.browser.form_snapshot import wait_rendered

    PAGES["/spa"] = (
        "<html><body><div id=r></div><script>setTimeout(()=>{r.innerHTML="
        "'<input name=x>'},1500)</script></body></html>"
    )
    pg[1].goto(f"http://127.0.0.1:{server}/spa")
    assert wait_rendered(pg[1]) is True
    PAGES["/empty"] = "<html><body>nothing</body></html>"
    pg[1].goto(f"http://127.0.0.1:{server}/empty")
    assert wait_rendered(pg[1], timeout_s=1.0) is False


def _job_html(body: str, filler: int = 0) -> str:
    pad = "<p>nav item</p>" * filler
    return f"<html><body>{pad}{body}</body></html>"


def test_read_job_page_description_via_heading(server, pg):
    from jobagent.browser.job_page import read_job_page

    jd = "Build LLM systems in Python. " * 20
    PAGES["/jd1"] = _job_html(
        f"<main><section><h2>About the job</h2><div><p>{jd}</p></div></section>"
        "<section><h2>Similar jobs</h2><p>Other role at Other Co</p></section></main>"
    )
    pg[1].goto(f"http://127.0.0.1:{server}/jd1")
    facts = read_job_page(pg[1])
    assert facts.jd_status == "ok" and "Build LLM systems" in facts.description
    assert "Other role" not in facts.description and not facts.closed and not facts.applied


def test_read_job_page_known_container(server, pg):
    from jobagent.browser.job_page import read_job_page

    jd = "Lead the ML platform team and ship models. " * 15
    PAGES["/jd2"] = _job_html(f"<div id='job-details'>{jd}</div>")
    pg[1].goto(f"http://127.0.0.1:{server}/jd2")
    assert read_job_page(pg[1]).jd_status == "ok"


def test_closed_text_found_beyond_4000_chars(server, pg):
    from jobagent.browser.job_page import read_job_page

    PAGES["/closed"] = _job_html("<p>No longer accepting applications</p>", filler=900)
    pg[1].goto(f"http://127.0.0.1:{server}/closed")
    facts = read_job_page(pg[1])
    assert facts.closed and facts.jd_status == "empty"


def test_applied_page_and_empty_page(server, pg):
    from jobagent.browser.job_page import read_job_page

    PAGES["/applied"] = _job_html("<p>Applied 2 days ago</p><a>See application status</a>")
    pg[1].goto(f"http://127.0.0.1:{server}/applied")
    f = read_job_page(pg[1])
    assert f.applied and not f.closed
    PAGES["/blank"] = _job_html("<p>hello</p>")
    pg[1].goto(f"http://127.0.0.1:{server}/blank")
    assert read_job_page(pg[1]).jd_status == "empty"


def test_lazy_job_fetcher_reads_jd_closed_and_respects_budget(server, pg, home, monkeypatch):
    """The analyze fetcher: one page load per job, lazy browser, closed detection, budget stop."""
    from contextlib import contextmanager

    from jobagent import cli_m2
    from jobagent.browser import selectors as sel
    from jobagent.config import Config
    from jobagent.paths import ensure_dirs

    jd = "Build LLM systems in Python and PyTorch. " * 15
    PAGES["/jobs/view/111/"] = _job_html(f"<div id='job-details'>{jd}</div>")
    PAGES["/jobs/view/222/"] = _job_html("<p>No longer accepting applications</p>")
    PAGES["/jobs/view/333/"] = _job_html("<p>never reached</p>")
    monkeypatch.setattr(sel, "LINKEDIN_JOB_URL", f"http://127.0.0.1:{server}/jobs/view/{{job_id}}/")
    monkeypatch.setattr(cli_m2, "ensure_logged_in", lambda *a, **k: None)
    launched = []

    @contextmanager
    def fake_launch(cfg, paths):
        launched.append(1)
        yield pg[0]

    monkeypatch.setattr(cli_m2, "launch_agent_chrome", fake_launch)
    ensure_dirs(home)
    cfg = Config(max_linkedin_page_loads_per_run=2)
    with RunContext(home, "t") as ctx:
        f = cli_m2._LazyJobFetcher(cfg, home, ctx, slow=False)
        f.pacer = Pacer.fast()
        assert launched == []  # lazy: no browser until a description is needed
        rows = [{"linkedin_job_id": i} for i in ("111", "222", "333")]
        text, status, closed, applied = f(rows[0])
        assert status == "ok" and "Build LLM systems" in text and not closed
        assert f(rows[1])[2] is True  # closed
        assert f(rows[2])[1] == "not_fetched"  # per-run budget of 2 loads reached
        assert f.exhausted and launched == [1]
        f.close()
        used = ctx.conn.execute("SELECT COUNT(*) FROM page_loads").fetchone()[0]
        assert used == 2


def test_tabs_without_a_dot_separator_are_still_found(server, pg, home):
    # LinkedIn may render the pills as "Saved 12" (no middle dot); seen as 'tabs seen: []' live
    html = sp.linkedin_like_page("Saved", 12)
    PAGES["/jobs-tracker/"] = html.replace("Saved · 12", "Saved 12").replace(
        "Saved · 12", "Saved 12"
    )
    res = scan(pg[1], home, server, "/jobs-tracker/")
    assert len(res.jobs) == 12 and res.complete


_SHADOW = (
    "<script>(function(){const h=document.createElement('div');"
    "const sr=h.attachShadow({mode:'open'});"
    "Array.from(document.body.childNodes).filter(n=>n.nodeName!=='SCRIPT')"
    ".forEach(n=>sr.appendChild(n));document.body.appendChild(h);})();</script>"
)


def test_tracker_inside_a_shadow_root_is_read(server, pg, home):
    html = sp.linkedin_like_page("Saved", 12)
    PAGES["/jobs-tracker/"] = html.replace("</body>", _SHADOW + "</body>")
    res = scan(pg[1], home, server, "/jobs-tracker/")
    assert len(res.jobs) == 12 and res.complete


def test_tabs_that_render_late_are_waited_for(server, pg, home):
    html = sp.linkedin_like_page("Saved", 12)
    late = (
        "<script>const b=document.body;const kids=Array.from(b.childNodes)"
        ".filter(n=>n.nodeName!=='SCRIPT');kids.forEach(n=>b.removeChild(n));"
        "setTimeout(()=>kids.forEach(n=>b.appendChild(n)),2500);</script>"
    )
    PAGES["/jobs-tracker/"] = html.replace("</body>", late + "</body>")
    res = scan(pg[1], home, server, "/jobs-tracker/")
    assert len(res.jobs) == 12


def test_missing_tabs_error_includes_page_diagnostics(server, pg, home):
    PAGES["/jobs-tracker/"] = sp.page(
        "<nav>Home My Network Jobs Messaging Notifications Me</nav><h1>Job tracker</h1>"
        "<div>Saved jobs list</div>"
    )
    with pytest.raises(ScanError, match="What the page shows.*Saved jobs list"):
        scan(pg[1], home, server, "/jobs-tracker/")


def test_pills_without_a_layout_box_inside_shadow_root_are_still_tabs(server, pg, home):
    # seen live 2026-12-13: labels were found in a shadow root but dropped by the visibility filter
    pills = "".join(
        f'<div style="display:contents">{t}</div>'
        for t in ("Saved · 12", "In Progress · 3", "Applied · 9", "Interview · 0", "Archived")
    )
    html = sp.linkedin_like_page("Saved", 12)
    PAGES["/jobs-tracker/"] = html.replace(
        "</body>",
        (
            "<script>(function(){const h=document.createElement('div');"
            "const sr=h.attachShadow({mode:'open'});"
            f"sr.innerHTML='<div id=\"x\">{pills}</div>';document.body.prepend(h);}})();</script>"
        )
        + "</body>",
    )
    from jobagent.browser.saved_jobs import read_tabs

    pg[1].goto(f"http://127.0.0.1:{server}/jobs-tracker/")
    names = [t.name for t in read_tabs(pg[1])]
    assert "Saved" in names and "Applied" in names
