"""ONE place for "does this text match that text?" (decision D-44).

Everything that compares wording goes through here, so a fix or a tuning applies everywhere:

* `normalize` / `tokens`      - the single text clean-up (case, accents, quotes, punctuation).
* `PhraseSet`                 - a named list of phrases searched inside long text (page text,
                                an error banner, a form label). Exact wording is found first; a
                                near variant ("Thanks for applying!" ~ "thank you for applying")
                                is found by a fuzzy window scan above the set's threshold.
* `register` / `get`          - named sets live in a registry, so other modules (submission
                                detection, the LLM skip list) share the mechanism and the user can
                                extend a set without editing code.
* `question_score`/`classify` - question-to-question similarity (backed by engine/similar.py) with
                                the same three-way outcome everywhere: auto / suggest / none.

Pure standard library; deterministic; no model download. A `Hit` always says WHICH phrase matched,
WHERE and HOW (exact | fuzzy) so evidence can be shown to the user.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Literal

from . import similar

Outcome = Literal["auto", "suggest", "none"]

_PUNCT = re.compile(r"[^\w\s]+", re.U)
_SPACE = re.compile(r"\s+")


def normalize(text: str) -> str:
    """lower-case, accents and curly quotes removed, punctuation -> space, spaces collapsed."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = t.replace("’", "'").replace("‘", "'").replace(" ", " ")
    t = t.lower().replace("'", "")  # "we've" -> "weve": spelled with or without the apostrophe
    return _SPACE.sub(" ", _PUNCT.sub(" ", t)).strip()


def tokens(text: str) -> list[str]:
    n = normalize(text)
    return n.split() if n else []


@dataclass(frozen=True)
class Hit:
    set_name: str
    phrase: str  # the phrase from the set that matched
    score: float  # 1.0 for an exact find
    how: str  # "exact" | "fuzzy"
    snippet: str  # the matching words as they appear in the text (normalised)


@dataclass
class PhraseSet:
    name: str
    phrases: list[str]
    threshold: float = 0.88  # fuzzy matches below this are ignored (exact is always 1.0)
    fuzzy: bool = True
    min_fuzzy_tokens: int = 2  # one-word phrases are only ever matched exactly
    _norm: list[tuple[str, list[str]]] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        self.rebuild()

    def rebuild(self) -> None:
        self._norm = [(p, tokens(p)) for p in self.phrases if tokens(p)]

    def add(self, *phrases: str) -> None:
        self.phrases.extend(p for p in phrases if p not in self.phrases)
        self.rebuild()

    def search(self, text: str) -> list[Hit]:
        """Every phrase of the set found in `text` (best hit per phrase), best first."""
        toks = tokens(text)
        if not toks:
            return []
        joined = " " + " ".join(toks) + " "
        hits: list[Hit] = []
        for phrase, ptoks in self._norm:
            needle = " " + " ".join(ptoks) + " "
            if needle in joined:
                hits.append(Hit(self.name, phrase, 1.0, "exact", " ".join(ptoks)))
                continue
            if self.fuzzy and len(ptoks) >= self.min_fuzzy_tokens:
                best = _best_window(toks, ptoks)
                if best is not None and best[0] >= self.threshold:
                    hits.append(Hit(self.name, phrase, round(best[0], 3), "fuzzy", best[1]))
        hits.sort(key=lambda h: (-h.score, h.phrase))
        return hits

    def best(self, text: str) -> Hit | None:
        found = self.search(text)
        return found[0] if found else None

    def matches(self, text: str) -> bool:
        return bool(self.search(text))


def _best_window(toks: list[str], ptoks: list[str]) -> tuple[float, str] | None:
    """Best fuzzy score of the phrase against windows of the text (n-1..n+1 words)."""
    n = len(ptoks)
    want = set(ptoks)
    target = " ".join(ptoks)
    best: tuple[float, str] | None = None
    for size in {max(1, n - 1), n, n + 1}:
        for i in range(0, max(0, len(toks) - size) + 1):
            win = toks[i : i + size]
            if len(want & set(win)) * 2 < n:  # cheap pre-filter: at least half the words shared
                continue
            cand = " ".join(win)
            s = SequenceMatcher(None, target, cand).ratio()
            if best is None or s > best[0]:
                best = (s, cand)
    return best


# -- registry --------------------------------------------------------------------------------

_REGISTRY: dict[str, PhraseSet] = {}


def register(
    name: str, phrases: Iterable[str], *, threshold: float = 0.88, fuzzy: bool = True
) -> PhraseSet:
    """Create (or replace) a named phrase set."""
    ps = PhraseSet(name, list(phrases), threshold=threshold, fuzzy=fuzzy)
    _REGISTRY[name] = ps
    return ps


def get(name: str) -> PhraseSet:
    try:
        return _REGISTRY[name]
    except KeyError:
        known = ", ".join(sorted(_REGISTRY))
        raise KeyError(f"no phrase set named '{name}' (known: {known})") from None


def names() -> list[str]:
    return sorted(_REGISTRY)


def search(name: str, text: str) -> list[Hit]:
    return get(name).search(text)


# -- question similarity ---------------------------------------------------------------------


def question_score(a: str, b: str) -> float:
    """0..1 similarity between two question texts (same measure as similar-question reuse)."""
    return similar.similarity(a, b)


def classify(score: float, *, auto: float, suggest: float) -> Outcome:
    """The shared three-way verdict: at/above `auto` = act silently, at/above `suggest` = ask."""
    if score >= auto:
        return "auto"
    if score >= suggest:
        return "suggest"
    return "none"


@dataclass(frozen=True)
class QuestionHit:
    phrase: str
    score: float
    outcome: Outcome


def best_question_match(
    label: str, known: Iterable[str], *, auto: float = similar.AUTO,
    suggest: float = similar.SUGGEST,
) -> QuestionHit | None:  # fmt: skip
    """Closest of `known` question texts to `label`, with the auto/suggest/none verdict.

    A short known phrase ("website") is also found as a whole word inside a longer label
    ("Personal website or portfolio URL"): that counts as an exact (1.0) hit."""
    best: QuestionHit | None = None
    lab = normalize(label)
    lab_words = set(lab.split())
    for k in known:
        kn = normalize(k)
        if not kn:
            continue
        kw = kn.split()
        if len(kw) <= 2 and all(w in lab_words for w in kw) and len(lab_words) <= len(kw) + 4:
            s = 1.0
        else:
            s = question_score(label, k)
        out = classify(s, auto=auto, suggest=suggest)
        if out != "none" and (best is None or s > best.score):
            best = QuestionHit(k, round(s, 4), out)
    return best
