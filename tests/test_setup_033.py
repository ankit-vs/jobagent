"""v0.3.3: `agent setup` and `agent skills`."""

import json

import yaml

from jobagent.cli import main


def feed(monkeypatch, answers):
    it = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(it))


def test_setup_sets_topics_strength_and_filters(home, monkeypatch, capsys):
    assert main(["init"]) == 0
    feed(monkeypatch, ["1", "2, vision", "3", "India, Germany", "remote, hybrid", "65"])
    assert main(["setup", "--force-input"]) == 0
    cfg = json.loads(home.config_file.read_text())
    assert "agentic" in cfg["preferences"]["primary_focus"]
    assert "langgraph" in cfg["preferences"]["primary_focus"]
    assert "llm" in cfg["preferences"]["secondary_focus"]  # genai
    assert "opencv" in cfg["preferences"]["secondary_focus"]  # vision
    assert cfg["scoring"]["focus"] == 0.4
    assert cfg["filters"]["locations_allowed"] == ["India", "Germany"]
    assert cfg["filters"]["work_mode_preference"] == ["remote", "hybrid"]
    assert cfg["min_score_to_apply"] == 65
    assert "agent analyze --rescore" in capsys.readouterr().out


def test_setup_enter_keeps_everything(home, monkeypatch):
    assert main(["init"]) == 0
    before = json.loads(home.config_file.read_text())
    feed(monkeypatch, ["", "", "", "", "", ""])
    assert main(["setup", "--force-input"]) == 0
    after = json.loads(home.config_file.read_text())
    assert after["filters"]["locations_allowed"] == before["filters"]["locations_allowed"]
    assert after["min_score_to_apply"] == before["min_score_to_apply"]


def test_setup_invalid_value_saves_nothing(home, monkeypatch):
    assert main(["init"]) == 0
    before = home.config_file.read_text()
    feed(monkeypatch, ["", "", "", "", "sideways", ""])  # unknown work mode
    assert main(["setup", "--force-input"]) == 1
    assert home.config_file.read_text() == before


def test_setup_needs_a_terminal(home, monkeypatch):
    assert main(["init"]) == 0
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert main(["setup"]) == 1


def test_skills_add_remove_core_alias(home, capsys):
    assert main(["init"]) == 0
    assert main(["skills", "add", "dbt", "Snowflake", "--core"]) == 0
    raw = yaml.safe_load((home.root / "skills.yaml").read_text())
    assert "dbt" in raw["have"] and "snowflake" in raw["core"]
    assert main(["skills", "alias", "dbt", "data build tool"]) == 0
    raw = yaml.safe_load((home.root / "skills.yaml").read_text())
    assert "data build tool" in raw["vocabulary"]["dbt"]
    assert main(["skills", "core", "snowflake", "--remove"]) == 0
    assert main(["skills", "remove", "dbt"]) == 0
    raw = yaml.safe_load((home.root / "skills.yaml").read_text())
    assert (
        "dbt" not in raw["have"] and "snowflake" not in raw["core"] and "snowflake" in raw["have"]
    )
    # the scorer still loads the edited file
    from jobagent.engine.skills import load_book

    assert "python" in load_book(home.root / "skills.yaml").have
    capsys.readouterr()
    assert main(["skills"]) == 0 and "skills you claim" in capsys.readouterr().out


# --- v0.3.4 ------------------------------------------------------------------------------------


def test_skills_commands_reject_unknown_skills_and_change_nothing(home, capsys):
    assert main(["init"]) == 0
    before = (home.root / "skills.yaml").read_text()
    assert main(["skills", "remove", "nosuchskill"]) == 1
    assert main(["skills", "alias", "nosuchskill", "other"]) == 1
    assert main(["skills", "core", "nosuchskill"]) == 1
    assert main(["skills", "core", "nosuchskill", "--remove"]) == 1
    assert main(["skills", "remove", "python", "nosuchskill"]) == 1  # all or nothing
    err = capsys.readouterr().err
    assert "'nosuchskill' is not in your skills" in err and "Nothing was changed" in err
    assert (home.root / "skills.yaml").read_text() == before


def test_skills_suggests_close_names_and_reports_duplicates(home, capsys):
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["skills", "remove", "pythno"]) == 1
    assert "Did you mean: python" in capsys.readouterr().err
    assert main(["skills", "add", "python"]) == 1  # already there
    assert "already in your list" in capsys.readouterr().err
    assert main(["skills", "add", "python", "dbt"]) == 0  # partial duplicate is fine
    assert "(already in your list: python)" in capsys.readouterr().out


def test_skills_core_needs_the_skill_first(home):
    assert main(["init"]) == 0
    assert main(["skills", "core", "dbt"]) == 1
    assert main(["skills", "add", "dbt", "--core"]) == 0
    assert main(["skills", "core", "dbt", "--remove"]) == 0
    assert main(["skills", "alias", "dbt", "data build tool"]) == 0
