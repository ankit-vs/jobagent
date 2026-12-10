"""Regression tests for v0.3.1 (user run of v0.3.0 parked all 92 jobs)."""

import json

import pytest
from tests.test_m2_analyzer import add, state

from jobagent import db
from jobagent.cli import main
from jobagent.config import Config
from jobagent.engine.analyzer import run_analysis
from jobagent.engine.locations import location_allowed, parse_location
from jobagent.engine.skills import default_book


@pytest.mark.parametrize(
    "raw,country,mode",
    [
        ("India (Remote)Posted 4mo agoNotesAdd noteApply", "India", "remote"),
        ("Bengaluru East", "India", None),
        ("Pune/Pimpri-Chinchwad Area (On-site)", "India", "onsite"),
        ("Delhi Cantonmentposted 2w agoNotesAdd noteApply", "India", None),
        ("Pune Division (Hybrid)", "India", "hybrid"),
        ("Lucknow", "India", None),
        ("Zurich, Switzerland", "Switzerland", None),
        ("Amsterdam Area", "Netherlands", None),
        ("Saudi Arabia (Remote)", "Saudi Arabia", "remote"),
        ("Cambridge, Massachusetts, United States", "United States", None),
    ],
)
def test_messy_card_locations(raw, country, mode):
    info = parse_location(raw)
    assert info.country == country and info.work_mode == mode


def test_empty_allowed_list_means_no_restriction():
    assert location_allowed(parse_location("Poland"), [])
    assert not location_allowed(parse_location("Poland"), ["India"])


def test_stale_config_is_upgraded_by_init(home, capsys):
    home.config_file.parent.mkdir(parents=True, exist_ok=True)
    old = Config().model_dump()
    old["filters"]["locations_allowed"] = []
    home.config_file.write_text(json.dumps(old))
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert "UPGRADED" in out
    new = json.loads(home.config_file.read_text())
    assert "India" in new["filters"]["locations_allowed"]
    assert home.config_file.with_name("config.json.bak").exists()
    assert main(["init"]) == 0
    assert "UPGRADED" not in capsys.readouterr().out  # idempotent


def test_llm_provider_switch_clears_foreign_model(home):
    assert main(["init"]) == 0
    assert main(["llm", "set", "--provider", "gemini"]) == 0
    assert json.loads(home.config_file.read_text())["llm"]["model"] == ""


def test_card_that_says_closed_is_skipped_without_page_load(conn):
    n = add(
        conn, "9", location="United States (Remote)No longer accepting applicationsNotesAdd note"
    )
    out = run_analysis(conn, Config(), default_book(), run_id=None, use_jd=False)
    assert state(conn, "9") == "SKIPPED_FILTER" and out.closed == 1
    assert n


def test_recheck_releases_jobs_that_now_pass(home, capsys):
    assert main(["init"]) == 0
    conn = db.connect(home.db_file)
    add(conn, "1", location="Bengaluru East")
    add(conn, "2", location="Warsaw, Poland")
    conn.close()
    # simulate the broken v0.3.0 run: empty list parked both
    cfg = json.loads(home.config_file.read_text())
    cfg["filters"]["locations_allowed"] = ["Germany"]
    home.config_file.write_text(json.dumps(cfg))
    assert main(["analyze", "--no-llm", "--no-jd"]) == 0
    cfg["filters"]["locations_allowed"] = ["India"]
    home.config_file.write_text(json.dumps(cfg))
    capsys.readouterr()
    assert main(["review", "--recheck"]) == 0
    assert (
        "1 job(s) released back to analysis, 0 skipped (closed or below your minimum level), 1 still waiting"
        in capsys.readouterr().out
    )
    conn = db.connect(home.db_file)
    assert state(conn, "1") == "DISCOVERED" and state(conn, "2") == "AWAITING_DECISION"
    conn.close()


# --- v0.3.4: country-wise matching, acronyms, countries outside the table -----------------------


def test_cities_and_acronyms_resolve_to_their_country():
    from jobagent.engine.locations import canonical_country, explain_allowed

    for text, country in [
        ("Delhi", "India"), ("Gurgaon", "India"), ("Bengaluru", "India"), ("Bombay", "India"),
        ("NCR", "India"), ("UK", "United Kingdom"), ("GB", "United Kingdom"),
        ("U.K.", "United Kingdom"), ("UAE", "United Arab Emirates"), ("NZ", "New Zealand"),
        ("Dubai", "United Arab Emirates"), ("Deutschland", "Germany"), ("Nürnberg", "Germany"),
    ]:  # fmt: skip
        assert canonical_country(text) == country, text
    notes = explain_allowed(["UK", "Bengaluru", "India", "Portugl"])
    assert any("'UK' is read as United Kingdom" in n for n in notes)
    assert any("whole country" in n for n in notes)
    assert any("'Portugl' is not in the built-in country table" in n for n in notes)
    assert not any("'India'" in n for n in notes)


def test_allowed_list_accepts_acronyms_and_cities_as_country_wide():
    for allowed in (["UK"], ["United Kingdom"], ["London"]):
        assert location_allowed(parse_location("Manchester (Hybrid)"), allowed)
        assert not location_allowed(parse_location("Pune, India"), allowed)


def test_country_outside_the_table_matches_by_its_own_name():
    assert location_allowed(parse_location("Lisbon, Portugal"), ["Portugal"])
    assert not location_allowed(parse_location("Lisbon, Portugal"), ["Poland"])
    assert not location_allowed(parse_location("Lisbon, Portugal"), ["Portugl"])  # typo


def test_setup_notes_how_locations_are_read(home, monkeypatch, capsys):
    assert main(["init"]) == 0
    it = iter(["", "", "", "UK, Bengaluru, Portugl", "n", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(it))
    capsys.readouterr()
    assert main(["setup", "--force-input"]) == 0
    out = capsys.readouterr().out
    assert "'UK' is read as United Kingdom" in out and "dropped 'Portugl'" in out
    import json

    assert json.loads(home.config_file.read_text())["filters"]["locations_allowed"] == [
        "UK",
        "Bengaluru",
    ]


def test_trailing_dot_in_the_list_is_forgiven_and_cleaned(home, capsys):
    from jobagent.engine.locations import canonical_country, normalize_allowed

    assert canonical_country("United Arab Emirates.") == "United Arab Emirates"
    assert canonical_country("U.K.") == "United Kingdom"  # a real dotted alias still works
    cleaned, unknown, _ = normalize_allowed(["India", "United Arab Emirates.", "Portugl"])
    assert cleaned == ["India", "United Arab Emirates", "Portugl"] and unknown == ["Portugl"]
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["prefs", "set", "--locations", "India, United Arab Emirates."]) == 0
    import json

    assert json.loads(home.config_file.read_text())["filters"]["locations_allowed"] == [
        "India",
        "United Arab Emirates",
    ]


def test_prefs_locations_rejects_unknown_unless_kept(home, capsys):
    import json

    assert main(["init"]) == 0
    before = home.config_file.read_text()
    assert main(["prefs", "set", "--locations", "India, Portugl"]) == 1
    assert "not recognised: Portugl" in capsys.readouterr().err
    assert home.config_file.read_text() == before
    assert main(["prefs", "set", "--locations", "India, Portugal", "--keep-unknown"]) == 0
    assert json.loads(home.config_file.read_text())["filters"]["locations_allowed"] == [
        "India",
        "Portugal",
    ]
