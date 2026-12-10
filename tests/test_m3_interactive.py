"""--ask / --learn: selection rules, sentence-to-option mapping, terminal conversation."""

import io

from jobagent import cli_interactive
from jobagent.engine import ufe
from jobagent.engine.executor import ASKED, FieldResult
from jobagent.engine.learn import askable, learn_candidates, merge_results
from jobagent.engine.values import ASK, FILL, JobContext
from jobagent.profile.store import question_key
from m3_data import basic_form, control, empty_bank, make_profile, snapshot

Q = "Do you have experience with web APIs, WebSockets, or real-time/streaming data?"


class Tty(io.StringIO):
    def isatty(self):
        return True


def _analysis(tmp_path, *controls, bank=None, session=None, job=None):
    form = snapshot(*controls)
    a = ufe.analyze(
        form,
        make_profile(tmp_path),
        bank or empty_bank(tmp_path),
        job or JobContext(country="India"),
        session=session,
    )
    results = [
        FieldResult(
            fid=f.fid, ord=f.ord, label=f.label, type=f.type, required=f.required,
            intent=a.matches[f.fid].intent if a.matches[f.fid] else None, via="", confidence=0.0,
            op="", source="", verified_source=False, status=ASKED, detail="no rule",
        )
        for f in a.fields
        if a.resolutions[f.fid].status in (ASK, "skip")
    ]  # fmt: skip
    return a, results


def test_saved_sentence_that_starts_with_yes_selects_the_yes_option(tmp_path):
    bank = empty_bank(tmp_path)
    bank.set(question_key(Q), "Yes, I built APIs and a gRPC streaming system.", label=Q)
    for kw in ({"options": ["Yes", "No"]}, {"popup": True}):
        form = snapshot(
            control(0, "combobox" if "popup" in kw else "select", Q, required=True, **kw)
        )
        a = ufe.analyze(form, make_profile(tmp_path), bank, JobContext(country="India"))
        r = a.resolutions[a.fields[0].fid]
        assert r.status == FILL, kw
        if "options" in kw:
            assert r.option == "Yes"
        else:
            assert r.want is not None and r.want.kind == "yes_no" and r.want.flag is True


def test_askable_skips_files_legal_and_unlabeled_and_orders_required_first(tmp_path):
    a, results = _analysis(
        tmp_path,
        control(0, "text", "What is your favourite editor?"),
        control(1, "text", "Why do you want to work here?", required=True),
        control(2, "file", "Attach"),
        control(3, "text", ""),
        control(4, "text", "I agree to the terms and conditions", required=True),
    )
    items = askable(a, results)
    labels = [i.label for i in items]
    assert labels == ["Why do you want to work here?", "What is your favourite editor?"]
    assert all(i.bank_key and i.bank_key.startswith("q:") for i in items)


def test_country_scoped_questions_default_to_use_once(tmp_path):
    a, results = _analysis(
        tmp_path,
        control(0, "text", "What is your desired salary?", required=True),
        job=JobContext(country=None, countries=("India", "Germany")),
    )
    results[0].detail = "the job is located in more than one country (UK, US)"
    (item,) = askable(a, results)
    assert item.save_default is False


def test_session_answer_fills_an_asked_field_but_never_a_legal_one(tmp_path):
    from jobagent.engine.options import norm

    label = "Why do you want to work here?"
    legal = "I agree to the terms and conditions"
    form = snapshot(
        control(0, "text", label, required=True), control(1, "text", legal, required=True)
    )
    session = {norm(label): "Because.", norm(legal): "yes"}
    a = ufe.analyze(form, make_profile(tmp_path), empty_bank(tmp_path), JobContext(country="India"),
                    session=session)  # fmt: skip
    by = {f.label: a.resolutions[f.fid] for f in a.fields}
    assert by[label].status == FILL and by[label].source == "typed:terminal"
    assert by[legal].status != FILL
    assert a.problems == []  # the plan validator accepts typed:terminal


