"""v0.4.0: profile models, store, answer bank, `agent profile`, `agent answers`."""

import os
import stat

import pytest
import yaml

from jobagent.cli import main
from jobagent.profile.models import Identity, Pay, Profile, normalize_phone, parse_yes_no
from jobagent.profile.store import (
    AnswerBank,
    ProfileError,
    load_profile,
    mask_email,
    mask_phone,
    save_profile,
)
from m3_data import profile_dict


def feed(monkeypatch, answers):
    it = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(it))


def test_phone_needs_country_code():
    assert normalize_phone("+91 98765 43210").startswith("+91")
    with pytest.raises(ValueError):
        normalize_phone("98765 43210")
    with pytest.raises(ValueError):
        Identity(phone="12345")


def test_yes_no_parser():
    assert parse_yes_no("Yes") is True and parse_yes_no("n") is False
    assert parse_yes_no("maybe") is None


def test_unknown_profile_keys_rejected(tmp_path):
    d = profile_dict(tmp_path)
    d["salary_guess"] = 5
    with pytest.raises(Exception):  # noqa: B017 - pydantic extra=forbid
        Profile.model_validate(d)


def test_pay_currency_validated():
    with pytest.raises(Exception):  # noqa: B017
        Pay(currency="XXXX", expected=1)


def test_store_roundtrip_and_permissions(home, tmp_path):
    p = Profile.model_validate(profile_dict(tmp_path))
    save_profile(home, p)
    assert stat.S_IMODE(os.stat(home.profile_file).st_mode) == 0o600
    again = load_profile(home)
    assert again is not None and again.identity.email == p.identity.email
    save_profile(home, p)  # second save keeps a backup
    assert home.profile_file.with_suffix(".yaml.bak").exists() or list(
        home.root.glob("profile.yaml*.bak")
    )


def test_invalid_profile_file_is_an_error(home):
    home.root.mkdir(parents=True, exist_ok=True)
    home.profile_file.write_text("identity: {phone: '123'}\n")
    with pytest.raises(ProfileError):
        load_profile(home)


def test_masking():
    assert "test.person" not in mask_email("test.person@example.com")
    assert mask_phone("+91 98765 43210").endswith("43210"[-2:])
    assert "98765" not in mask_phone("+91 98765 43210")


def test_answer_bank_rules(home):
    bank = AnswerBank.load(home)
    bank.set("referral.source", "LinkedIn")
    with pytest.raises(KeyError):
        bank.set("not.an.intent", "x")
    with pytest.raises(KeyError):
        bank.set("legal.attest", "yes")  # never auto
    with pytest.raises(KeyError):
        bank.set("compensation.expected", "5")  # profile-only
    with pytest.raises(ValueError):
        bank.set("referral.source", "  ")
    with pytest.raises(KeyError):
        bank.remove("nope")
    bank.save()
    assert stat.S_IMODE(os.stat(home.answers_file).st_mode) == 0o600
    assert AnswerBank.load(home).get("referral.source")["verified"] is True


def test_profile_check_and_show_masked(home, tmp_path, capsys):
    save_profile(home, Profile.model_validate(profile_dict(tmp_path)))
    assert main(["init"]) == 0
    assert main(["profile", "show"]) == 0
    out = capsys.readouterr().out
    assert "test.person@example.com" not in out and "98765 43210" not in out
    assert main(["profile", "show", "--reveal"]) == 0
    assert "test.person@example.com" in capsys.readouterr().out
    assert main(["profile", "check"]) == 0


def test_profile_check_fails_when_incomplete(home, capsys):
    assert main(["init"]) == 0
    assert main(["profile", "check"]) == 1
    assert "no profile yet" in capsys.readouterr().out


def test_wizard_all_or_nothing_on_bad_input(home, monkeypatch, capsys):
    assert main(["init"]) == 0
    # first name, last name, preferred, then three bad emails -> gives up, saves nothing
    feed(monkeypatch, ["Test", "Person", "", "nope", "nope", "nope"])
    assert main(["profile", "--section", "identity", "--force-input"]) == 1
    assert not home.profile_file.exists()
    assert "Nothing was saved" in capsys.readouterr().err


