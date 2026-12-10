"""v0.4.0: rules, options, resolver, plan validator, question queue, coverage, review answers."""

import json

import pytest

from jobagent import repo
from jobagent.cli import main
from jobagent.engine.fields import Field
from jobagent.engine.options import Want, match_decline, match_yes_no, pick
from jobagent.engine.plan import validate_plan
from jobagent.engine.rules import FILL_MIN, match_field
from jobagent.engine.ufe import analyze, coverage
from jobagent.engine.values import ASK, FILL, NEVER, SKIP, JobContext, choose_resume
from jobagent.profile.models import CountryTerms
from jobagent.profile.store import save_profile
from m3_data import basic_form, control, empty_bank, make_profile, snapshot


def intent_of(label, type_="text", **kw):
    m = match_field(Field(ord=0, type=type_, label=label, **kw))
    return m.intent if m and m.confidence >= FILL_MIN else None


@pytest.mark.parametrize(
    "label,intent",
    [
        ("First Name", "contact.first_name"),
        ("Last Name", "contact.last_name"),
        ("Email", "contact.email"),
        ("LinkedIn Profile", "links.linkedin"),
        ("How many years of Python experience do you have?", "experience.years.python"),
        ("Total years of experience", "experience.years_total"),
        ("Expected salary", "compensation.expected"),
        ("Notice period", "notice_period"),
        ("How did you hear about us?", "referral.source"),
        ("Gender", "eeo.gender"),
    ],
)
def test_rules_map_common_labels(label, intent):
    assert intent_of(label) == intent


def test_sensitive_labels_are_never_auto():
    from jobagent.engine.intents import NEVER_AUTO, sensitivity_of

    for label in ("I certify that the information is true", "Do you consent to a background check?",
                  "Signature"):  # fmt: skip
        m = match_field(Field(ord=0, type="text", label=label))
        assert m is None or sensitivity_of(m.intent) in NEVER_AUTO


def test_compound_auth_sponsor_label_is_ambiguous():
    m = match_field(Field(ord=0, type="select",
                          label="Are you authorized to work and will you require sponsorship?",
                          options=["Yes", "No"]))  # fmt: skip
    assert m is None or m.confidence < FILL_MIN or m.note == "ambiguous"


def test_option_matching():
    assert match_yes_no(True, ["Select...", "Yes", "No"]) == "Yes"
    assert match_yes_no(False, ["Yes, I am", "No, I am not"]) == "No, I am not"
    assert (
        match_decline(["Male", "Female", "Decline To Self Identify"]) == "Decline To Self Identify"
    )
    assert match_decline(["Male", "Female"]) is None
    assert pick(Want("text", "Yes"), ["Maybe", "Yes", "No"]) == "Yes"
    assert pick(Want("text", "Zzz"), ["Maybe", "Yes", "No"]) is None


def test_resolver_fills_only_verified_values(tmp_path):
    a = analyze(basic_form(), make_profile(tmp_path), empty_bank(tmp_path),
                JobContext(country="India", title="AI Engineer"))  # fmt: skip
    by = {f.label: a.resolutions[f.fid] for f in a.fields}
    assert by["First Name"].status == FILL and by["First Name"].value == "Test"
    assert by["Email"].source.startswith("profile:")
    assert by["How many years of Python experience do you have?"].value == "7"
    assert by["Are you legally authorized to work in India?"].value == "Yes"
    assert by["Will you now or in the future require sponsorship?"].value == "No"
    assert by["Gender"].status == FILL  # explicit 'decline' stored by the user
    assert by["Why do you want to work at Acme?"].status in (ASK, SKIP, NEVER)
    assert by["I agree to the privacy policy"].status in (NEVER, ASK, SKIP)
    assert not a.problems


def test_country_guard_blocks_other_country_questions(tmp_path):
    # job is in Germany: a question that mentions India must not get the Germany answer
    a = analyze(basic_form(), make_profile(tmp_path), empty_bank(tmp_path),
                JobContext(country="Germany", title="x"))  # fmt: skip
    by = {f.label: a.resolutions[f.fid] for f in a.fields}
    assert by["Are you legally authorized to work in India?"].status != FILL


