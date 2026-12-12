"""v0.9.0: shared matching, submission detection, skip list, attempts, apply outcomes, listings."""

import argparse
import io
from types import SimpleNamespace

import pytest

from jobagent import cli_apply, cli_profile, repo
from jobagent.browser.form_values import changed_dropdowns
from jobagent.engine import matching, skiplist, submission
from jobagent.engine.submission import PageSnap
from jobagent.state_machine import JobState, transition_job


class Tty(io.StringIO):
    def isatty(self):
        return True


# -- matching -----------------------------------------------------------------------------------


def test_normalize_handles_case_accents_quotes_and_punctuation():
    assert matching.normalize("Thanks for applying!!") == "thanks for applying"
    assert (
        matching.normalize("We’ve  received  Your Application.") == "weve received your application"
    )
    assert matching.normalize("Café") == "cafe"


def test_phrase_set_exact_fuzzy_and_threshold():
    ps = matching.PhraseSet("t", ["thank you for applying"], threshold=0.88)
    exact = ps.best("Great news. Thank you for applying! We will reply.")
    assert exact and exact.how == "exact" and exact.score == 1.0
    fuzzy = ps.best("Thank you for applying to Acme")
    assert fuzzy and fuzzy.score >= 0.88
    assert not ps.matches("please fill in your resume and cover letter")
    near = "thank you for aplying"  # a typo, not the exact wording
    assert ps.best(near) and ps.best(near).how == "fuzzy"
    assert not matching.PhraseSet("s", ["thank you for applying"], threshold=0.99).matches(near)
    # one-word phrases are matched exactly only
    one = matching.PhraseSet("o", ["thanks"])
    assert one.matches("Thanks!") and not one.matches("thankful")


def test_registry_and_add():
    ps = matching.register("unit.test", ["alpha beta"])
    assert matching.get("unit.test") is ps
    ps.add("gamma delta")
    assert matching.search("unit.test", "xx gamma delta yy")[0].phrase == "gamma delta"
    with pytest.raises(KeyError):
        matching.get("nope")


def test_question_match_whole_word_and_classify():
    hit = matching.best_question_match("Personal website or portfolio URL", ["website"])
    assert hit and hit.outcome == "auto" and hit.score == 1.0
    assert matching.best_question_match("Describe a hard bug you fixed", ["website"]) is None
    assert matching.classify(0.95, auto=0.9, suggest=0.65) == "auto"
    assert matching.classify(0.7, auto=0.9, suggest=0.65) == "suggest"
    assert matching.classify(0.2, auto=0.9, suggest=0.65) == "none"


# -- submission detection -----------------------------------------------------------------------

URL = "https://boards.greenhouse.io/acme/jobs/1"


def snap(text, controls=0, url=URL, title=""):
    return PageSnap(url, title, text, controls)


@pytest.mark.parametrize(
    "text",
    [
        "Thank you for applying. We have received your application.",
        "Thanks for applying!",
        "Application submitted! Our team will review your application.",
        "Your application was successfully submitted",
        "We’ve received your application and will be in touch",
        "YOU HAVE SUCCESSFULLY APPLIED",
    ],
)
def test_confirmation_wordings(text):
    v = submission.detect(snap(text))
    assert v.status == "confirmed" and v.matched, text


def test_form_still_open_is_pending_even_if_text_mentions_thanks():
    v = submission.detect(snap("Thank you for applying. First name Last name Email", controls=8))
    assert v.status == "pending"
    assert "still" in v.reason


def test_errors_are_failed_and_plain_form_is_pending():
    f = submission.detect(snap("First Name\nThis field is required\nEmail", controls=6))
    assert f.status == "failed" and "required" in f.reason
    assert submission.detect(snap("First Name Last Name Email", controls=6)).status == "pending"


def test_unclear_and_url_hint():
    assert submission.detect(snap("Welcome to Acme careers")).status == "unclear"
    v = submission.detect(snap("Done", url="https://x.com/jobs/1/thank-you?id=9"))
    assert v.status == "confirmed" and v.url_hint
    ev = v.evidence(snap("Done", url="https://x.com/jobs/1/thank-you?token=SECRET"))
    assert "SECRET" not in str(ev)  # query strings never stored


