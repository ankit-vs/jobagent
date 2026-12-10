"""Easy customisation: `agent setup` (guided questions) and `agent skills` (edit your skill list).

Everything here only edits local files (`config.json`, `skills.yaml`). Press Enter at any
question to keep the current value.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .cli_runtime import EXIT_ERROR, EXIT_OK
from .config import Config, ConfigError, load_config
from .engine.locations import normalize_allowed
from .engine.skills import DEFAULT_CORE, DEFAULT_HAVE
from .paths import get_paths

# topic -> (label, keywords). "top priority" topics become primary focus, "also interested"
# topics secondary focus.
TOPICS: dict[str, tuple[str, list[str]]] = {
    "agentic": (
        "Agentic AI, AI agents, multi-agent systems",
        ["agentic", "ai agent", "ai agents", "multi-agent", "multi agent", "agent framework",
         "agent orchestration", "langgraph", "langchain", "autogen", "crewai", "mcp",
         "model context protocol", "tool calling", "function calling", "autonomous agent"],
    ),
    "genai": (
        "Generative AI, LLMs, RAG",
        ["generative ai", "genai", "gen ai", "llm", "large language model", "rag",
         "retrieval augmented", "retrieval-augmented", "prompt engineering", "fine-tuning",
         "foundation model", "vector database"],
    ),
    "ml": (
        "Machine learning, deep learning, MLOps",
        ["machine learning", "deep learning", "mlops", "model training", "pytorch", "tensorflow"],
    ),
    "vision": (
        "Computer vision, OCR, document intelligence",
        ["computer vision", "opencv", "object detection", "image segmentation", "ocr",
         "document intelligence"],
    ),
    "nlp": ("NLP and language models", ["nlp", "natural language processing", "ner",
                                         "text classification", "transformers"]),
    "backend": (
        "Backend, APIs, distributed systems",
        ["backend", "microservices", "distributed systems", "rest api", "fastapi",
         "system design"],
    ),
    "data": (
        "Data engineering and analytics",
        ["data engineering", "spark", "airflow", "etl", "bigquery", "data pipeline"],
    ),
    "cloud": (
        "Cloud, platform and DevOps",
        ["kubernetes", "docker", "devops", "azure", "gcp", "aws", "platform engineering"],
    ),
}  # fmt: skip

STRENGTHS: dict[str, tuple[str, float]] = {
    "1": ("low (ranking barely changes)", 0.10),
    "2": ("normal (default)", 0.20),
    "3": ("high (my topics clearly come first)", 0.40),
    "4": ("very high (my topics dominate the ranking)", 0.60),
}


def _ask(prompt: str, default: str = "") -> str:
    try:
        ans = input(f"{prompt}" + (f" [{default}]" if default else "") + ": ").strip()
    except EOFError:
        return default
    return ans if ans else default


def _pick_topics(prompt: str, current: list[str]) -> list[str] | None:
    """Return chosen topic keys, [] for 'none', or None to keep the current setting."""
    keys = list(TOPICS)
    ans = _ask(prompt + " (numbers or names, comma separated; 'none' clears; Enter keeps)").lower()
    if not ans:
        return None
    if ans == "none":
        return []
    chosen: list[str] = []
    for tok in [t.strip() for t in ans.replace(";", ",").split(",") if t.strip()]:
        key = keys[int(tok) - 1] if tok.isdigit() and 0 < int(tok) <= len(keys) else tok
        if key in TOPICS and key not in chosen:
            chosen.append(key)
        else:
            print(f"  (ignored '{tok}': not a topic)")
    return chosen


def _keywords(topics: list[str]) -> list[str]:
    out: list[str] = []
    for t in topics:
        out += [k for k in TOPICS[t][1] if k not in out]
    return out


def _load_raw(paths: Any) -> dict[str, Any]:
    if paths.config_file.exists():
        return json.loads(paths.config_file.read_text(encoding="utf-8"))
    return {}


def cmd_setup(args: argparse.Namespace) -> int:
    paths = get_paths()
    try:
        cfg = load_config(paths)
    except ConfigError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    if not sys.stdin.isatty() and not args.force_input:
        print("agent setup asks questions: run it in a terminal (or see: agent prefs set --help)")
        return EXIT_ERROR
    raw = _load_raw(paths)
    pref = raw.setdefault("preferences", {})
    print("Guided setup: press Enter to keep a value. Nothing is applied to LinkedIn.\n")

    print("What kind of roles do you want MORE of?")
    for i, (key, (label, _)) in enumerate(TOPICS.items(), 1):
        print(f"  {i}) {key:<8} {label}")
    top = _pick_topics("1) TOP priority topics", cfg.preferences.primary_focus)
    also = _pick_topics("2) Also interested in", cfg.preferences.secondary_focus)
    if top is not None:
        pref["primary_focus"] = _keywords(top)
    if also is not None:
        pref["secondary_focus"] = _keywords([t for t in also if t not in (top or [])])

    print("\nHow strongly should those topics lift a job in the ranking?")
    for k, (label, _w) in STRENGTHS.items():
        print(f"  {k}) {label}")
    s = _ask("Strength", "")
    if s in STRENGTHS:
        raw.setdefault("scoring", {})["focus"] = STRENGTHS[s][1]

    print()
    countries = _ask(
        "Countries you accept (comma separated)", ", ".join(cfg.filters.locations_allowed)
    )
    cleaned, unknown, notes = normalize_allowed(countries.split(","))
    for note in notes:
        print(f"  NOTE: {note}")
    for u in unknown:
        if _ask(f"  Keep '{u}' anyway? It is not in the built-in table (y/N)", "n").lower() != "y":
            cleaned = [c for c in cleaned if c != u]
            print(f"  dropped '{u}'")
    raw.setdefault("filters", {})["locations_allowed"] = cleaned
    modes = _ask(
        "Work mode order, best first (remote, hybrid, onsite)",
        ", ".join(cfg.filters.work_mode_preference),
    )
    raw["filters"]["work_mode_preference"] = [
        m.strip().lower() for m in modes.split(",") if m.strip()
    ]
    ms = _ask("Minimum score for a job to be READY (0-100)", str(cfg.min_score_to_apply))
    if ms.isdigit():
        raw["min_score_to_apply"] = int(ms)

    try:
        new = Config.model_validate(raw)
    except Exception as e:  # nothing is written when a value is invalid
        print(f"\nERROR: {e}\nNothing was saved. Run `agent setup` again.", file=sys.stderr)
        return EXIT_ERROR
    paths.config_file.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    print("\nSaved. Your settings now:")
    _print_prefs(new)
    print("\nNEXT: agent analyze --rescore --dry-run   (preview), then: agent analyze --rescore")
    return EXIT_OK


def _print_prefs(cfg: Config) -> None:
    print(f"  top-priority keywords: {', '.join(cfg.preferences.primary_focus) or '(none)'}")
    print(f"  also-interested:       {', '.join(cfg.preferences.secondary_focus) or '(none)'}")
    print(f"  focus strength (scoring.focus): {cfg.scoring.focus}")
    print(f"  countries: {', '.join(cfg.filters.locations_allowed) or '(no restriction)'}")
    print(f"  work mode order: {', '.join(cfg.filters.work_mode_preference)}")
    print(f"  minimum score: {cfg.min_score_to_apply}")


# --- skills -------------------------------------------------------------------------------------

_HEADER = (
    "# Local skill list for job scoring. Only skills you can honestly claim.\n"
    "# Edit with: agent skills add|remove|core|alias ...   (or edit this file by hand)\n"
    "# `core` = headline skills (domain-overlap score). A skill not in the built-in vocabulary\n"
    "# matches by its own name; add other spellings under `vocabulary`.\n"
)


def _load_skills(path: Any) -> dict[str, Any]:
    if path.exists():
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    else:
        raw = {}
    raw.setdefault("have", list(DEFAULT_HAVE))
    raw.setdefault("core", list(DEFAULT_CORE))
    raw.setdefault("vocabulary", {})
    raw["vocabulary"] = raw["vocabulary"] or {}
    return raw


def _save_skills(path: Any, raw: dict[str, Any]) -> None:
    raw["have"] = sorted({str(s).lower() for s in raw["have"]})
    raw["core"] = sorted({str(s).lower() for s in raw["core"]})
    path.write_text(_HEADER + yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), "utf-8")


def _suggest(name: str, pool: list[str]) -> str:
    import difflib

    close = difflib.get_close_matches(name, [str(p) for p in pool], n=2, cutoff=0.6)
    return f" Did you mean: {', '.join(close)}?" if close else ""


class _SkillsError(Exception):
    """One or more problems: nothing is changed."""

    def __init__(self, *problems: str) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass
class _Skills:
    """The skills file plus the sets the actions work on."""

    path: Path
    raw: dict[str, Any]
    names: list[str]
    args: argparse.Namespace

    @property
    def have(self) -> set[str]:
        return {str(s).lower() for s in self.raw["have"]}

    @property
    def core(self) -> set[str]:
        return {str(s).lower() for s in self.raw["core"]}

    def save(self) -> None:
        _save_skills(self.path, self.raw)

    def drop(self, key: str) -> None:
        self.raw[key] = [s for s in self.raw[key] if str(s).lower() not in self.names]


_USAGE = {
    "add": "agent skills add NAME [NAME...] [--core]",
    "remove": "agent skills remove NAME [NAME...]",
    "core": "agent skills core NAME [NAME...] [--remove]",
    "alias": "agent skills alias NAME OTHER-SPELLING [...]",
}


def _skills_add(k: _Skills) -> None:
    have, core = k.have, k.core
    dup = [n for n in k.names if n in have and not (k.args.core and n not in core)]
    if dup and len(dup) == len(k.names):
        raise _SkillsError(f"already in your list: {', '.join(dup)}")
    for n in dup:
        print(f"(already in your list: {n})")
    k.raw["have"] = list(have | set(k.names))
    if k.args.core:
        k.raw["core"] = list(core | set(k.names))
    k.save()
    print(
        f"added: {', '.join(n for n in k.names if n not in dup) or '-'}"
        f"{' (core)' if k.args.core else ''}"
    )


def _skills_remove(k: _Skills) -> None:
    have = k.have
    problems = [
        f"'{n}' is not in your skills.{_suggest(n, sorted(have))}" for n in k.names if n not in have
    ]
    if problems:
        raise _SkillsError(*problems)
    k.drop("have")
    k.drop("core")
    k.save()
    print(f"removed: {', '.join(k.names)}")


def _skills_core(k: _Skills) -> None:
    have, core, removing = k.have, k.core, k.args.remove
    problems: list[str] = []
    for n in k.names:
        if removing and n not in core:
            problems.append(f"'{n}' is not a core skill.{_suggest(n, sorted(core))}")
        elif not removing and n not in have:
            problems.append(
                f"'{n}' is not in your skills yet. Add it first: agent skills add {n} --core"
                f"{_suggest(n, sorted(have))}"
            )
    if problems:
        raise _SkillsError(*problems)
    if removing:
        k.drop("core")
    else:
        k.raw["core"] = list(core | set(k.names))
    k.save()
    print(f"core {'removed' if removing else 'set'}: {', '.join(k.names)}")


def _skills_alias(k: _Skills) -> None:
    if len(k.names) < 2:
        raise _SkillsError(f"usage: {_USAGE['alias']}")
    base, aliases = k.names[0], k.names[1:]
    if base not in k.have:
        raise _SkillsError(
            f"'{base}' is not in your skills yet. Add it first: agent skills add {base}"
            f"{_suggest(base, sorted(k.have))}"
        )
    cur = [str(a).lower() for a in (k.raw["vocabulary"].get(base) or [base])]
    k.raw["vocabulary"][base] = sorted(set(cur + aliases))
    k.save()
    print(f"{base} now also matches: {', '.join(aliases)}")


_SKILL_ACTIONS = {
    "add": _skills_add,
    "remove": _skills_remove,
    "core": _skills_core,
    "alias": _skills_alias,
}


def cmd_skills(args: argparse.Namespace) -> int:
    path = get_paths().root / "skills.yaml"
    names = list(dict.fromkeys(n.strip().lower() for n in args.names if n.strip()))
    act = args.action
    if act in _USAGE and not names:
        print(f"usage: {_USAGE[act]}", file=sys.stderr)
        return EXIT_ERROR
    k = _Skills(path, _load_skills(path), names, args)
    if act in _SKILL_ACTIONS:
        try:
            _SKILL_ACTIONS[act](k)
        except _SkillsError as e:
            for pr in e.problems:
                print(pr if pr.startswith("usage:") else f"ERROR: {pr}", file=sys.stderr)
            if not e.problems[0].startswith("usage:"):
                print("Nothing was changed. See your list with: agent skills show", file=sys.stderr)
            return EXIT_ERROR
    print(f"\nskills you claim ({len(k.raw['have'])}): {', '.join(sorted(k.raw['have']))}")
    print(f"core ({len(k.raw['core'])}): {', '.join(sorted(k.raw['core']))}")
    if act != "show":
        print("NEXT: agent analyze --rescore   (apply to jobs already scored)")
    return EXIT_OK


def add_parsers(sub: Any) -> None:
    st = sub.add_parser("setup", help="guided questions: focus topics, countries, minimum score")
    st.add_argument("--force-input", action="store_true", help=argparse.SUPPRESS)
    st.set_defaults(fn=cmd_setup)

    sk = sub.add_parser("skills", help="show/edit the skills you claim (used for scoring)")
    sk.add_argument("action", choices=["show", "add", "remove", "core", "alias"], nargs="?",
                    default="show")  # fmt: skip
    sk.add_argument("names", nargs="*", help="skill names (for alias: NAME then other spellings)")
    sk.add_argument("--core", action="store_true", help="with add: also a headline (core) skill")
    sk.add_argument("--remove", action="store_true", help="with core: remove from core")
    sk.set_defaults(fn=cmd_skills)
