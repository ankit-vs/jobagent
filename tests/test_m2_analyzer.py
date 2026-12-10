import json

import pytest

from jobagent import db, repo
from jobagent.cli import main
from jobagent.config import Config
from jobagent.engine.analyzer import run_analysis
from jobagent.engine.skills import default_book
from jobagent.llm.client import LLMClient, LLMError
from jobagent.state_machine import ALLOWED, JobState

GOOD_JD = (
    "We are hiring. You will build RAG and LLM systems in Python with PyTorch on Azure, using "
    "FastAPI, Docker and PostgreSQL. 7+ years of experience. Remote friendly.\n" * 3
)
WEAK_JD = "Looking for Cobol, Fortran and Perl experts, 10+ years of experience.\n" * 6


class FakeLLM(LLMClient):
    def __init__(self, answer=None, fail=None):
        super().__init__("gemini", "m", "k", min_interval=0)
        self.answer, self.fail = answer, fail

    def generate_json(self, system, prompt):
        self.calls += 1
        if self.fail:
            raise self.fail
        return json.dumps(
            self.answer
            or {"role_fit": 90, "seniority": "senior", "min_years_required": 7, "summary": "ok"}
        )


def add(conn, jid, title="Senior AI Engineer", location="Pune, India (Remote)", jd=None, **kw):
    n = db.add_job(conn, jid, title=title, company="Acme", location=location, **kw)
    conn.execute("UPDATE jobs SET in_saved=1, apply_type='unknown' WHERE id=?", (n,))
    if jd:
        repo.save_description(conn, n, jd, "ok")
    return n


def state(conn, jid):
    return conn.execute("SELECT state FROM jobs WHERE linkedin_job_id=?", (jid,)).fetchone()[0]


def test_new_states_are_in_the_machine():
    assert JobState.AWAITING_DECISION in ALLOWED
    assert ALLOWED[JobState.AWAITING_DECISION] == {JobState.DISCOVERED, JobState.SKIPPED_FILTER}


def test_full_flow_ready_low_and_filtered(conn):
    add(conn, "1", jd=GOOD_JD)
    add(conn, "2", title="Senior COBOL Dev", jd=WEAK_JD)
    add(conn, "3", title="Junior Engineer")
    s = run_analysis(conn, Config(), default_book(), run_id=None, client=FakeLLM())
    assert state(conn, "1") == "READY" and state(conn, "2") == "SKIPPED_LOW_SCORE"
    assert state(conn, "3") == "SKIPPED_FILTER"
    assert (s.ready, s.low_score, s.skipped) == (1, 1, 1)
    row = conn.execute("SELECT * FROM jobs WHERE linkedin_job_id='1'").fetchone()
    detail = json.loads(row["score_detail"])
    assert row["score"] >= 60 and row["country"] == "India" and row["work_mode"] == "remote"
    assert detail["llm"]["role_fit"] == 90 and "python" in detail["matched"]
    events = [r[0] for r in conn.execute(
        "SELECT to_state FROM events WHERE job_id=? ORDER BY id", (row["id"],))]  # fmt: skip
    assert events == ["DISCOVERED", "ANALYZED", "READY"]


def test_rerun_is_idempotent(conn):
    add(conn, "1", jd=GOOD_JD)
    add(conn, "2", location="Warsaw, Poland")
    run_analysis(conn, Config(), default_book(), run_id=None)
    snap = [tuple(r) for r in conn.execute("SELECT id, state, score, updated_at FROM jobs")]
    n_events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    s = run_analysis(conn, Config(), default_book(), run_id=None)
    assert s.examined == 0
    assert [tuple(r) for r in conn.execute("SELECT id, state, score, updated_at FROM jobs")] == snap
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == n_events