def test_wizard_identity_residence_saved(home, monkeypatch):
    assert main(["init"]) == 0
    feed(monkeypatch, ["Test", "Person", "", "t@example.com", "+91 98765 43210"])
    assert main(["profile", "--section", "identity", "--force-input"]) == 0
    feed(monkeypatch, ["Pune", "Maharashtra", "India"])
    assert main(["profile", "--section", "residence", "--force-input"]) == 0
    p = load_profile(home)
    assert p.identity.first_name == "Test" and p.residence.city == "Pune"
    assert stat.S_IMODE(os.stat(home.profile_file).st_mode) == 0o600


def test_wizard_countries_asks_per_accepted_country(home, monkeypatch):
    assert main(["init"]) == 0  # default config accepts India (and others)
    from jobagent.cli_profile import _accepted_countries

    countries = _accepted_countries(home)
    assert countries
    answers: list[str] = []
    for _c in countries:
        answers += ["yes", "", "100", "200"]
    feed(monkeypatch, answers)
    assert main(["profile", "--section", "countries", "--force-input"]) == 0
    p = load_profile(home)
    assert set(p.work_auth) == set(countries)
    assert p.work_auth[countries[0]].willing_to_relocate is True


def test_resumes_add_remove_reject_unknown(home, tmp_path, capsys):
    assert main(["init"]) == 0
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    txt = tmp_path / "a.txt"
    txt.write_text("x")
    assert main(["profile", "resumes", "add", "main", str(pdf)]) == 0
    assert main(["profile", "resumes", "add", "bad", str(txt)]) == 1  # not a PDF
    assert main(["profile", "resumes", "add", "gone", str(tmp_path / "nope.pdf")]) == 1
    assert main(["profile", "resumes", "add", "main", str(pdf)]) == 1  # duplicate name
    assert main(["profile", "resumes", "remove", "ghost"]) == 1  # unknown name rejected
    assert [r.name for r in load_profile(home).resumes] == ["main"]
    assert load_profile(home).resumes[0].default is True
    assert main(["profile", "resumes", "remove", "main"]) == 0
    assert load_profile(home).resumes == []
    capsys.readouterr()


def test_answers_cli(home, capsys):
    assert main(["init"]) == 0
    assert main(["answers", "set", "referral.source", "LinkedIn"]) == 0
    assert main(["answers", "set", "bogus.key", "x"]) == 1
    assert main(["answers", "set", "legal.attest", "yes"]) == 1
    assert main(["answers", "set", "--question", "Favourite editor?", "--value", "vim"]) == 0
    saved = yaml.safe_load(home.answers_file.read_text())["answers"]
    assert any(k.startswith("q:") and v["value"] == "vim" for k, v in saved.items())
    assert main(["answers", "remove", "nope"]) == 1
    assert main(["answers", "remove", "referral.source"]) == 0
    data = yaml.safe_load(home.answers_file.read_text())
    assert "referral.source" not in data["answers"]
    assert main(["answers", "show", "--intents"]) == 0
    capsys.readouterr()


def test_doctor_profile_check(home, tmp_path):
    from jobagent.doctor import _check_profile

    r = _check_profile(home)
    assert r.status == "WARN"  # no profile yet
    save_profile(home, Profile.model_validate(profile_dict(tmp_path)))
    assert _check_profile(home).status == "PASS"
    os.chmod(home.profile_file, 0o644)
    assert _check_profile(home).status == "WARN"
    home.profile_file.write_text("identity: {phone: '1'}")
    assert _check_profile(home).status == "FAIL"