class FakePage:
    def __init__(self, seq, url=URL):
        self.seq, self.url, self.closed, self.i = list(seq), url, False, 0

    def is_closed(self):
        return self.closed

    def title(self):
        return "t"

    def evaluate(self, _js):
        item = self.seq[min(self.i, len(self.seq) - 1)]
        self.i += 1
        return {"text": item[0], "controls": item[1]}


def test_watch_stops_when_confirmation_appears():
    page = FakePage([("First Name Email Last", 5), ("Thank you for applying", 0)])
    res = submission.watch(lambda: [page], pressed=lambda s: False, interval=0)
    assert res.ended == "confirmed" and res.verdict.status == "confirmed"


def test_watch_enter_means_done_and_keeps_last_verdict():
    page = FakePage([("First Name Email Last", 5)])
    res = submission.watch(lambda: [page], pressed=lambda s: True, interval=0)
    assert res.ended == "user_done" and res.verdict.status == "pending"


def test_watch_chrome_closed_keeps_last_seen_verdict():
    page = FakePage([("This field is required First Email", 5)])
    calls = {"n": 0}

    def pressed(_s):
        calls["n"] += 1
        page.closed = True
        return False

    res = submission.watch(lambda: [page], pressed=pressed, interval=0)
    assert res.ended == "closed" and res.verdict.status == "failed"


def test_watch_timeout():
    page = FakePage([("First Name Email Last", 5)])
    t = iter(range(0, 1000, 100))
    res = submission.watch(
        lambda: [page], pressed=lambda s: False, interval=0, max_seconds=150, clock=lambda: next(t)
    )
    assert res.ended == "timeout"


def test_watch_stop_request_propagates():
    from jobagent.runctx import StopRequested

    def stop():
        raise StopRequested()

    with pytest.raises(StopRequested):
        submission.watch(lambda: [FakePage([("x", 0)])], pressed=lambda s: False, check_stop=stop)


# -- skip list ----------------------------------------------------------------------------------


def test_skip_rules():
    ph = skiplist.active_phrases(None)
    assert skiplist.decide("Website", False, ph).action == "skip"
    assert skiplist.decide("Personal website or portfolio URL", False, ph).action == "skip"
    assert skiplist.decide("Website", True, ph).action == "ask"  # required: never silent
    assert skiplist.decide("LinkedIn Profile", False, ph).action == "draft"  # you can answer it
    assert skiplist.decide("GitHub", False, ph).action == "draft"
    assert skiplist.decide("Describe your experience with LLM agents", False, ph).action == "draft"
    assert skiplist.decide("Why do you want to work here?", True, ph).action == "draft"


def test_skip_user_list_and_disable(tmp_path):
    f = tmp_path / "skip.yaml"
    skiplist.save_user(f, ["favourite colour"], ["blog"])
    ph = skiplist.active_phrases(f)
    assert skiplist.decide("Favourite colour", False, ph).action == "skip"
    assert skiplist.decide("Blog", False, skiplist.active_phrases(None)).action == "skip"
    assert skiplist.decide("Blog", False, ph).action == "draft"  # switched off


def _ns(**kw):
    base = {"action": "skip-questions", "names": [], "section": "all", "reveal": False}
    return argparse.Namespace(**{**base, **kw})


def test_skip_questions_command(home, capsys):
    assert cli_profile.cmd_profile(_ns(names=["list"])) == 0
    out = capsys.readouterr().out
    assert "question text" in out and "built-in" in out  # headed table
    add = _ns(names=["add", "Favourite", "colour"])
    assert cli_profile.cmd_profile(add) == 0
    assert "favourite colour" in skiplist.load_user(home.skip_questions_file)[0][0].lower()
    assert cli_profile.cmd_profile(_ns(names=["remove", "no such thing"])) == 1  # unknown rejected
    assert cli_profile.cmd_profile(_ns(names=["remove", "website"])) == 0  # built-in switched off
    assert "website" in skiplist.load_user(home.skip_questions_file)[1]
    assert cli_profile.cmd_profile(_ns(names=["add", "website"])) == 0  # back on
    assert skiplist.load_user(home.skip_questions_file)[1] == []


# -- attempts, states, outcomes -----------------------------------------------------------------


