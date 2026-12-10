"""Question similarity: find a question you already answered that means the same thing.

Pure standard library (difflib + word-bag cosine): deterministic, explainable, no model download.
A saved answer is reused automatically only when ALL of these hold:

* the wording is very close (`AUTO`, higher for long free-text boxes),
* the "anchors" are identical: numbers, negations, and names written with capitals (a company,
  a technology: "AssemblyAI", "TypeScript", "5") - so "...working for AssemblyAI?" never reuses
  the answer given for another company, and "5 years" never reuses "3 years".

A weaker match is only SUGGESTED to you (never filled).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

AUTO = 0.90
AUTO_LONG = 0.95  # textarea / essay boxes
SUGGEST = 0.65

_STOP = {
    "a", "an", "the", "do", "does", "did", "you", "your", "yours", "are", "is", "be", "have", "has",
    "had", "can", "could", "would", "will", "to", "of", "in", "on", "at", "for", "with", "and",
    "or", "this", "that", "it", "we", "our", "us", "i", "my", "me", "please", "if", "any", "how",
    "what", "which", "when", "where", "why", "who", "as", "by", "from", "about", "role", "job",
    "position", "required", "optional",
}  # fmt: skip
_NEG = {"no", "not", "never", "without", "non", "none", "cannot"}
_WORD = re.compile(r"[A-Za-z0-9+#.]+(?:['’-][A-Za-z0-9]+)*")


def _clean(text: str) -> str:
    return re.sub(r"\s*[*✱]+\s*$", "", (text or "").strip())


def _stem(w: str) -> str:
    w = w.lower().strip(".")
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def content_words(text: str) -> list[str]:
    return [
        _stem(w)
        for w in _WORD.findall(_clean(text).lower().replace("’", "'"))
        if w.strip(".") and w.strip(".") not in _STOP
    ]


def anchors(text: str) -> frozenset[str]:
    """Numbers, negations and capitalised / mixed-case names (not the sentence's first word)."""
    text = _clean(text)
    out: set[str] = set()
    words = _WORD.findall(text)
    for i, w in enumerate(words):
        bare = w.strip(".")
        low = bare.lower()
        if not bare:
            continue
        if any(ch.isdigit() for ch in bare):
            out.add(low)
        elif low in _NEG:
            out.add("!neg")
        elif i > 0 and (
            (bare[0].isupper() and low not in _STOP)
            or (any(c.isupper() for c in bare[1:]) and not bare.isupper())
            or (bare.isupper() and len(bare) > 1)
        ):
            out.add(_stem(low))
    return frozenset(out)


def similarity(a: str, b: str) -> float:
    wa, wb = content_words(a), content_words(b)
    if not wa or not wb:
        return 0.0
    ca, cb = Counter(wa), Counter(wb)
    dot = sum(ca[w] * cb[w] for w in ca)
    cos = dot / (
        math.sqrt(sum(v * v for v in ca.values())) * math.sqrt(sum(v * v for v in cb.values()))
    )
    seq = SequenceMatcher(None, " ".join(wa), " ".join(wb)).ratio()
    return round(0.6 * cos + 0.4 * seq, 4)


@dataclass(frozen=True)
class Match:
    key: str
    label: str
    score: float
    same_anchors: bool


def best_match(label: str, candidates: dict[str, str]) -> Match | None:
    """The most similar saved question (key -> its question text), or None below SUGGEST."""
    mine = anchors(label)
    best: Match | None = None
    for key, other in candidates.items():
        s = similarity(label, other)
        if s < SUGGEST:
            continue
        m = Match(key, other, s, anchors(other) == mine)
        if best is None or (m.same_anchors, m.score) > (best.same_anchors, best.score):
            best = m
    return best
