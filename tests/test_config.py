import json

import pytest

from jobagent.config import (
    Config,
    ConfigError,
    load_config,
    resolve_user_data_dir,
    write_default_config,
)
from jobagent.paths import ensure_dirs


def test_defaults_are_safe():
    c = Config()
    assert c.mode == "manual" and c.auto_submit is False
    assert c.auto_submit_enabled_ats == [] and c.skip_easy_apply is True
    assert c.browser.channel == "chrome" and c.browser.headless is False


def test_missing_file_gives_defaults(home):
    assert load_config(home).mode == "manual"


def test_write_default_is_idempotent_and_keeps_edits(home):
    ensure_dirs(home)
    assert write_default_config(home) is True
    data = json.loads(home.config_file.read_text())
    data["max_applications_per_day"] = 3
    home.config_file.write_text(json.dumps(data))
    assert write_default_config(home) is False
    assert load_config(home).max_applications_per_day == 3


def test_example_file_in_repo_matches_defaults():
    from pathlib import Path

    example = json.loads((Path(__file__).parent.parent / "config.example.json").read_text())
    assert Config.model_validate(example) == Config()


@pytest.mark.parametrize(
    "patch",
    [
        {"auto_submit": True},  # needs automatic mode
        {"mode": "automatic", "auto_submit": True},  # needs an enabled ATS
        {"min_score_to_apply": 90, "min_auto_apply_score": 70},
        {"unknown_key": 1},
        {"min_score_to_apply": 101},
    ],
)
def test_invalid_configs_rejected(home, patch):
    ensure_dirs(home)
    home.config_file.write_text(json.dumps(patch))
    with pytest.raises(ConfigError):
        load_config(home)


def test_auto_submit_valid_when_fully_specified():
    c = Config(mode="automatic", auto_submit=True, auto_submit_enabled_ats=["greenhouse"])
    assert c.auto_submit


def test_invalid_json_message(home):
    ensure_dirs(home)
    home.config_file.write_text("{not json")
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(home)


def test_user_data_dir_resolution(home, tmp_path):
    assert resolve_user_data_dir(Config(), home) == (home.root / "chrome-profile").resolve()
    custom = Config.model_validate({"browser": {"user_data_dir": str(tmp_path / "p")}})
    assert resolve_user_data_dir(custom, home) == (tmp_path / "p").resolve()


def test_pacing_section_defaults_and_old_config_without_it_still_loads(home):
    ensure_dirs(home)
    old = {"mode": "manual", "max_applications_per_day": 3}  # a v0.1/0.2.0 config has no 'pacing'
    home.config_file.write_text(json.dumps(old))
    cfg = load_config(home)
    assert cfg.pacing.max_page_loads_per_day == 150 and cfg.pacing.pagination_seconds == (4.0, 9.0)


def test_pacing_overrides_and_bad_values(home):
    ensure_dirs(home)
    home.config_file.write_text(json.dumps({"pacing": {"pagination_seconds": [6, 12]}}))
    assert load_config(home).pacing.pagination_seconds == (6.0, 12.0)
    home.config_file.write_text(json.dumps({"pacing": {"pagination_seconds": [12, 6]}}))
    with pytest.raises(ConfigError):
        load_config(home)
    home.config_file.write_text(json.dumps({"pacing": {"nope": 1}}))
    with pytest.raises(ConfigError):
        load_config(home)


def test_m2_defaults_reflect_user_answers():
    cfg = Config()
    assert set(cfg.filters.locations_allowed) == {
        "India", "Germany", "United Kingdom", "New Zealand", "United Arab Emirates",
    }  # fmt: skip
    assert cfg.filters.work_mode_preference[:2] == ["remote", "hybrid"]
    assert cfg.filters.experience_years == 8.2 and cfg.selection == "filtered"
    assert cfg.llm.provider == "gemini" and cfg.llm.model == ""


def test_old_config_files_still_load():
    old = {"llm": {"provider": "anthropic", "model": "claude-sonnet-5-5"}, "mode": "manual"}
    assert Config.model_validate(old).llm.provider == "anthropic"