def test_per_country_answers_follow_the_job_country(tmp_path):
    form = snapshot(
        control(0, "text", "First Name", required=True),
        control(1, "text", "Last Name", required=True),
        control(2, "email", "Email", required=True),
        control(3, "select", "Will you now or in the future require sponsorship?", required=True,
                options=["Yes", "No"]),
        control(4, "text", "Expected annual salary (EUR)"),
    )  # fmt: skip
    p, b = make_profile(tmp_path), empty_bank(tmp_path)
    de = analyze(form, p, b, JobContext(country="Germany", title="x"))
    by = {f.label: de.resolutions[f.fid] for f in de.fields}
    assert by["Will you now or in the future require sponsorship?"].value == "Yes"
    assert by["Expected annual salary (EUR)"].value == "90000"
    ind = analyze(form, p, b, JobContext(country="India", title="x"))
    by = {f.label: ind.resolutions[f.fid] for f in ind.fields}
    assert by["Will you now or in the future require sponsorship?"].value == "No"
    assert by["Expected annual salary (EUR)"].status != FILL  # INR profile, EUR form: asked
    fr = analyze(form, p, b, JobContext(country="France", title="x"))
    by = {f.label: fr.resolutions[f.fid] for f in fr.fields}
    # France is not in authorized_countries: "sponsorship needed" without any France entry
    assert by["Will you now or in the future require sponsorship?"].status == FILL
    assert by["Will you now or in the future require sponsorship?"].value == "Yes"


def test_resume_choice_by_role_keywords(tmp_path):
    p = make_profile(tmp_path)
    ml = choose_resume(p, JobContext(country="India", title="MLOps Engineer", description=""))
    assert ml[0] == "ml"
    other = choose_resume(p, JobContext(country="India", title="Frontend Developer"))
    assert other[0] == "main"


def test_plan_validator_rejects_bad_plans(tmp_path):
    a = analyze(basic_form(), make_profile(tmp_path), empty_bank(tmp_path),
                JobContext(country="India", title="x"))  # fmt: skip
    assert validate_plan(a.plan, {f.ord for f in a.fields}) == []
    assert validate_plan(a.plan, {0})  # most ords are not live on the page: reported
    data = a.plan.to_json()
    assert data["schema"] == "form-plan/1"
    assert data["navigation"] == {"next": None, "submit": None}
    assert "test.person@example.com" not in json.dumps(data)  # intents and refs only


def test_never_fills_password_or_unknown_free_text(tmp_path):
    form = snapshot(
        control(0, "text", "First Name", required=True),
        control(1, "text", "Last Name", required=True),
        control(2, "email", "Email", required=True),
        control(3, "password", "Create a password"),
        control(4, "text", "Describe your favourite project in detail", required=True),
    )  # fmt: skip
    a = analyze(
        form, make_profile(tmp_path), empty_bank(tmp_path), JobContext(country="India", title="x")
    )
    for f in a.fields:
        if f.type == "password" or "favourite" in f.label:
            assert a.resolutions[f.fid].status != FILL


def test_coverage_counts(tmp_path):
    a = analyze(basic_form(), make_profile(tmp_path), empty_bank(tmp_path),
                JobContext(country="India", title="x"))  # fmt: skip
    c = coverage(a)["counts"]
    assert c["fields"] == 12 and c["would_fill"] >= 8


# -- question queue -----------------------------------------------------------------------------


def test_question_queue_is_idempotent_and_reconciles(conn):
    now = "2026-11-27T00:00:00+00:00"
    conn.execute(
        "INSERT INTO jobs(id, linkedin_job_id, state, first_seen_at, last_seen_at, created_at,"
        " updated_at) VALUES (1,'111','READY',?,?,?,?)", (now, now, now, now))  # fmt: skip
    conn.commit()
    assert repo.queue_question(conn, 1, "h.io", "Why us?", "textarea", [], True, None, "r1") is True
    assert (
        repo.queue_question(conn, 1, "h.io", "Why us?", "textarea", [], True, None, "r2") is False
    )
    rows = repo.open_questions(conn)
    assert len(rows) == 1 and rows[0]["reason"] == "r2"
    from jobagent.profile.store import label_key

    assert repo.reconcile_questions(conn, 1, {label_key("Why us?")}) == 0
    assert repo.reconcile_questions(conn, 1, set()) == 1
    assert repo.open_questions(conn) == []