def test_out_of_list_location_waits_then_review_continues(conn):
    add(conn, "9", location="Warsaw, Poland (Remote)", jd=GOOD_JD)
    run_analysis(conn, Config(), default_book(), run_id=None)
    assert state(conn, "9") == "AWAITING_DECISION"
    assert [r["linkedin_job_id"] for r in repo.pending_decisions(conn)] == ["9"]
    assert repo.decide(conn, "9", approve=True) == "approved"
    assert state(conn, "9") == "DISCOVERED"
    run_analysis(conn, Config(), default_book(), run_id=None)
    assert state(conn, "9") == "READY"  # approved location is not asked again
    assert repo.decide(conn, "9", True).startswith("not waiting")


def test_reject_skips(conn):
    add(conn, "9", location="Warsaw, Poland")
    run_analysis(conn, Config(), default_book(), run_id=None)
    assert repo.decide(conn, "9", approve=False) == "rejected"
    assert state(conn, "9") == "SKIPPED_FILTER"
    assert repo.decide(conn, "404", True) == "not found"


def test_selection_all_ignores_filters_and_score(conn):
    add(conn, "1", location="Warsaw, Poland", title="Junior Engineer", jd=WEAK_JD)
    run_analysis(conn, Config(selection="all"), default_book(), run_id=None)
    assert state(conn, "1") == "READY"


def test_unlevelled_title_uses_jd_years_then_asks(conn):
    add(conn, "1", title="AI Engineer", jd=GOOD_JD)  # 7+ years -> pass
    add(conn, "2", title="AI Engineer", jd="We use python. " * 30)  # no years, no LLM -> ask
    run_analysis(conn, Config(), default_book(), run_id=None)
    assert state(conn, "1") == "READY" and state(conn, "2") == "AWAITING_DECISION"
    assert (
        conn.execute("SELECT decision_kind FROM jobs WHERE linkedin_job_id='2'").fetchone()[0]
        == "seniority"
    )


def test_no_jd_means_pending_not_scored(conn):
    add(conn, "1")
    s = run_analysis(conn, Config(), default_book(), run_id=None)
    assert s.pending_jd == 1 and state(conn, "1") == "DISCOVERED"
    s = run_analysis(conn, Config(), default_book(), run_id=None, use_jd=False)
    assert s.pending_jd == 1


def test_fetcher_is_lazy_limited_and_handles_closed_and_applied(conn):
    for i in range(1, 6):
        add(conn, str(i))
    seen = []

    def fetch(row):
        seen.append(row["linkedin_job_id"])
        jid = row["linkedin_job_id"]
        if jid == "1":
            return "", "empty", True, False
        if jid == "2":
            return "", "empty", False, True
        return GOOD_JD, "ok", False, False

    s = run_analysis(conn, Config(), default_book(), run_id=None, fetch=fetch, fetch_limit=3)
    assert seen == ["1", "2", "3"] and s.jd_fetched == 3 and s.pending_jd == 2
    assert state(conn, "1") == "SKIPPED_FILTER" and state(conn, "2") == "ALREADY_APPLIED"
    assert state(conn, "3") == "READY" and state(conn, "4") == "DISCOVERED"
    # a stored description is never fetched again
    seen.clear()
    run_analysis(conn, Config(), default_book(), run_id=None, fetch=fetch, fetch_limit=5)
    assert "3" not in seen


def test_fetch_budget_exhausted_leaves_job_pending(conn):
    add(conn, "1")
    s = run_analysis(conn, Config(), default_book(), run_id=None,
                     fetch=lambda r: ("", "not_fetched", False, False), fetch_limit=5)  # fmt: skip
    assert s.pending_jd == 1 and s.jd_fetched == 0 and state(conn, "1") == "DISCOVERED"
    assert conn.execute("SELECT description FROM jobs").fetchone()[0] is None


def test_llm_quota_failure_falls_back_to_rules_and_stops_calling(conn):
    add(conn, "1", jd=GOOD_JD)
    add(conn, "2", jd=GOOD_JD + " different")
    llm = FakeLLM(fail=LLMError("quota", quota=True))
    s = run_analysis(conn, Config(), default_book(), run_id=None, client=llm)
    assert llm.calls == 1 and s.llm_failed == 1  # second job: no more calls this run
    assert state(conn, "1") == "READY" and state(conn, "2") == "READY"
    d = json.loads(
        conn.execute("SELECT score_detail FROM jobs WHERE linkedin_job_id='1'").fetchone()[0]
    )
    assert d["parts"]["llm_fit"] is None