def test_authorized_command_set_add_remove_reject_unknown(home, capsys):
    assert main(["init"]) == 0
    assert main(["profile", "authorized"]) == 0
    assert "Not set yet" in capsys.readouterr().out
    assert main(["profile", "authorized", "set", "India,", "united", "kingdom"]) == 0
    assert load_profile(home).authorized_countries == ["India", "United Kingdom"]
    assert main(["profile", "authorized", "add", "Germany"]) == 0
    assert main(["profile", "authorized", "set", "Atlantis"]) == 1  # unknown: nothing changed
    assert main(["profile", "authorized", "remove", "France"]) == 1  # not in the list
    assert load_profile(home).authorized_countries == ["India", "United Kingdom", "Germany"]
    assert main(["profile", "authorized", "remove", "Germany"]) == 0
    assert main(["profile", "authorized", "none"]) == 0
    assert load_profile(home).authorized_countries == []
    assert main(["profile", "authorized", "bogus"]) == 1


def test_authorization_wizard_section(home, monkeypatch):
    assert main(["init"]) == 0
    feed(monkeypatch, ["Atlantis", "India, New Zealand"])  # unknown re-asked, then accepted
    assert main(["profile", "--section", "authorization", "--force-input"]) == 0
    assert load_profile(home).authorized_countries == ["India", "New Zealand"]


def test_multiparagraph_answer_is_read_until_a_lone_dot(home, monkeypatch, capsys):
    import io

    from jobagent import prompts

    text = (
        "First paragraph.\n\nSecond paragraph with a dot.\nthird line\n.\nrm -rf /tmp/never-run\n"
    )
    stream = io.StringIO(text)
    got = prompts.read_multiline(stream)
    assert got == "First paragraph.\n\nSecond paragraph with a dot.\nthird line"
    assert stream.read() == "rm -rf /tmp/never-run\n"  # nothing after the marker was consumed
    assert prompts.read_multiline(io.StringIO("only line")) == "only line"  # EOF ends it
    assert "3 paragraph" not in prompts.describe(got) and "2 paragraph" in prompts.describe(got)


def test_answers_set_from_file_and_multiline_stdin(home, tmp_path, monkeypatch):
    import io

    assert main(["init"]) == 0
    q = "How do you utilize AI in your day-to-day workflows?"
    f = tmp_path / "a.txt"
    f.write_text("Para one.\n\nPara two.\n", encoding="utf-8")
    assert main(["answers", "set", "--question", q, "--file", str(f)]) == 0
    from jobagent.profile.store import AnswerBank, question_key

    entry = AnswerBank.load(home).get(question_key(q))
    assert entry and entry["value"] == "Para one.\n\nPara two."
    assert main(["answers", "set", "--question", q, "--file", str(tmp_path / "nope.txt")]) == 1
    big = tmp_path / "big.txt"
    big.write_text("x" * 9000, encoding="utf-8")
    assert main(["answers", "set", "--question", q, "--file", str(big)]) == 1
    monkeypatch.setattr("sys.stdin", io.StringIO("A\n\nB\n.\n"))
    assert main(["answers", "set", "--question", "Why this team?"]) == 0
    assert AnswerBank.load(home).get(question_key("Why this team?"))["value"] == "A\n\nB"


def test_review_answer_free_text_reads_all_pasted_lines(home, monkeypatch, tmp_path):
    import io

    from jobagent import db, repo

    assert main(["init"]) == 0
    c = db.connect(home.db_file)
    n = db.add_job(c, "9001", title="t", company="c", location="Pune, India")
    repo.queue_question(c, n, "boards.greenhouse.io", "Describe a project?", "textarea", [], True,
                        None, "no verified answer")  # fmt: skip
    c.close()
    monkeypatch.setattr("sys.stdin", io.StringIO("Line one\n\nLine two\n.\nleftover\n"))
    assert main(["review", "--answer", "1"]) == 0
    from jobagent.profile.store import AnswerBank, question_key

    assert (
        AnswerBank.load(home).get(question_key("Describe a project?"))["value"]
        == "Line one\n\nLine two"
    )