def test_ask_in_terminal_collects_saves_and_respects_choices(tmp_path, monkeypatch, capsys):
    a, results = _analysis(
        tmp_path,
        control(0, "text", "What is your favourite editor?", required=True),
        control(1, "textarea", "Why do you want to work here?", required=True),
    )
    bank = empty_bank(tmp_path)
    # editor: one line, save (Enter = default yes); why: two paragraphs, then 'n' = use once
    monkeypatch.setattr("sys.stdin", Tty("vim\n\nFirst paragraph.\n\nSecond one.\n.\nn\n"))
    typed = cli_interactive.ask_in_terminal(a, results, bank)
    out = capsys.readouterr().out
    assert typed["what is your favourite editor"] == "vim"
    assert "First paragraph.\n\nSecond one." == typed["why do you want to work here"]
    saved = bank.find_by_label("What is your favourite editor?")
    assert saved and saved[1]["value"] == "vim" and saved[1]["source"] == "terminal"
    assert bank.find_by_label("Why do you want to work here?") is None  # 'n': this form only
    assert "used for this form only" in out


def test_ask_skips_when_not_a_terminal(tmp_path, monkeypatch, capsys):
    a, results = _analysis(tmp_path, control(0, "text", "Favourite editor?", required=True))
    monkeypatch.setattr("sys.stdin", io.StringIO("vim\n"))
    assert cli_interactive.ask_in_terminal(a, results, empty_bank(tmp_path)) == {}
    assert "needs an interactive terminal" in capsys.readouterr().out


def test_learn_candidates_offers_only_hand_typed_fields(tmp_path):
    a, results = _analysis(
        tmp_path,
        control(0, "text", "Favourite editor?", required=True),
        control(1, "text", "Pet name?"),
    )
    found = learn_candidates(a.fields, {0: "vim"}, [])
    assert [(i.label, v) for i, v in found] == [("Favourite editor?", "vim")]


def test_merge_results_replaces_by_control(tmp_path):
    a, results = _analysis(tmp_path, control(0, "text", "A?", required=True),
                           control(1, "text", "B?", required=True))  # fmt: skip
    new = [FieldResult(**{**results[1].__dict__, "status": "verified"})]
    merged = merge_results(results, new, a.fields)
    assert [r.status for r in merged] == ["asked", "verified"]


def test_basic_form_helper_still_importable():
    assert basic_form is not None


def test_learn_candidates_skips_what_the_agent_filled_itself(tmp_path):
    a, results = _analysis(tmp_path, control(0, "text", "Favourite editor?", required=True))
    filled = [FieldResult(**{**results[0].__dict__, "status": "verified"})]
    assert learn_candidates(a.fields, {0: "vim"}, filled) == []


def test_merge_remaps_second_pass_results_onto_the_first_passs_fields(tmp_path):
    """The form re-renders between passes: second-pass ids differ but the question is the same."""
    a, results = _analysis(tmp_path, control(0, "text", "A?", required=True),
                           control(1, "text", "B?", required=True))  # fmt: skip
    moved = FieldResult(**{**results[1].__dict__, "fid": "f99", "ord": 77, "status": "verified"})
    merged = merge_results(results, [moved], a.fields)
    assert merged[1].fid == a.fields[1].fid and merged[1].ord == a.fields[1].ord
    assert merged[1].status == "verified"


def test_typed_salary_is_saved_into_profile_pay_for_the_named_country(
    tmp_path, monkeypatch, capsys
):
    from jobagent.paths import get_paths
    from jobagent.profile.store import load_profile, save_profile

    monkeypatch.setenv("JOBAGENT_HOME", str(tmp_path / "home"))
    paths = get_paths()
    paths.root.mkdir(parents=True, exist_ok=True)
    save_profile(paths, make_profile(tmp_path))
    a, results = _analysis(
        tmp_path,
        control(0, "text", "What is your desired salary for this role?", required=True),
        job=JobContext(country=None, countries=("India", "Germany")),
    )
    # answer, 'y' = save to profile pay, country
    monkeypatch.setattr("sys.stdin", Tty("5200000 INR\ny\nIndia\n"))
    typed = cli_interactive.ask_in_terminal(a, results, empty_bank(tmp_path))
    assert typed
    pay = load_profile(paths).pay["India"]
    assert pay.expected == 5200000 and pay.currency == "INR"
    assert "saved to your profile" in capsys.readouterr().out


def test_lone_dot_at_a_one_line_prompt_means_skip(tmp_path, monkeypatch):
    a, results = _analysis(tmp_path, control(0, "text", "Favourite editor?", required=True))
    monkeypatch.setattr("sys.stdin", Tty(".\n"))
    assert cli_interactive.ask_in_terminal(a, results, empty_bank(tmp_path)) == {}