def test_dry_run_writes_nothing(conn):
    add(conn, "1", jd=GOOD_JD)
    add(conn, "2", location="Warsaw, Poland")
    before = [tuple(r) for r in conn.execute("SELECT * FROM jobs")]
    s = run_analysis(conn, Config(), default_book(), run_id=None, dry_run=True)
    assert s.ready == 1 and s.awaiting == 1
    assert [tuple(r) for r in conn.execute("SELECT * FROM jobs")] == before


def test_closed_resolution_skips_job(conn):
    n = add(conn, "1")
    repo.save_resolution(conn, n, status="closed", error=None)
    assert state(conn, "1") == "SKIPPED_FILTER"


def test_resolvable_includes_ready(conn):
    n = add(conn, "1", jd=GOOD_JD)
    run_analysis(conn, Config(), default_book(), run_id=None)
    assert state(conn, "1") == "READY"
    assert [r["id"] for r in repo.select_resolvable(conn, 10)] == [n]


def test_description_never_overwritten_by_empty_read(conn):
    n = add(conn, "1", jd=GOOD_JD)
    repo.save_description(conn, n, "", "empty")
    row = conn.execute("SELECT description, jd_status FROM jobs WHERE id=?", (n,)).fetchone()
    assert row["description"] == GOOD_JD and row["jd_status"] == "ok"


# --- CLI -----------------------------------------------------------------------------------------


@pytest.fixture
def cli_home(home):
    assert main(["init"]) == 0
    return home


def test_init_creates_skills_yaml_and_latest_schema(cli_home, capsys):
    assert (cli_home.root / "skills.yaml").exists()
    conn = db.connect(cli_home.db_file)
    assert db.schema_version(conn) == db.LATEST_VERSION
    conn.close()


def test_review_and_rank_cli(cli_home, capsys):
    conn = db.connect(cli_home.db_file)
    add(conn, "1", jd=GOOD_JD)
    add(conn, "2", location="Warsaw, Poland")
    conn.close()
    assert main(["analyze", "--no-llm", "--no-jd"]) == 0  # card filters only
    capsys.readouterr()
    assert main(["review"]) == 0
    out = capsys.readouterr().out
    assert "2  [location]" in out and "waiting for your decision" in out
    assert main(["review", "--approve", "2"]) == 0
    assert "2: approved" in capsys.readouterr().out
    assert main(["analyze", "--no-llm", "--fetch-limit", "0"]) == 0
    capsys.readouterr()
    assert main(["rank", "--top", "5"]) == 0
    assert "(1 shown" in capsys.readouterr().out  # only job 1 has a stored description


def test_llm_commands(cli_home, monkeypatch, capsys):
    monkeypatch.delenv("JOBAGENT_LLM_API_KEY", raising=False)
    monkeypatch.setattr("jobagent.llm.keychain.get_key", lambda p: None)
    assert main(["llm", "set", "--provider", "gemini", "--model", "m-flash"]) == 0
    cfg = json.loads(cli_home.config_file.read_text())
    assert cfg["llm"]["provider"] == "gemini" and cfg["llm"]["model"] == "m-flash"
    assert "api_key" not in json.dumps(cfg)  # keys live in the Keychain, never in config
    assert main(["llm", "status"]) == 1  # no key yet
    assert "NOT READY" in capsys.readouterr().out
    monkeypatch.setattr("jobagent.llm.keychain.get_key", lambda p: "k")
    assert main(["llm", "status"]) == 0
    assert main(["llm", "set", "--provider", "none"]) == 0


def test_analyze_survives_missing_key_with_note(cli_home, monkeypatch, capsys):
    monkeypatch.setattr("jobagent.llm.keychain.get_key", lambda p: None)
    assert main(["analyze", "--no-jd"]) == 0
    assert "no LLM assessment this run" in capsys.readouterr().out