def seed_question(conn, label="Which city do you live in?", intent="location.city", options=()):
    now = "2026-11-27T00:00:00+00:00"
    conn.execute(
        "INSERT OR IGNORE INTO jobs(id, linkedin_job_id, state, first_seen_at, last_seen_at,"
        " created_at, updated_at) VALUES (1,'111','READY',?,?,?,?)", (now, now, now, now))  # fmt: skip
    conn.commit()
    repo.queue_question(conn, 1, "h.io", label, "text", list(options), True, intent, "no value")
    return repo.open_questions(conn)[-1]["id"]


def test_review_questions_answer_flow(home, conn, monkeypatch, capsys):
    qid = seed_question(conn)
    assert main(["review", "--questions"]) == 0
    assert "Which city" in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("Pune\n"))
    assert main(["review", "--answer", str(qid)]) == 0
    assert repo.open_questions(conn) == []
    from jobagent.profile.store import AnswerBank

    assert AnswerBank.load(home).get("location.city")["value"] == "Pune"


def test_review_answer_validates_options_and_rejects_unknown(home, conn, monkeypatch, capsys):
    qid = seed_question(conn, "Preferred shift?", intent=None, options=["Day", "Night"])
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("Evening\n"))
    assert main(["review", "--answer", str(qid)]) == 1  # not an option
    assert len(repo.open_questions(conn)) == 1
    assert main(["review", "--answer", "999"]) == 1  # unknown id
    assert main(["review", "--dismiss", "999"]) == 1
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("night\n"))
    assert main(["review", "--answer", str(qid)]) == 0
    from jobagent.profile.store import AnswerBank

    saved = AnswerBank.load(home).entries
    assert [v["value"] for k, v in saved.items() if k.startswith("q:")] == ["Night"]
    capsys.readouterr()


def test_review_refuses_profile_only_and_legal_questions(home, conn, capsys):
    q1 = seed_question(conn, "Expected salary?", intent="compensation.expected")
    q2 = seed_question(conn, "I certify this is true", intent="legal.attest")
    assert main(["review", "--answer", str(q1)]) == 1
    assert "agent profile" in capsys.readouterr().err
    assert main(["review", "--answer", str(q2)]) == 1
    assert "never answered by the agent" in capsys.readouterr().err
    assert main(["review", "--dismiss", str(q2)]) == 0


# -- coverage command ---------------------------------------------------------------------------


def test_coverage_command_reports_and_fails_when_nothing_examined(home, tmp_path, capsys):
    assert main(["init"]) == 0
    save_profile(home, make_profile(tmp_path))
    assert main(["form", "coverage"]) == 1  # no snapshots: must FAIL, not pass
    assert "COVERAGE FAIL" in capsys.readouterr().err
    f = tmp_path / "snap.json"
    f.write_text(json.dumps(basic_form()))
    assert main(["form", "coverage", str(f), "--country", "India"]) == 0
    out = capsys.readouterr().out
    assert "COVERAGE DONE: 1 form(s) examined" in out and "would fill" in out
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    assert main(["form", "coverage", str(bad)]) == 1  # skipped file does not count as examined
    assert main(["form", "coverage", str(f), "--country", "Atlantis"]) == 1  # unknown country


def test_form_fill_refuses_without_profile_and_unknown_job(home, tmp_path, capsys):
    assert main(["init"]) == 0
    assert main(["form", "fill", "--ats", "greenhouse"]) == 1  # no profile
    save_profile(home, make_profile(tmp_path))
    assert main(["form", "fill"]) == 1  # nothing chosen
    assert main(["form", "fill", "--job-id", "424242"]) == 1  # unknown id rejected, nothing run
    assert "no saved job" in capsys.readouterr().err


def test_form_fill_picks_jobs_that_left_saved(home, conn, tmp_path, capsys):
    """resolve-apply --click moves jobs out of LinkedIn Saved (in_saved=0): they must stay fillable."""
    import argparse

    from jobagent import cli_form

    now = "2026-11-27T00:00:00+00:00"
    conn.execute(
        "INSERT INTO jobs(id, linkedin_job_id, state, first_seen_at, last_seen_at, created_at,"
        " updated_at, employer_url, ats, in_saved) VALUES (1,'111','DISCOVERED',?,?,?,?,"
        "'https://job-boards.greenhouse.io/x/jobs/1','greenhouse',0)", (now, now, now, now))  # fmt: skip
    conn.commit()
    a = argparse.Namespace(url=None, job_id=None, ats="greenhouse", limit=5)
    assert [j["linkedin_job_id"] for j in cli_form._pick_jobs(conn, a)] == ["111"]


def test_commence_question_maps_to_start_date():
    assert intent_of("When are you available to commence in this role?") == "start_date"