def _job(conn, state="READY"):
    from jobagent import db

    jid = db.add_job(conn, "J1", title="AI Eng", company="Acme", employer_url="https://x.com/a")
    conn.execute(
        "UPDATE jobs SET employer_url='https://boards.greenhouse.io/a/jobs/1' WHERE id=?", (jid,)
    )
    for s in ("ANALYZED", "READY"):
        transition_job(conn, jid, JobState(s), "test")
    row = dict(conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone())
    return row


def test_attempt_lifecycle_and_stale_cleanup(conn):
    job = _job(conn)
    a1 = repo.start_attempt(conn, job["id"], "run1", "h.com", "https://h.com/x?token=abc")
    row = conn.execute("SELECT * FROM attempts WHERE id=?", (a1,)).fetchone()
    assert row["ended_at"] is None and "token" not in row["url"]
    assert repo.close_stale_attempts(conn) == 1
    row = conn.execute("SELECT * FROM attempts WHERE id=?", (a1,)).fetchone()
    assert row["outcome"] == "abandoned" and row["ended_at"]
    assert repo.close_stale_attempts(conn) == 0  # idempotent
    assert repo.list_attempts(conn)[0]["linkedin_job_id"] == "J1"


def test_decide_outcome_table():
    ok = submission.Verdict("confirmed", "page says: 'thank you for applying'")
    pend = submission.Verdict("pending", "the application form is still open")
    bad = submission.Verdict("failed", "the form shows errors: 'this field is required'")
    assert cli_apply.decide_outcome("confirmed", ok, [], None).outcome == "verified"
    assert cli_apply.decide_outcome("user_done", pend, [], "yes").outcome == "submitted_unverified"
    # confirmation beats everything, even open questions
    assert cli_apply.decide_outcome("confirmed", ok, ["Visa?"], None).outcome == "verified"
    oc = cli_apply.decide_outcome("user_done", pend, ["Visa?", "Why us?"], "no")
    assert oc.outcome == "pending_information" and oc.target is JobState.PENDING_INFORMATION
    assert "Visa?" in oc.reason and "2 required" in oc.reason
    oc = cli_apply.decide_outcome("closed", bad, [], None)
    assert oc.outcome == "not_submitted" and oc.target is None and "errors" in oc.reason
    assert "closed" in cli_apply.decide_outcome("closed", None, [], None).reason
    assert (
        cli_apply.decide_outcome("user_done", pend, [], "unsure").reason.endswith(
            "form is still open"
        )
        or "not sure" in cli_apply.decide_outcome("user_done", pend, [], "unsure").reason
    )
    b = cli_apply.decide_outcome("x", None, [], None, blocked="CAPTCHA")
    assert b.outcome == "blocked" and b.target is JobState.BLOCKED


def _run_job(conn, oc, detail=None):
    job = _job(conn)
    assert cli_apply.enter_attempt(conn, job, None, True) is None
    aid = repo.start_attempt(conn, job["id"], "r1", "h", "https://h/x")
    state = cli_apply.finish_job(conn, job, None, aid, oc, detail or {}, None)
    att = conn.execute("SELECT * FROM attempts WHERE id=?", (aid,)).fetchone()
    return state, att, job


def test_finish_verified_walks_submitted_then_verified(conn):
    oc = cli_apply.Outcome("verified", JobState.VERIFIED, "page says thanks")
    state, att, job = _run_job(conn, oc)
    assert state == "VERIFIED" and att["outcome"] == "verified"
    seq = [
        r["to_state"]
        for r in conn.execute(
            "SELECT to_state FROM events WHERE job_id=? ORDER BY id", (job["id"],)
        )
    ]
    assert seq[-3:] == ["IN_PROGRESS", "SUBMITTED", "VERIFIED"]


def test_finish_unverified_never_reaches_verified(conn):
    oc = cli_apply.Outcome("submitted_unverified", JobState.SUBMITTED_UNVERIFIED, "you said so")
    state, att, _ = _run_job(conn, oc)
    assert state == "SUBMITTED_UNVERIFIED"


def test_not_submitted_stays_in_progress_with_reason(conn):
    oc = cli_apply.Outcome("not_submitted", None, "not submitted: Chrome was closed")
    state, att, job = _run_job(conn, oc)
    assert state == "IN_PROGRESS" and att["reason"].startswith("not submitted")
    row = conn.execute("SELECT state_reason FROM jobs WHERE id=?", (job["id"],)).fetchone()
    assert "Chrome was closed" in row["state_reason"]


