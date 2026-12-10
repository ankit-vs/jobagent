"""Location parsing for LinkedIn card text such as 'Bengaluru, Karnataka, India (Hybrid)'.

Countries are canonical names. A location that cannot be placed in an allowed country is NOT
rejected here: the analyzer parks the job for the user's decision (D-21).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

COUNTRY_ALIASES: dict[str, tuple[str, ...]] = {
    "India": ("india", "bharat", "republic of india", "ind"),
    "Germany": ("germany", "deutschland"),
    "United Kingdom": (
        "united kingdom", "uk", "u.k.", "u.k", "gb", "gbr", "great britain", "britain", "england",
        "scotland", "wales", "northern ireland",
    ),
    "New Zealand": ("new zealand", "nz", "aotearoa"),
    "United Arab Emirates": ("united arab emirates", "uae", "u.a.e.", "emirates"),
    # Recognised so the card says "Switzerland is not in your list" instead of "not recognised".
    "United States": ("united states", "usa", "u.s.", "u.s.a.", "us"),
    "Switzerland": ("switzerland", "schweiz"),
    "Netherlands": ("netherlands", "the netherlands", "holland"),
    "Saudi Arabia": ("saudi arabia", "ksa"),
    "Canada": ("canada",),
    "France": ("france",),
    "Ireland": ("ireland",),
    "Singapore": ("singapore",),
    "Australia": ("australia",),
    "Poland": ("poland",),
    "Spain": ("spain",),
    "Sweden": ("sweden",),
    "Japan": ("japan",),
}  # fmt: skip

# City (or region) -> country, for cards that show no country. Only cities of countries above and
# a few commonly confused ones; everything else falls through to "unknown".
CITY_COUNTRY: dict[str, str] = {}
for _country, _cities in {
    "India": (
        "bengaluru bangalore mumbai delhi new delhi hyderabad pune chennai gurgaon gurugram noida "
        "kolkata lucknow faridabad ghaziabad nagpur bhopal surat vadodara visakhapatnam "
        "mysuru mysore thane gandhinagar ahmedabad jaipur chandigarh kochi coimbatore indore "
        "thiruvananthapuram bombay madras calcutta blr ncr kanpur patna ranchi bhubaneswar "
        "trivandrum "
        "kozhikode vizag hyd pimpri chinchwad navi "
        "karnataka maharashtra telangana tamil nadu haryana uttar pradesh"
    ),
    "Germany": (
        "berlin munich münchen hamburg frankfurt cologne köln stuttgart düsseldorf leipzig dresden "
        "nuremberg nürnberg hannover bonn dortmund essen bremen"
    ),
    "United Kingdom": (
        "london manchester edinburgh glasgow birmingham leeds bristol belfast cardiff oxford "
        "sheffield "
        "nottingham newcastle liverpool"
    ),
    "New Zealand": "auckland wellington christchurch dunedin",
    "United Arab Emirates": "dubai abu dhabi sharjah ajman fujairah",
    "Switzerland": "zurich zürich geneva basel bern lausanne",
    "Netherlands": "amsterdam rotterdam eindhoven utrecht hague",
    "United States": (
        "california texas seattle austin boston chicago denver atlanta miami dallas houston "
        "philadelphia portland sunnyvale nyc"
    ),
    "Canada": "toronto vancouver montreal",
    "Singapore": "singapore",
}.items():
    # multi-word names are written space separated above; register both words and known pairs
    for _c in _cities.split():
        CITY_COUNTRY.setdefault(_c, _country)
    for _pair in ("new delhi", "tamil nadu", "uttar pradesh", "abu dhabi"):
        if _pair.split()[0] in _cities.split() and _pair.split()[1] in _cities.split():
            CITY_COUNTRY[_pair] = _country

# Multi-word cities are matched as a whole text only (never by one of their words: "York" is also
# a town in the UK).
for _name in (
    "new york", "new york city", "san francisco", "los angeles", "san jose", "san diego",
    "san mateo", "palo alto", "mountain view", "menlo park", "redwood city", "bay area",
    "washington dc", "washington d.c.", "salt lake city", "las vegas", "new jersey",
):  # fmt: skip
    CITY_COUNTRY[_name] = "United States"

_ALIAS_TO_COUNTRY = {a: c for c, aliases in COUNTRY_ALIASES.items() for a in aliases}
_MODE_RE = re.compile(r"\((remote|hybrid|on[- ]?site)\)", re.I)
_NOISE_RE = re.compile(r"\b(greater|metropolitan|metro|area|region|district|division)\b", re.I)
# Text LinkedIn glues onto the location in some saved-job cards.
_CARD_JUNK_RE = re.compile(
    r"(?:\s*(?:reposted|posted)\s+\S+\s+ago.*$)|(?:no longer accepting applications.*$)"
    r"|(?:notes\s*add note.*$)|(?:\s*(?:easy\s+)?apply\s*$)"
    r"|(?:\s*actively (?:hiring|recruiting).*$)",
    re.I,
)


def clean_location(raw: str) -> str:
    """Strip 'Posted 4mo agoNotesAdd noteApply' style tails that some cards glue on."""
    text = re.sub(r"\s+", " ", raw or "").strip()
    for _ in range(3):
        new = _CARD_JUNK_RE.sub("", text).strip(" ,")
        if new == text:
            break
        text = new
    return text


@dataclass(frozen=True)
class LocationInfo:
    raw: str
    country: str | None  # canonical country if recognised among the known set
    work_mode: str | None  # remote | hybrid | onsite | None
    note: str = ""
    last_part: str = ""  # cleaned last comma part, lower-case (for countries outside the table)


def canonical_country(name: str) -> str | None:
    key = name.strip().lower()
    if key in _ALIAS_TO_COUNTRY:
        return _ALIAS_TO_COUNTRY[key]
    if key in CITY_COUNTRY:
        return CITY_COUNTRY[key]
    bare = key.strip(" .,;:")  # a stray trailing "." or "," typed into the list
    if bare != key and bare:
        hit = _ALIAS_TO_COUNTRY.get(bare) or CITY_COUNTRY.get(bare)
        if hit:
            return hit
    # Region-style text ("Bengaluru East", "Delhi Cantonment", "Pune/Pimpri-Chinchwad"):
    # a known city word (4+ letters) inside the part decides.
    for word in re.findall(r"[a-zA-ZÀ-ÿ]{4,}", key):
        if word in CITY_COUNTRY:
            return CITY_COUNTRY[word]
    return None


def canonical_set(names: list[str]) -> set[str]:
    """Allowed-country names from config -> canonical set (unknown names are kept as typed)."""
    return {canonical_country(n) or n.strip() for n in names if n.strip()}


def parse_location(raw: str) -> LocationInfo:
    text = clean_location(raw)
    mode = None
    m = _MODE_RE.search(text)
    if m:
        mode = {"on-site": "onsite", "on site": "onsite", "onsite": "onsite"}.get(
            m.group(1).lower(), m.group(1).lower()
        )
    cleaned = _MODE_RE.sub("", text).strip(" ,")
    if mode is None and re.search(r"\bremote\b", cleaned, re.I):
        mode = "remote"
    parts = [_NOISE_RE.sub("", p).strip() for p in cleaned.split(",")]
    parts = [re.sub(r"\s+", " ", p).strip() for p in parts if p.strip()]
    # Only the LAST part decides (country, or a city/region when no country is shown): scanning
    # earlier parts would map "Cambridge, Massachusetts, United States" to the UK.
    if parts:
        country = canonical_country(parts[-1])
        if country:
            return LocationInfo(text, country, mode, last_part=parts[-1].lower())
    if not parts or all(p.lower() in {"remote", "worldwide", "anywhere", "global"} for p in parts):
        return LocationInfo(text, None, mode, "no specific location")
    return LocationInfo(text, None, mode, "country not recognised", parts[-1].lower())


def location_allowed(info: LocationInfo, allowed: list[str]) -> bool:
    if not [a for a in allowed if a.strip()]:  # empty list = no location restriction
        return True
    if info.country is not None and info.country in canonical_set(allowed):
        return True
    # A country that is not in the built-in table (e.g. Portugal) matches by its own name.
    for a in allowed:
        a = a.strip().lower()
        if a and canonical_country(a) is None and info.last_part:
            if re.search(rf"(?<![a-z]){re.escape(a)}(?![a-z])", info.last_part):
                return True
    return False


def explain_allowed(names: list[str]) -> list[str]:
    """Plain-language notes on how each entry of the allowed list is understood."""
    notes = []
    for n in [x.strip() for x in names if x.strip()]:
        c = canonical_country(n)
        if c is None:
            notes.append(
                f"'{n}' is not in the built-in country table: it matches job locations that end "
                f"with exactly that name. Check the spelling."
            )
        elif c.lower() != n.lower():
            notes.append(f"'{n}' is read as {c} (the whole country, every city in it).")
    return notes


def normalize_allowed(names: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Clean the allowed list typed by the user.

    Returns (cleaned entries, unknown entries, notes). A stray trailing "." / "," is dropped when
    the entry is then recognised; entries not in the built-in table are reported as unknown.
    """
    cleaned: list[str] = []
    unknown: list[str] = []
    for n in [x.strip() for x in names if x.strip()]:
        fixed = n
        if canonical_country(n) is not None and n.strip(" .,;:") != n:
            fixed = n.strip(" .,;:") if n.lower() not in _ALIAS_TO_COUNTRY else n
        if canonical_country(fixed) is None:
            unknown.append(fixed)
        if fixed not in cleaned:
            cleaned.append(fixed)
    return cleaned, unknown, explain_allowed(cleaned)