def test_country_names_with_spaces_make_valid_source_refs(tmp_path):
    """Live bug: 'profile:pay[United Kingdom]' failed the plan validator and blocked the form."""
    form = snapshot(
        control(0, "text", "First Name", required=True),
        control(1, "text", "Last Name", required=True),
        control(2, "email", "Email", required=True),
        control(3, "text", "What is your desired salary for this role?", required=True),
        control(4, "select", "Will you require sponsorship?", required=True, options=["Yes", "No"]),
    )  # fmt: skip
    a = analyze(form, make_profile(tmp_path), empty_bank(tmp_path),
                JobContext(country="United Kingdom", title="x"))  # fmt: skip
    assert a.problems == []
    by = {f.label: a.resolutions[f.fid] for f in a.fields}
    assert by["What is your desired salary for this role?"].source == "profile:pay[United Kingdom]"


def test_unlabeled_helper_input_after_combobox_is_not_a_question(tmp_path):
    form = snapshot(
        control(0, "text", "First Name", required=True),
        control(1, "text", "Last Name", required=True),
        control(2, "email", "Email", required=True),
        control(3, "combobox", "Are you located in London?", required=True, options=["Yes", "No"]),
        control(4, "text", "", required=True),
    )  # fmt: skip
    a = analyze(form, make_profile(tmp_path), empty_bank(tmp_path),
                JobContext(country="India", title="x"))  # fmt: skip
    assert [f.ord for f in a.fields] == [0, 1, 2, 3]


def test_render_results_groups_and_counts(tmp_path):
    from jobagent.engine.executor import FieldResult
    from jobagent.engine.ufe import render_results, result_counts

    a = analyze(basic_form(), make_profile(tmp_path), empty_bank(tmp_path),
                JobContext(country="India", title="x"))  # fmt: skip

    def res(i, st, detail="", src="profile:x"):
        return FieldResult(f"f{i}", i, f"Label {i}", "text", i == 0, "contact.email", "label", 0.9,
                           "fill", src, True, st, detail)  # fmt: skip

    rs = [res(0, "verified"), res(1, "unverified", "check it"), res(2, "failed", "boom"),
          res(3, "asked", "no rule"), res(4, "skipped", "not in profile")]  # fmt: skip
    assert result_counts(rs) == {"filled": 1, "check": 1, "failed": 1, "need": 1, "blank": 1}
    text = render_results("h.io", a, rs, {"adapter": "greenhouse"}, plain=True)
    for must in ("DRY-RUN FILL", "filled & verified 1", "── ✔ FILLED AND READ BACK (1)",
                 "── ~ CHECK ON THE SCREENSHOT (1)", "── ✖ FAILED (1)", "── ? NEEDS YOU (1)",
                 "── – LEFT BLANK (1)", "\x1b" if False else "(nothing was submitted)"):  # fmt: skip
        assert must in text
    assert "\x1b[" not in text
    assert "test.person@example.com" not in text


AUTH_FORM = lambda: snapshot(  # noqa: E731
    control(0, "select", "Are you legally authorized to work in this country?", required=True,
            options=["Yes", "No"]),
    control(1, "select", "Will you now or in the future require visa sponsorship?", required=True,
            options=["Yes", "No"]),
    control(2, "text", "What is your desired salary for this role?"),
    control(3, "select", "Are you authorized to work in the United States?", required=True,
            options=["Yes", "No"]),
)  # fmt: skip


def _by_label(a):
    return {f.label: a.resolutions[f.fid] for f in a.fields}


def test_authorized_list_decides_and_other_countries_need_sponsorship(tmp_path):
    p, b = make_profile(tmp_path), empty_bank(tmp_path)
    assert p.authorized_countries == ["India"]
    for country, authorized, sponsor in (("India", "Yes", "No"), ("Japan", "No", "Yes"),
                                         ("United Kingdom", "No", "Yes")):  # fmt: skip
        by = _by_label(analyze(AUTH_FORM(), p, b, JobContext(country=country, title="x")))
        assert by["Are you legally authorized to work in this country?"].value == authorized
        assert by["Will you now or in the future require visa sponsorship?"].value == sponsor
        src = by["Will you now or in the future require visa sponsorship?"].source
        assert src.startswith("profile:authorized_countries[")