def test_retry_paths_enter_attempt(conn):
    job = _job(conn)
    assert cli_apply.enter_attempt(conn, job, None, False) is None  # READY -> IN_PROGRESS
    job["state"] = "IN_PROGRESS"
    assert cli_apply.enter_attempt(conn, job, None, False) is None  # already in progress: ok
    transition_job(conn, job["id"], JobState.FAILED, "crash", None)
    job["state"] = "FAILED"
    assert cli_apply.enter_attempt(conn, job, None, False) is None  # FAILED -> READY -> IN_PROGRESS
    assert conn.execute("SELECT state FROM jobs").fetchone()["state"] == "IN_PROGRESS"
    job["state"] = "SUBMITTED"
    assert "not ready" in cli_apply.enter_attempt(conn, job, None, False)


def test_pick_apply_jobs_filters_states(conn):
    _job(conn)
    ns = SimpleNamespace(job_id=None, ats=None, limit=5)
    assert len(cli_apply._pick_apply_jobs(conn, ns)) == 1
    conn.execute("UPDATE jobs SET state='VERIFIED'")
    assert cli_apply._pick_apply_jobs(conn, ns) == []


def test_applications_listing_has_headers(conn, home, capsys):
    oc = cli_apply.Outcome("not_submitted", None, "not submitted: you pressed Enter")
    _run_job(conn, oc)
    ns = argparse.Namespace(job_id=None, limit=10, json=False)
    assert cli_apply.cmd_applications(ns) == 0
    out = capsys.readouterr().out
    assert "attempt" in out and "outcome" in out and "not_submitted" in out and "J1" in out
    assert "JOBS BY STATE" in out


def test_applications_empty(home, conn, capsys):
    ns = argparse.Namespace(job_id=None, limit=10, json=False)
    assert cli_apply.cmd_applications(ns) == 0
    assert "none yet" in capsys.readouterr().out


# -- read-all learn helpers, preferred name -----------------------------------------------------


def test_changed_dropdowns_reports_resets():
    before = {"Country#0": "India", "Gender#1": "Male"}
    after = {"Country#0": "Select...", "Gender#1": "Male"}
    assert changed_dropdowns(before, after) == [("Country", "India", "Select...")]
    assert changed_dropdowns(before, before) == []


def test_preferred_first_name_is_saved_to_profile(home, monkeypatch):
    from jobagent.cli_interactive import _save_profile_text
    from jobagent.engine.fields import Field
    from jobagent.engine.learn import Item
    from jobagent.profile.models import Profile
    from jobagent.profile.store import load_profile, save_profile

    save_profile(home, Profile())
    f = Field(ord=1, type="text", label="Preferred First Name")
    it = Item(f, "profile only", False, "contact.preferred_first_name", [], None, False)
    assert _save_profile_text(it, "Ankit")
    assert load_profile(home).identity.preferred_first_name == "Ankit"
    assert not _save_profile_text(it, "  ")


def test_explicit_job_id_can_start_from_discovered(conn):
    from jobagent import db

    jid = db.add_job(conn, "J9", title="t", company="c", employer_url="https://x.com/a")
    job = dict(conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone())
    assert job["state"] == "DISCOVERED"
    assert "not ready" in cli_apply.enter_attempt(conn, job, None, False)
    assert cli_apply.enter_attempt(conn, job, None, True) is None
    assert conn.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()["state"] == (
        "IN_PROGRESS"
    )


def test_learn_does_not_flag_dropdowns_as_changed_answers():
    from jobagent.cli_interactive import _offer_updates
    from jobagent.engine.executor import FieldResult
    from jobagent.engine.fields import Field

    f = Field(ord=1, type="select", label="Do you have experience with APIs?")
    r = FieldResult(
        f.fid,
        1,
        f.label,
        "select",
        False,
        None,
        "rule",
        1.0,
        "fill",
        "answer_bank:q:abcdef0123",
        True,
        "verified",
    )
    bank = SimpleNamespace(get=lambda k: {"value": "yes i have experience with apis"})
    assert _offer_updates([f], {1: "Yes"}, [r], bank) == 0