_EU_RE = re.compile(r"\b(eu|e\.u\.|european union|europe|eea|schengen)\b", re.I)


def countries_in_text(text: str) -> set[str]:
    """Countries a question mentions ('...work in the US?'). 'EU'/'Europe' is returned as 'EU'.

    Used so a question about ANOTHER country than the job's is never answered with the job
    country's data. The pronoun 'us' only counts when written 'US' or 'U.S.'.
    """
    found: set[str] = set()
    for alias, country in _ALIAS_TO_COUNTRY.items():
        if alias == "us":
            if re.search(r"(?<![A-Za-z])US(?![A-Za-z])", text):
                found.add(country)
            continue
        if alias in {"ind", "gb", "gbr"}:  # too short / ambiguous in free text
            continue
        if re.search(rf"(?<![\w.]){re.escape(alias)}(?![\w])", text, re.I):
            found.add(country)
    if _EU_RE.search(text):
        found.add("EU")
    return found


_SPLIT_RE = re.compile(r"\s*(?:,|;|\||\s/\s|\bor\b|\band\b)\s*", re.I)


def countries_of_location(raw: str) -> list[str]:
    """Every country a job location text mentions, in order ('San Francisco, New York, London'
    -> United States, United Kingdom). 'Bengaluru, Karnataka, India' stays one country.

    Parts that are not recognised are ignored here; `parse_location` still decides whether the
    job is allowed.
    """
    text = _MODE_RE.sub("", clean_location(raw))
    out: list[str] = []
    for part in _SPLIT_RE.split(text):
        part = _NOISE_RE.sub("", part).strip(" .")
        c = canonical_country(part) if part else None
        if c and c not in out:
            out.append(c)
    return out


def countries_from_page_text(text: str, max_lines: int = 60) -> list[str]:
    """Countries named by location-like lines at the top of a job/application page.

    A short line (at most 120 characters, with a comma, `or`, `/` or `and`) that names two or more
    countries (a header such as 'San Francisco, New York, London') counts. Used only to WIDEN the
    countries of a job, never to narrow them.
    """
    out: list[str] = []
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for ln in lines[:max_lines]:
        if len(ln) > 120:
            continue
        found = countries_of_location(ln)
        if len(found) >= 2:
            for c in found:
                if c not in out:
                    out.append(c)
    return out