def test_authorized_list_not_set_asks_never_guesses(tmp_path):
    p, b = make_profile(tmp_path), empty_bank(tmp_path)
    p.authorized_countries = None
    p.work_auth.pop("Germany")  # no legacy answer for Germany either
    by = _by_label(analyze(AUTH_FORM(), p, b, JobContext(country="Germany", title="x")))
    assert by["Will you now or in the future require visa sponsorship?"].status != FILL


def test_job_in_several_countries_is_asked_not_guessed(tmp_path):
    p, b = make_profile(tmp_path), empty_bank(tmp_path)
    job = JobContext.from_job(
        {"location": "San Francisco, New York, London", "country": "United Kingdom"}
    )
    assert job.all_countries == ("United States", "United Kingdom")
    by = _by_label(analyze(AUTH_FORM(), p, b, job))
    assert by["What is your desired salary for this role?"].status != FILL
    assert "more than one country" in by["What is your desired salary for this role?"].reason
    assert by["Will you now or in the future require visa sponsorship?"].status != FILL
    # the question itself names exactly one of the job's countries: that one is used
    us = by["Are you authorized to work in the United States?"]
    assert us.status == FILL and us.value == "No"  # India-only list: the US needs sponsorship


def test_single_country_job_still_fills(tmp_path):
    p, b = make_profile(tmp_path), empty_bank(tmp_path)
    job = JobContext.from_job({"location": "Bengaluru, Karnataka, India", "country": "India"})
    assert job.all_countries == ("India",)
    by = _by_label(analyze(AUTH_FORM(), p, b, job))
    assert by["What is your desired salary for this role?"].status == FILL


def test_countries_of_location():
    from jobagent.engine.locations import countries_of_location as c

    assert c("San Francisco, New York or London") == ["United States", "United Kingdom"]
    assert c("Bengaluru, Karnataka, India (Hybrid)") == ["India"]
    assert c("York, United Kingdom") == ["United Kingdom"]  # York is not a US city
    assert c("Remote") == []


def test_page_header_naming_several_countries_widens_the_job(tmp_path):
    from jobagent.engine.locations import countries_from_page_text

    page = "Back to jobs\nEnterprise Applied AI Engineer\nSan Francisco, New York, London\nApply"
    assert countries_from_page_text(page) == ["United States", "United Kingdom"]
    assert countries_from_page_text("Bengaluru, Karnataka, India\nApply") == []
    assert countries_from_page_text("x " * 80 + ", London, New York") == []  # long line: ignored


def test_relocation_defaults_to_yes_and_country_answer_wins(tmp_path):
    form = snapshot(control(0, "select", "Are you willing to relocate?", required=True,
                            options=["Yes", "No"]))  # fmt: skip
    p, b = make_profile(tmp_path), empty_bank(tmp_path)
    assert p.relocation_default is True
    for c in ("Japan", "India"):
        by = _by_label(analyze(form, p, b, JobContext(country=c, title="x")))
        assert by["Are you willing to relocate?"].value == "Yes"
    p.work_auth["Japan"] = CountryTerms(willing_to_relocate=False)
    by = _by_label(analyze(form, p, b, JobContext(country="Japan", title="x")))
    assert by["Are you willing to relocate?"].value == "No"
    two = JobContext(country="Japan", countries=("Japan", "India"), title="x")
    by = _by_label(analyze(form, p, b, two))
    assert by["Are you willing to relocate?"].status != FILL  # Japan says no, India says yes
    p.relocation_default = False
    by = _by_label(analyze(form, p, b, JobContext(country="France", title="x")))
    assert by["Are you willing to relocate?"].value == "No"


def _skills_ctx(**kw):
    from jobagent.engine.skills import SkillBook, default_book

    base = default_book()
    book = SkillBook({"python", "typescript"}, base.core, base.vocab)
    return JobContext(country="India", title="x", skills=book, **kw)


def _yn(label, tmp_path, **kw):
    form = snapshot(control(0, "combobox", label, required=True, popup=True, **kw))
    a = analyze(form, make_profile(tmp_path), empty_bank(tmp_path), _skills_ctx())
    return a.resolutions[a.fields[0].fid]


