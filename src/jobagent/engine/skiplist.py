"""Questions that are never sent to the LLM (decision D-45): "Website", "GitHub", "Pronouns"...

An LLM cannot know these, so drafting them only wastes a call or risks an invented value. Matching
uses the shared module (engine/matching.py): short phrases match as whole words, longer ones by
question similarity. The verdict depends on whether the question is required:

* optional + close match (>= SKIP_AUTO)   -> skipped silently (listed in one line);
* any match from SKIP_ASK up (and every required question that matches) -> you are asked:
  skip it, or let the LLM draft it;
* no match -> drafted as usual.

Built-in phrases can be switched off and your own added with `agent profile skip-questions`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

from . import matching

SKIP_AUTO = 0.90
SKIP_ASK = 0.65

BUILTIN = [
    "website", "personal website", "portfolio", "portfolio url", "portfolio link", "github",
    "github url", "github profile", "linkedin", "linkedin profile", "linkedin url", "twitter",
    "twitter url", "x profile", "other website", "blog", "pronouns", "preferred pronouns",
    "how did you hear about us", "how did you hear about this job", "referral", "referred by",
    "employee referral", "address", "street address", "address line 2", "zip code",
    "postal code", "additional information", "anything else we should know",
]  # fmt: skip

Action = Literal["draft", "ask", "skip"]


@dataclass(frozen=True)
class SkipDecision:
    action: Action
    phrase: str = ""
    score: float = 0.0


def load_user(path: Path) -> tuple[list[str], list[str]]:
    """(your added phrases, built-in phrases you switched off)."""
    if not path.exists():
        return [], []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(raw.get("add") or []), list(raw.get("disable") or [])


def save_user(path: Path, add: list[str], disable: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        "# Questions never sent to the LLM. Edit with: agent profile skip-questions\n"
        + yaml.safe_dump({"add": sorted(add), "disable": sorted(disable)}, sort_keys=False),
        encoding="utf-8",
    )
    tmp.chmod(0o600)
    tmp.replace(path)


def active_phrases(path: Path | None) -> list[str]:
    add, disable = load_user(path) if path else ([], [])
    off = {matching.normalize(d) for d in disable}
    base = [p for p in BUILTIN if matching.normalize(p) not in off]
    return list(dict.fromkeys([*base, *add]))


def decide(label: str, required: bool, phrases: list[str]) -> SkipDecision:
    hit = matching.best_question_match(label, phrases, auto=SKIP_AUTO, suggest=SKIP_ASK)
    if hit is None:
        return SkipDecision("draft")
    if hit.outcome == "auto" and not required:
        return SkipDecision("skip", hit.phrase, hit.score)
    return SkipDecision("ask", hit.phrase, hit.score)