def test_click_through_outcomes(monkeypatch):
    from jobagent.browser import apply_nav

    def fake(status):
        return lambda *a, **k: apply_nav.Resolution(status, detail="d")

    for status, want in [
        (apply_nav.ALREADY_APPLIED, "already_applied"),
        (apply_nav.CLOSED, "closed"),
        (apply_nav.EASY_APPLY, "blocked"),
        (apply_nav.NO_APPLY_BUTTON, "blocked"),
    ]:
        monkeypatch.setattr(apply_nav, "resolve_apply", fake(status))
        oc = cli_apply._click_through(None, None, None, {"linkedin_job_id": "1"}, None, None)
        assert oc.outcome == want
    monkeypatch.setattr(apply_nav, "resolve_apply", fake(apply_nav.RESOLVED))
    assert cli_apply._click_through(None, None, None, {"linkedin_job_id": "1"}, None, None) is None
    monkeypatch.setattr(apply_nav, "resolve_apply", fake(apply_nav.NO_NAVIGATION))
    assert cli_apply._click_through(None, None, None, {"linkedin_job_id": "1"}, None, None) is None


def test_watch_ignores_linkedin_tabs():
    class P:
        def __init__(self, url):
            self.url = url

        def is_closed(self):
            return False

    ctx = SimpleNamespace(pages=[P("https://www.linkedin.com/jobs/view/1/"), P("https://x.com/a")])
    assert [p.url for p in cli_apply._employer_pages(ctx)] == ["https://x.com/a"]


# -- jobs from links (v0.9.3) -------------------------------------------------------------------


def test_parse_link_kinds():
    from jobagent import joblink

    a = joblink.parse_link("https://job-boards.greenhouse.io/togetherai/jobs/5309323007")
    assert a and a.kind == "employer" and a.job_id.startswith("ext-")
    b = joblink.parse_link(
        "https://job-boards.greenhouse.io/togetherai/jobs/5309323007?utm_source=x#app"
    )
    assert b and b.job_id == a.job_id and "utm" not in b.url and "#" not in b.url
    li = joblink.parse_link("https://www.linkedin.com/jobs/view/4487411540/?refId=abc")
    assert li and (li.kind, li.job_id) == ("linkedin", "4487411540")
    li2 = joblink.parse_link(
        "https://www.linkedin.com/jobs/view/applied-ai-engineer-at-x-4487411540"
    )
    assert li2 and li2.job_id == "4487411540"
    li3 = joblink.parse_link("https://www.linkedin.com/jobs/collections/?currentJobId=4487411540")
    assert li3 and li3.job_id == "4487411540"
    assert joblink.parse_link("https://www.linkedin.com/feed/") is None
    assert joblink.parse_link("not a link") is None
    assert joblink.parse_link("ftp://x.com/a") is None


def test_add_link_is_idempotent_and_employer_jobs_are_ready(conn):
    from jobagent import joblink

    link = joblink.parse_link("https://job-boards.greenhouse.io/togetherai/jobs/5309323007")
    jid, created = joblink.add_link(conn, link)
    assert created
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    assert row["state"] == "READY" and row["ats"] == "greenhouse" and row["company"] == "togetherai"
    assert joblink.add_link(conn, link) == (jid, False)
    assert conn.execute("SELECT COUNT(*) c FROM jobs").fetchone()["c"] == 1
    li = joblink.parse_link("https://www.linkedin.com/jobs/view/4487411540/")
    jid2, c2 = joblink.add_link(conn, li)
    assert (
        c2
        and conn.execute("SELECT state FROM jobs WHERE id=?", (jid2,)).fetchone()[0] == "DISCOVERED"
    )


def test_add_links_rejects_bad_input_and_adds_nothing(conn, home, capsys):
    from jobagent.runctx import RunContext

    with RunContext(home, "t") as ctx:
        assert (
            cli_apply._add_links(ctx, ["https://boards.greenhouse.io/a/jobs/1", "nonsense"]) is None
        )
    assert conn.execute("SELECT COUNT(*) c FROM jobs").fetchone()["c"] == 0
    assert "Nothing was added" in capsys.readouterr().err


def test_closed_job_ends_as_skipped_filter(conn):
    oc = cli_apply.Outcome("closed", JobState.SKIPPED_FILTER, "job closed on LinkedIn")
    state, att, _ = _run_job(conn, oc)
    assert state == "SKIPPED_FILTER" and att["outcome"] == "closed"
    assert cli_apply._pick_apply_jobs(conn, SimpleNamespace(job_id=None, ats=None, limit=5)) == []
