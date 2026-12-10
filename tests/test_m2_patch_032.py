"""v0.3.2: focus preferences, --rescore, `agent prefs`, smarter recheck, 'Senior ... Engineer I'."""

import json

from tests.test_m2_analyzer import GOOD_JD, add, state

from jobagent import db
from jobagent.cli import main
from jobagent.config import Config, PreferencesConfig
from jobagent.engine.analyzer import rescore
from jobagent.engine.scoring import focus_score
from jobagent.engine.seniority import BELOW, SENIOR_UP, title_level
from jobagent.engine.skills import default_book

AGENTIC_JD = (
    GOOD_JD
    + "\nYou will build agentic AI systems: multi-agent orchestration with LangGraph and MCP."
)


def test_senior_word_beats_engineer_grade_numeral():
    assert title_level("Senior Forward Deployed Engineer I (AI Infra)") == SENIOR_UP
    assert title_level("Software Engineer I") == BELOW
    assert title_level("Junior Engineer II") == BELOW


def test_focus_score_prefers_agentic_over_generic():
    prefs = PreferencesConfig()
    agentic, hits = focus_score("Senior Agentic AI Engineer", AGENTIC_JD, prefs)
    generic, _ = focus_score("Senior Backend Engineer", "Build REST services in Java.", prefs)
    llm_only, _ = focus_score(
        "Senior ML Engineer", "LLM and RAG pipelines, machine learning.", prefs
    )
    assert agentic > llm_only > generic
    assert "agentic" in hits and "langgraph" in hits
    assert "user agent" not in " ".join(hits)  # plain 'agent' is not a keyword


def test_focus_none_when_unconfigured():
    empty = PreferencesConfig(primary_focus=[], secondary_focus=[])
    assert focus_score("x", "y", empty)[0] is None


def test_rescore_moves_jobs_across_threshold_without_page_loads(conn):
    book = default_book()
    a = add(conn, "1", title="Senior Agentic AI Engineer", jd=AGENTIC_JD)
    b = add(conn, "2", title="Senior Backend Engineer", jd=GOOD_JD)
    from jobagent.engine.analyzer import run_analysis

    cfg = Config(min_score_to_apply=0)
    run_analysis(conn, cfg, book, run_id=None, fetch=None)  # everything READY at threshold 0
    assert state(conn, "1") == state(conn, "2") == "READY" and a and b
    strict = Config(min_score_to_apply=100, min_auto_apply_score=100)  # nothing passes any more
    out = rescore(conn, strict, book, run_id=None)
    assert out.examined == 2 and state(conn, "1") == "SKIPPED_LOW_SCORE"
    back = rescore(conn, cfg, book, run_id=None)  # and back again, no description fetch needed
    assert back.ready == 2 and state(conn, "2") == "READY"


def test_prefs_cli_roundtrip_and_validation(home, capsys):
    assert main(["init"]) == 0
    capsys.readouterr()
    assert (
        main(
            ["prefs", "set", "--add-primary", "computer use,browser agent", "--focus-weight", "0.4"]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "computer use" in out and "0.4" in out
    cfg = json.loads(home.config_file.read_text())
    assert cfg["scoring"]["focus"] == 0.4 and "langgraph" in cfg["preferences"]["primary_focus"]
    assert main(["prefs", "set", "--focus-weight", "-1"]) == 1  # invalid: nothing written
    assert json.loads(home.config_file.read_text())["scoring"]["focus"] == 0.4


def test_recheck_refreshes_stale_reason_and_skips_closed(home, capsys):
    assert main(["init"]) == 0
    conn = db.connect(home.db_file)
    add(conn, "1", title="Manager, RAG/LLM Specialist", location="Gurugram")
    add(conn, "2", location="United States (Remote)No longer accepting applicationsNotesAdd note")
    conn.execute("UPDATE jobs SET raw_text=location WHERE linkedin_job_id='2'")
    # simulate the old v0.3.0 parking with a stale 'location' reason
    for jid in ("1", "2"):
        conn.execute(
            "UPDATE jobs SET state='AWAITING_DECISION', decision_kind='location', "
            "state_reason='location outside your list (India is not in your list)' "
            "WHERE linkedin_job_id=?",
            (jid,),
        )
    conn.commit()
    conn.close()
    assert main(["review", "--recheck"]) == 0
    assert "1 skipped" in capsys.readouterr().out
    conn = db.connect(home.db_file)
    assert state(conn, "2") == "SKIPPED_FILTER"
    row = conn.execute(
        "SELECT decision_kind, state_reason FROM jobs WHERE linkedin_job_id='1'"
    ).fetchone()
    assert row["decision_kind"] == "seniority" and "management" in row["state_reason"]
    conn.close()
