"""config.json loading and validation. Contains no secrets and no personal data."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from .paths import DEFAULT_USER_DATA_DIR, Paths


class ConfigError(Exception):
    pass


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _check_range(v: tuple[float, float]) -> tuple[float, float]:
    lo, hi = v
    if lo < 0 or hi < lo:
        raise ValueError("a seconds range must be [min, max] with 0 <= min <= max")
    return v


Seconds = Annotated[tuple[float, float], AfterValidator(_check_range)]


class PacingConfig(_Strict):
    """Waits between LinkedIn actions (seconds, [min, max], random jitter inside the range)."""

    settle_seconds: Seconds = (3.0, 5.0)  # after each page load
    pagination_seconds: Seconds = (4.0, 9.0)  # between Show more / Next / scroll steps
    job_page_seconds: Seconds = (10.0, 25.0)  # between job pages in resolve-apply
    long_pause_every_jobs: int = Field(5, ge=0)  # extra long pause after every N job pages (0=off)
    long_pause_seconds: Seconds = (30.0, 60.0)
    slow_load_seconds: float = Field(10.0, gt=0)  # a page load slower than this counts as slow
    slow_backoff_seconds: Seconds = (30.0, 60.0)
    max_slow_loads: int = Field(3, ge=1)  # this many slow loads in one run => stop (BLOCKED)
    max_page_loads_per_day: int = Field(150, ge=1)  # across all runs, per local calendar day


class FiltersConfig(_Strict):
    """Eligibility filters (Q-04). Countries, not cities (see engine/locations.py)."""

    locations_allowed: list[str] = Field(
        default_factory=lambda: [
            "India",
            "Germany",
            "United Kingdom",
            "New Zealand",
            "United Arab Emirates",
        ]
    )
    work_mode_preference: list[Literal["remote", "hybrid", "onsite"]] = Field(
        default_factory=lambda: ["remote", "hybrid", "onsite"]  # type: ignore[arg-type]
    )  # best first; a scoring weight, never a filter
    remote_ok: bool = True
    min_seniority: Literal["senior", "lead"] = "senior"
    experience_years: float = Field(8.2, ge=0, le=60)
    min_salary: int | None = None
    title_exclude_keywords: list[str] = Field(default_factory=list)


class ScoringConfig(_Strict):
    """Relative weights (normalised automatically; a missing LLM score drops its weight)."""

    required_skills: float = Field(0.35, ge=0)
    seniority_fit: float = Field(0.25, ge=0)
    domain_overlap: float = Field(0.15, ge=0)
    work_mode: float = Field(0.10, ge=0)
    llm_fit: float = Field(0.15, ge=0)
    focus: float = Field(0.20, ge=0)  # how much your focus topics (preferences) count


class PreferencesConfig(_Strict):
    """What you WANT to work on (ranking only, never a filter). Edit with `agent prefs set`.

    A title hit counts most; then distinct keyword hits in the description. Primary keywords
    count more than secondary ones.
    """

    primary_focus: list[str] = Field(
        default_factory=lambda: [
            "agentic", "ai agent", "ai agents", "multi-agent", "multi agent", "agent framework",
            "agent orchestration", "langgraph", "langchain", "autogen", "crewai", "mcp",
            "model context protocol", "tool calling", "function calling", "autonomous agent",
        ]
    )  # fmt: skip
    secondary_focus: list[str] = Field(
        default_factory=lambda: [
            "generative ai", "genai", "gen ai", "llm", "large language model", "rag",
            "retrieval augmented", "retrieval-augmented", "prompt engineering", "fine-tuning",
            "foundation model", "vector database", "machine learning", "deep learning", "nlp",
        ]
    )  # fmt: skip


class LLMConfig(_Strict):
    provider: Literal["gemini", "mistral", "anthropic", "none"] = "gemini"
    model: str = ""  # set with `agent llm set --model ...` (see `agent llm models`)
    base_url: str | None = None  # test/proxy override
    min_interval_seconds: float = Field(7.0, ge=0)  # free tiers have low requests/minute limits
    max_input_chars: int = Field(9000, ge=1000, le=60000)
    max_calls_per_run: int = Field(60, ge=0, le=1000)


class BrowserConfig(_Strict):
    channel: str = "chrome"
    user_data_dir: str = DEFAULT_USER_DATA_DIR
    headless: bool = False


class Config(_Strict):
    mode: Literal["manual", "automatic"] = "manual"
    auto_submit: bool = False
    min_score_to_apply: int = Field(60, ge=0, le=100)
    min_auto_apply_score: int = Field(75, ge=0, le=100)
    selection: Literal["filtered", "all"] = (
        "filtered"  # D-22: all = ignore filters/score, keep gates
    )
    max_applications_per_day: int = Field(10, ge=0, le=200)
    max_linkedin_page_loads_per_run: int = Field(60, ge=1, le=1000)
    require_verified_answers: bool = True
    require_human_review_for_unknown_fields: bool = True
    auto_submit_enabled_ats: list[str] = Field(default_factory=list)
    update_linkedin_after_submission: bool = True
    prevent_duplicate_applications: bool = True
    skip_easy_apply: bool = True
    company_blacklist: list[str] = Field(default_factory=list)
    filters: FiltersConfig = Field(default_factory=FiltersConfig)
    preferences: PreferencesConfig = Field(default_factory=PreferencesConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)
    browser: BrowserConfig = Field(default_factory=BrowserConfig)
    pacing: PacingConfig = Field(default_factory=PacingConfig)

    @model_validator(mode="after")
    def _safety(self) -> Config:
        if self.auto_submit and self.mode != "automatic":
            raise ValueError("auto_submit=true requires mode='automatic'")
        if self.auto_submit and not self.auto_submit_enabled_ats:
            raise ValueError(
                "auto_submit=true requires at least one ATS in auto_submit_enabled_ats"
            )
        if self.min_auto_apply_score < self.min_score_to_apply:
            raise ValueError("min_auto_apply_score must be >= min_score_to_apply")
        return self


def load_config(paths: Paths) -> Config:
    """Load config.json; a missing file yields safe defaults (manual mode)."""
    if not paths.config_file.exists():
        return Config()
    try:
        raw = json.loads(paths.config_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{paths.config_file} is not valid JSON: {e}") from e
    try:
        return Config.model_validate(raw)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()
        )
        raise ConfigError(f"{paths.config_file} is invalid: {problems}") from e


def upgrade_config_file(paths: Paths) -> list[str]:
    """Bring an older config.json up to date; returns what changed (empty = nothing to do).

    v0.2.x wrote `filters.locations_allowed: []` explicitly, which hides the new defaults and
    made every job wait for a location decision. An empty list is replaced by the Q-04 defaults.
    The previous file is kept as config.json.bak.
    """
    if not paths.config_file.exists():
        return []
    try:
        raw = json.loads(paths.config_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    changes: list[str] = []
    filters = raw.get("filters")
    if isinstance(filters, dict) and not filters.get("locations_allowed"):
        filters["locations_allowed"] = FiltersConfig().locations_allowed
        changes.append(
            "filters.locations_allowed was empty -> " + ", ".join(filters["locations_allowed"])
        )
    llm = raw.get("llm")
    if (
        isinstance(llm, dict)
        and llm.get("provider") == "gemini"
        and llm.get("model", "").startswith("claude")
    ):
        llm["model"] = ""
        changes.append("llm.model was a Claude model name for provider gemini -> cleared")
    if changes:
        try:
            Config.model_validate(raw)
        except ValidationError:
            return []
        paths.config_file.with_name(paths.config_file.name + ".bak").write_text(
            paths.config_file.read_text(encoding="utf-8"), encoding="utf-8"
        )
        paths.config_file.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    return changes


def write_default_config(paths: Paths, *, overwrite: bool = False) -> bool:
    """Write a default config.json. Returns True if written, False if it already existed."""
    if paths.config_file.exists() and not overwrite:
        return False
    paths.config_file.write_text(Config().model_dump_json(indent=2) + "\n", encoding="utf-8")
    return True


def resolve_user_data_dir(cfg: Config, paths: Paths) -> Path:
    """Dedicated Chrome profile dir. The default follows JOBAGENT_HOME."""
    if cfg.browser.user_data_dir == DEFAULT_USER_DATA_DIR:
        return paths.default_chrome_profile.resolve()
    return Path(cfg.browser.user_data_dir).expanduser().resolve()
