"""Matching an answer to the option texts of a choice field. Ambiguity returns None (-> ask)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .locations import canonical_country

_YES = {"yes", "y", "true"}
_NO = {"no", "n", "false"}
DECLINE_RX = re.compile(
    r"(decline|prefer not|do not wish|don'?t wish|choose not|not (wish )?to (answer|disclose|say)|"
    r"rather not|no answer|undisclosed)",
    re.I,
)
_PLACEHOLDER = re.compile(r"^(select|choose|please select|--|—|pick)\b.*$", re.I)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+ ]+", " ", (s or "").lower())).strip()


def real_options(options: list[str]) -> list[str]:
    """Options without placeholder rows ('Select...', '--')."""
    return [o for o in options if o.strip() and not _PLACEHOLDER.match(o.strip())]


def match_yes_no(want: bool, options: list[str]) -> str | None:
    """Option that clearly means yes/no: 'Yes', 'No', 'Yes, I am', 'No, I do not'. Else None."""
    hits = []
    for o in real_options(options):
        n = norm(o)
        first = n.split(" ")[0] if n else ""
        if (first in _YES) == want and (first in _YES or first in _NO):
            hits.append(o)
    return hits[0] if len(hits) == 1 else None


def match_text(value: str, options: list[str]) -> str | None:
    """Exact normalised match, else the single option that starts with / contains the value."""
    v = norm(value)
    if not v:
        return None
    opts = real_options(options)
    exact = [o for o in opts if norm(o) == v]
    if len(exact) == 1:
        return exact[0]
    if exact:
        return None
    starts = [o for o in opts if norm(o).startswith(v)]
    if len(starts) == 1:
        return starts[0]
    inside = [o for o in opts if v in norm(o)] if len(v) >= 4 else []
    return inside[0] if len(inside) == 1 else None


def match_decline(options: list[str]) -> str | None:
    hits = [o for o in real_options(options) if DECLINE_RX.search(o)]
    return hits[0] if len(hits) == 1 else None


def match_country(country: str, options: list[str]) -> str | None:
    """Option for a canonical country (aliases such as 'UK' / 'UAE' are understood)."""
    hits = [
        o for o in real_options(options) if canonical_country(re.sub(r"\(.*?\)", "", o)) == country
    ]
    if len(hits) == 1:
        return hits[0]
    return match_text(country, options)


def match_dialing_code(phone: str, options: list[str]) -> str | None:
    """Phone-country option for an E.164 number: the longest '+<code>' prefix present wins."""
    best: tuple[int, str] | None = None
    ambiguous = False
    for o in real_options(options):
        m = re.search(r"\(\+(\d{1,4})\)|\+(\d{1,4})\b", o)
        code = (m.group(1) or m.group(2)) if m else None
        if code and phone.startswith("+" + code):
            if best is None or len(code) > best[0]:
                best, ambiguous = (len(code), o), False
            elif len(code) == best[0] and o != best[1]:
                ambiguous = True
    # many countries share a code (+1, +7): ambiguity -> None (the user picks)
    return None if (best is None or ambiguous) else best[1]


@dataclass(frozen=True)
class Want:
    """What a choice field should end up with, independent of the option texts on the page.

    kind: text | yes_no | decline | dialing | country | range | days. Resolved against the REAL
    options by `pick` (immediately for select/radio, after opening the list for comboboxes).
    """

    kind: str
    text: str = ""
    flag: bool = False
    num: float | None = None


def days_of(option: str) -> int | None:
    n = norm(option)
    if n in {"immediately", "immediate", "now", "right away"}:
        return 0
    m = re.search(r"(\d+)\s*(day|week|month)", n)
    if not m:
        return None
    return int(m.group(1)) * {"day": 1, "week": 7, "month": 30}[m.group(2)]


def range_option(value: float, options: list[str]) -> str | None:
    """Option whose numeric range contains `value` ('3-5 years', '8+', 'Less than 2')."""
    hits: list[str] = []
    for o in real_options(options):
        low = o.lower()
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", o)]
        if not nums:
            continue
        lo = hi = None
        if re.search(r"(less than|under|below|<)", low) and len(nums) == 1:
            hi = nums[0] - 1e-9
        elif re.search(r"(\+|more than|over|above|or more|plus|>)", low) and len(nums) == 1:
            lo = nums[0] + (1e-9 if re.search(r"(more than|over|above|>)", low) else 0)
        elif len(nums) >= 2:
            lo, hi = nums[0], nums[1] + 0.999  # "3-5 years" covers 5.x
        else:
            lo, hi = nums[0], nums[0] + 0.999
        if (lo is None or value >= lo) and (hi is None or value <= hi):
            hits.append(o)
    return hits[0] if len(hits) == 1 else None


def pick(want: Want, options: list[str]) -> str | None:
    """The single option that satisfies `want`, else None (-> ask the user)."""
    k = want.kind
    if k == "yes_no":
        return match_yes_no(want.flag, options)
    if k == "decline":
        return match_decline(options)
    if k == "dialing":
        return match_dialing_code(want.text, options)
    if k == "country":
        return match_country(want.text, options)
    if k == "range":
        return range_option(float(want.num or 0), options) or match_text(want.text, options)
    if k == "days":
        hits = [o for o in real_options(options) if days_of(o) == int(want.num or 0)]
        return hits[0] if len(hits) == 1 else None
    return match_text(want.text, options)
