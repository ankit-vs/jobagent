"""LLM answer drafting: validation, retry, data boundary, approval flow, projects, resume text."""

from __future__ import annotations

import argparse
import io
import json

import pytest

from jobagent import cli_ai
from jobagent.cli_interactive import _review_draft
from jobagent.engine.fields import Field
from jobagent.engine.learn import Item
from jobagent.engine.llm_answers import (
    AskedQuestion,
    Draft,
    DraftBatch,
    build_prompt,
    draft_answers,
    redact,
    suggest_questions,
    validate_drafts,
)
from jobagent.llm.client import LLMError
from jobagent.paths import Paths
from jobagent.profile.models import (
    CountryTerms,
    Education,
    Employment,
    Identity,
    Links,
    Pay,
    Profile,
    Project,
    Residence,
    ResumeVariant,
)
from jobagent.profile.store import AnswerBank, load_profile, save_profile


class Fake:
    provider, model = "fake", "m"

    def __init__(self, *replies: str) -> None:
        self.replies, self.prompts = list(replies), []

    def generate_json(self, system: str, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.replies.pop(0)


def prof() -> Profile:
    return Profile(
        identity=Identity(
            first_name="Zed", last_name="Qux", email="zed@example.com", phone="+911234567890"
        ),
        current_title="Backend Engineer",
        current_company="Acme",
        years_total=6,
        skill_years={"python": 6},
        pay={"India": Pay(currency="INR", expected=999999)},
        employment=[Employment(company="Acme", title="Engineer", summary="Built billing APIs")],
        projects=[
            Project(
                name="Ledger",
                company="Acme",
                tech=["python"],
                summary="Mail me at a@b.co or +91 98765 43210 see https://x.io/p",
                outcome="cut cost 30%",
            )
        ],
    )


def test_prompt_never_contains_contact_pay_or_identity() -> None:
    q = [AskedQuestion("q1", "Describe a project", "textarea")]
    t = build_prompt(
        q, prof(), job_title="Dev", company="Foo", resume_text="x a@b.co", with_resume=True
    )
    for bad in (
        "zed@example",
        "1234567890",
        "Zed",
        "Qux",
        "999999",
        "a@b.co",
        "98765",
        "https://x.io",
    ):
        assert bad not in t
    assert "Ledger" in t and "cut cost 30%" in t and "Built billing APIs" in t


class Recorder:
    """Records everything that would leave the machine (system prompt and prompt)."""

    provider, model = "fake", "m"

    def __init__(self) -> None:
        self.sent: list[str] = []

    def generate_json(self, system: str, prompt: str) -> str:
        self.sent += [system, prompt]
        return '{"answers": [], "questions": []}'


# One sample per Profile field. Fields that may reach the LLM change what is sent; every other
# field must change NOTHING (an allowed list, not a list of known-bad fields). A new Profile field
# fails test_every_profile_field_has_a_decision until someone decides which side it is on.
SENT_TO_LLM = {
    "current_company": "Acme",
    "current_title": "Engineer",
    "years_total": 7.0,
    "skill_years": {"python": 7.0},
    "employment": [Employment(company="Beta", title="Dev", summary="did things")],
    "education": [Education(school="Gamma U")],
    "projects": [Project(name="Delta")],
}
NEVER_SENT = {
    "identity": Identity(first_name="Canary", last_name="Name", preferred_first_name="Can"),
    "residence": Residence(city="Canarycity", region="Canaryregion", country="India"),
    "links": Links(
        linkedin="https://www.linkedin.com/in/canary",
        github="https://github.com/canary",
        portfolio="https://canary.example.org",
        website="https://canary.example.net",
    ),
    "authorized_countries": ["Germany"],
    "relocation_default": False,
    "work_auth": {"India": CountryTerms(authorized=True, needs_sponsorship=False)},
    "pay": {"India": Pay(currency="INR", current=1, expected=2)},
    "notice_period_days": 45,
    "earliest_start": "Canarystart",
    "how_heard": "Canaryheard",
    "eeo": {"gender": "Canaryeeo"},
    "resumes": [ResumeVariant(name="Canaryresume", path="/x/canary.pdf")],
}


def _everything_sent(profile: Profile) -> str:
    rec = Recorder()
    q = [AskedQuestion("q1", "Describe a project", "textarea")]
    draft_answers(rec, q, profile, job_title="Dev", company="Foo")  # type: ignore[arg-type]
    suggest_questions(rec, profile)  # type: ignore[arg-type]
    return "\n".join(rec.sent)


def test_every_profile_field_has_a_decision() -> None:
    assert set(SENT_TO_LLM) | set(NEVER_SENT) == set(Profile.model_fields)
    assert not set(SENT_TO_LLM) & set(NEVER_SENT)


@pytest.mark.parametrize("field", sorted(NEVER_SENT))
def test_fields_that_must_not_reach_the_llm_change_nothing_sent(field: str) -> None:
    base = _everything_sent(Profile())
    assert _everything_sent(Profile(**{field: NEVER_SENT[field]})) == base


@pytest.mark.parametrize("field", sorted(SENT_TO_LLM))
def test_allowed_fields_do_reach_the_llm(field: str) -> None:
    base = _everything_sent(Profile())
    assert _everything_sent(Profile(**{field: SENT_TO_LLM[field]})) != base


def test_job_fit_prompt_takes_only_job_text_and_skill_names() -> None:
    import inspect

    from jobagent.engine import jd_analysis

    params = set(inspect.signature(jd_analysis.build_prompt).parameters)
    assert params == {"title", "company", "jd", "skills", "years", "max_chars"}


def test_redact() -> None:
    r = redact("me@x.com +91 98765-43210 https://linkedin.com/in/a github.com/b")
    assert "@" not in r and "98765" not in r and "linkedin" not in r and "github" not in r


def good(**kw: object) -> str:
    d = {
        "id": "q1",
        "answer": "I built Ledger.",
        "confidence": "high",
        "grounded_in": ["project: Ledger"],
        "needs_user": False,
    } | kw
    return json.dumps({"answers": [d]})


def test_valid_draft_and_fenced_json() -> None:
    q = [AskedQuestion("q1", "Tell us about a project", "textarea")]
    out = draft_answers(Fake("```json\n" + good() + "\n```"), q, prof())
    assert [d.answer for d in out] == ["I built Ledger."]


def test_invalid_json_retries_once_then_raises() -> None:
    q = [AskedQuestion("q1", "x?", "text")]
    f = Fake("nope", good())
    assert draft_answers(f, q, prof())
    assert len(f.prompts) == 2
    with pytest.raises(LLMError):
        draft_answers(Fake("nope", "still nope"), q, prof())


@pytest.mark.parametrize(
    "kw",
    [
        {"needs_user": True},
        {"grounded_in": []},
        {"answer": ""},
        {"id": "q9"},
    ],
)
def test_ungrounded_or_unwanted_drafts_dropped(kw: dict[str, object]) -> None:
    q = [AskedQuestion("q1", "x?", "text")]
    assert validate_drafts(DraftBatch.model_validate(json.loads(good(**kw))), q) == []


def test_options_must_match() -> None:
    q = [AskedQuestion("q1", "Open to remote?", "select", ["Select...", "Yes", "No"])]
    ok = validate_drafts(DraftBatch.model_validate(json.loads(good(answer="yes"))), q)
    assert ok[0].answer == "Yes"
    bad = validate_drafts(DraftBatch.model_validate(json.loads(good(answer="Maybe"))), q)
    assert bad == []


def test_suggest_questions_dedupes_and_validates() -> None:
    r = json.dumps(
        {
            "questions": [
                {"question": "Describe a challenging project", "kind": "text"},
                {"question": "Describe a challenging project!", "kind": "text"},
                {"question": "Do you have Kubernetes experience?", "kind": "yes_no"},
            ]
        }
    )
    out = suggest_questions(Fake(r), prof(), count=5)
    assert len(out) == 2


def item(label: str = "Describe a project", key: str | None = "q:abcdef0123") -> Item:
    f = Field(ord=1, type="textarea", label=label, required=True)
    return Item(f, "no verified answer", True, None, [], key, True)


class Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_review_draft_accept_edit_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    d = Draft("q1", "Drafted.", "high", ["resume"])
    for typed, want in [("\n", ("Drafted.", "llm-approved")), ("s\n", ("", ""))]:
        monkeypatch.setattr("sys.stdin", Tty(typed))
        assert _review_draft(item(), d) == want
    monkeypatch.setattr("sys.stdin", Tty("e\nMy own\n.\n"))
    assert _review_draft(item(), d) == ("My own", "terminal")


def test_profile_only_items_are_never_sent(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    paths = Paths(tmp_path)
    fake = Fake(good())
    monkeypatch.setattr(cli_ai, "make_client", lambda cfg: (fake, ""))
    monkeypatch.setattr(cli_ai, "config_for", lambda p: None)
    out = cli_ai.ai_drafts(
        paths,
        prof(),
        AnswerBank.load(paths),
        [item("Desired salary?", key=None), item("Describe a project")],
    )
    assert list(out) == ["describe a project"]
    assert "salary" not in fake.prompts[0].lower()
    none = cli_ai.ai_drafts(paths, prof(), AnswerBank.load(paths), [item("Desired salary?", None)])
    assert none == {} and len(fake.prompts) == 1  # no call when nothing is eligible


def test_projects_add_list_remove(tmp_path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    paths = Paths(tmp_path)
    save_profile(paths, Profile())
    monkeypatch.setattr(
        "sys.stdin", Tty("Proj\nAcme\nLead\npython, go\nDid things\n.\n30% faster\n")
    )
    ns = argparse.Namespace(names=["add"], force_input=True)
    assert cli_ai.projects_cmd(paths, ns) == 0
    p = load_profile(paths)
    assert p and p.projects[0].tech == ["python", "go"] and p.projects[0].outcome == "30% faster"
    assert cli_ai.projects_cmd(paths, argparse.Namespace(names=["remove", "nope"])) == 1
    assert cli_ai.projects_cmd(paths, argparse.Namespace(names=["remove", "proj"])) == 0
    p = load_profile(paths)
    assert p and p.projects == []


def test_resume_text_import_redacts_and_is_private(tmp_path) -> None:  # type: ignore[no-untyped-def]
    paths = Paths(tmp_path)
    src = tmp_path / "r.txt"
    src.write_text("Jane Doe jane@x.com +91 98765 43210\n" + "Built systems. " * 30)
    assert cli_ai.resume_text_cmd(paths, argparse.Namespace(names=["import", str(src)])) == 0
    t = paths.resume_text_file.read_text()
    assert "@" not in t and "98765" not in t
    assert oct(paths.resume_text_file.stat().st_mode & 0o777) == "0o600"
    assert cli_ai.resume_text_cmd(paths, argparse.Namespace(names=["import", "/nope"])) == 1


def test_questions_cmd_saves_answers(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    paths = Paths(tmp_path)
    save_profile(paths, prof())
    r = json.dumps(
        {"questions": [{"question": "Do you have Kubernetes experience?", "kind": "yes_no"}]}
    )
    monkeypatch.setattr(cli_ai, "make_client", lambda cfg: (Fake(r), ""))
    monkeypatch.setattr(cli_ai, "config_for", lambda p: None)
    monkeypatch.setattr("sys.stdin", Tty("yes\n"))
    ns = argparse.Namespace(count=5, force_input=True)
    assert cli_ai.questions_cmd(paths, ns) == 0
    bank = AnswerBank.load(paths)
    (e,) = bank.entries.values()
    assert e["value"] == "Yes" and e["source"] == "profile-questions"


def test_low_confidence_kept_and_drop_reasons_reported() -> None:
    q = [AskedQuestion("q1", "a?", "text"), AskedQuestion("q2", "b?", "text")]
    trace: list[str] = []
    out = draft_answers(Fake(good(confidence="low")), q, prof(), trace=trace)
    assert [d.confidence for d in out] == ["low"]
    assert any(t.startswith("q2 ") for t in trace) and any(t.startswith("raw:") for t in trace)
    t2: list[str] = []
    draft_answers(Fake(good(needs_user=True)), q[:1], prof(), trace=t2)
    assert any("does not cover" in t for t in t2)


def test_parse_amount_words_and_symbols() -> None:
    from jobagent.cli_interactive import parse_amount

    assert parse_amount("90000 Pounds") == (90000, "GBP")
    assert parse_amount("$150,000") == (150000, "USD")
    assert parse_amount("5200000 INR") == (5200000, "INR")
    assert parse_amount("5200000") == (5200000, "")
    assert parse_amount("lots") is None


def test_project_long_role_is_accepted() -> None:
    Project(name="x" * 150, role="Lead " * 60)


def test_resume_text_from_docx_and_latin1_txt(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import zipfile

    paths = Paths(tmp_path)
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>Line {i} built agents</w:t></w:r></w:p>" for i in range(30))
    xml = f'<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    d = tmp_path / "r.docx"
    with zipfile.ZipFile(d, "w") as z:
        z.writestr("word/document.xml", xml)
    assert cli_ai.resume_text_cmd(paths, argparse.Namespace(names=["import", str(d)])) == 0
    assert "Line 3 built agents" in paths.resume_text_file.read_text()
    t = tmp_path / "l.txt"
    t.write_bytes(("Café résumé " * 40).encode("latin-1"))
    assert cli_ai.resume_text_cmd(paths, argparse.Namespace(names=["import", str(t)])) == 0
    bad = tmp_path / "x.pdf"
    bad.write_bytes(b"not a pdf")
    assert cli_ai.resume_text_cmd(paths, argparse.Namespace(names=["import", str(bad)])) == 1


def test_pay_choice_uses_saved_figure(monkeypatch: pytest.MonkeyPatch) -> None:
    from jobagent.cli_interactive import _pay_choice

    it = item("Desired salary?", key=None)
    it.intent = "compensation.expected"
    monkeypatch.setattr("sys.stdin", Tty("\n"))
    assert _pay_choice(it, {"United States": "120000 USD"}) == "120000 USD"
    monkeypatch.setattr("sys.stdin", Tty("n\n"))
    assert _pay_choice(it, {"United States": "120000 USD"}) == ""
    monkeypatch.setattr("sys.stdin", Tty("united k\n"))
    two = {"United States": "120000 USD", "United Kingdom": "90000 GBP"}
    assert _pay_choice(it, two) == "90000 GBP"


def test_edited_saved_answer_is_offered_for_update(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from jobagent.cli_interactive import _agent_filled, _offer_updates, _readable
    from jobagent.engine.executor import FieldResult

    bank = AnswerBank.load(Paths(tmp_path))
    bank.set("q:abcdef0123", "Old text", label="AI question", source="terminal")
    f = Field(ord=4, type="textarea", label="AI question")
    r = FieldResult("f4", 4, "AI question", "textarea", False, None, "rule", 1.0, "fill",
                    "answer_bank:q:abcdef0123", True, "verified")  # fmt: skip
    assert _readable([f]) == [f]  # every readable field is read now (v0.9.0)
    assert _agent_filled([r]) == {"ai question"}
    monkeypatch.setattr("sys.stdin", Tty("\n"))
    assert _offer_updates([f], {4: "New text"}, [r], bank) == 1
    assert bank.get("q:abcdef0123")["value"] == "New text"
    assert _offer_updates([f], {4: "New text"}, [r], bank) == 0  # unchanged: nothing to ask


def test_answers_show_key_and_full(tmp_path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    from jobagent import cli_profile

    monkeypatch.setenv("JOBAGENT_HOME", str(tmp_path))
    b = AnswerBank.load(Paths(tmp_path))
    b.set("q:abcdef0123", "Full text here", label="Q?", source="terminal")
    b.save()
    ns = argparse.Namespace(action="show", key="q:abcdef0123", intents=False, full=False)
    assert cli_profile.cmd_answers(ns) == 0
    assert "Full text here" in capsys.readouterr().out
    ns = argparse.Namespace(action="show", key=None, intents=False, full=True)
    assert cli_profile.cmd_answers(ns) == 0
    assert "Full text here" in capsys.readouterr().out


def test_resume_text_from_a_real_pdf(tmp_path) -> None:  # type: ignore[no-untyped-def]
    pytest.importorskip("pypdf")
    reportlab = pytest.importorskip("reportlab.pdfgen.canvas")
    pdf = tmp_path / "r.pdf"
    c = reportlab.Canvas(str(pdf))
    for i in range(30):
        c.drawString(50, 800 - 20 * i, f"Built agentic systems line {i} with Python")
    c.save()
    paths = Paths(tmp_path)
    assert cli_ai.resume_text_cmd(paths, argparse.Namespace(names=["import", str(pdf)])) == 0
    assert "agentic systems line 7" in paths.resume_text_file.read_text()