def test_skill_yesno_answers_yes_only_from_claimed_skills(tmp_path):
    r = _yn("Do you have strong programming skills in Python and/or TypeScript/Java?", tmp_path)
    assert r.status == FILL and r.value == "Yes" and r.source.startswith("profile:skills[")
    assert _yn("Do you have experience with Python?", tmp_path).status == FILL
    # never a guessed No: a skill you do not claim, an unknown topic, a mixed list
    assert _yn("Do you have experience with Rust?", tmp_path).status != FILL
    assert _yn("Do you have experience with web APIs, WebSockets or real-time data?",
               tmp_path).status != FILL  # fmt: skip
    assert _yn("Do you have experience with Python and Rust?", tmp_path).status != FILL
    # years threshold: compared with the years in the profile (python=7)
    assert _yn("Do you have 5+ years of experience with Python?", tmp_path).value == "Yes"
    assert _yn("Do you have 10+ years of experience with Python?", tmp_path).value == "No"
    assert _yn("Are you an expert in Python?", tmp_path).value == "Yes"  # 7 years >= 5


def test_skill_yesno_without_a_skill_book_uses_profile_years_only(tmp_path):
    def run(label):
        form = snapshot(control(0, "combobox", label, popup=True))
        a = analyze(form, make_profile(tmp_path), empty_bank(tmp_path), JobContext(country="India"))
        return a.resolutions[a.fields[0].fid]

    assert run("Do you have experience with Python?").value == "Yes"  # python=7 in the profile
    assert run("Do you have experience with Rust?").status != FILL


def test_similar_saved_question_is_reused_only_when_names_and_numbers_match(tmp_path):
    bank = empty_bank(tmp_path)
    from jobagent.profile.store import question_key

    q1 = "What excites you the most about working for AssemblyAI?"
    bank.set(question_key(q1), "The scale of the problem.", label=q1)
    p = make_profile(tmp_path)

    def run(label, kind="textarea"):
        a = analyze(snapshot(control(0, kind, label, required=True)), p, bank,
                    JobContext(country="India"))  # fmt: skip
        return a.resolutions[a.fields[0].fid]

    same = run("What excites you most about working for AssemblyAI?")
    assert same.status == FILL and same.value == "The scale of the problem."
    assert same.source.startswith("answer_bank:similar q:")
    other = run("What excites you the most about working for Acme?")
    assert other.status != FILL and "names or numbers differ" in other.reason
    unrelated = run("Describe your favourite hobby")
    assert unrelated.status != FILL and "no rule understands" in unrelated.reason


def test_similarity_guards():
    from jobagent.engine.similar import anchors, best_match, similarity

    assert similarity("Are you willing to travel?", "Are you willing to travel?") == 1.0
    assert anchors("Do you have 5 years of Python?") != anchors("Do you have 3 years of Python?")
    assert anchors("Have you worked at Acme?") != anchors("Have you never worked at Acme?")
    assert best_match("Describe your hobby", {"q:1": "Why do you want this job at Acme?"}) is None


def test_every_dispatch_entry_points_to_a_real_handler():
    from jobagent.engine.intents import INTENTS
    from jobagent.engine.values import Resolver

    names = set(Resolver._EXACT.values()) | {n for _, n in Resolver._PREFIX} | {"_h_simple"}
    for n in names:
        assert callable(getattr(Resolver, n)), n
    known = set(INTENTS)
    for intent in [*Resolver._SIMPLE, *Resolver._EXACT]:
        assert intent in known, f"{intent} is dispatched but not in the intent catalogue"


def test_exact_saved_answer_beats_an_undecided_skill_rule(tmp_path):
    from jobagent.profile.store import question_key

    q = "Do you have experience with web APIs, WebSockets, or real-time/streaming data?"
    form = snapshot(control(0, "textarea", q, required=True))
    asked = analyze(form, make_profile(tmp_path), empty_bank(tmp_path), _skills_ctx())
    assert asked.resolutions[asked.fields[0].fid].status == ASK
    bank = empty_bank(tmp_path)
    bank.set(question_key(q), "Yes, I built APIs and a gRPC streaming system.", label=q)
    a = analyze(form, make_profile(tmp_path), bank, _skills_ctx())
    r = a.resolutions[a.fields[0].fid]
    assert r.status == FILL and r.source.startswith("answer_bank:q:")
    # a country-scoped question is NOT answered from a saved text (salary stays asked)
    sal = "What is your desired salary for this role?"
    bank.set(question_key(sal), "100000", label=sal)
    f2 = snapshot(control(0, "text", sal, required=True))
    b = analyze(
        f2, make_profile(tmp_path), bank, JobContext(country=None, countries=["India", "Germany"])
    )
    assert b.resolutions[b.fields[0].fid].status == ASK
