"""Rule mapper (UFE step 2, no LLM): field -> intent from autocomplete, type, name and label.

Rules are deterministic and reproducible. A field no rule understands is left UNMAPPED (never
guessed). Compound questions that hit two different intents are reported as ambiguous.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .fields import Field
from .options import norm

FILL_MIN = 0.8  # below this confidence a mapped field is not filled automatically


@dataclass(frozen=True)
class RuleMatch:
    intent: str
    confidence: float
    via: str  # autocomplete | type | name | label | options | id
    note: str = ""


AUTOCOMPLETE = {
    "given-name": "contact.first_name",
    "family-name": "contact.last_name",
    "name": "contact.full_name",
    "email": "contact.email",
    "tel": "contact.phone",
    "address-level2": "location.city",
    "address-level1": "location.region",
    "country-name": "location.country",
    "country": "location.country",
    "organization": "employment.current_company",
    "organization-title": "employment.current_title",
}

# Sensitive patterns are checked FIRST: these are never filled automatically.
SENSITIVE: list[tuple[str, re.Pattern[str]]] = [
    ("background.criminal", re.compile(r"\b(convict\w*|criminal|felony|misdemeanou?r)\b")),
    ("background.check", re.compile(r"background (check|screening|investigation)")),
    ("signature.name", re.compile(r"\b(e-?signature|electronic signature|signature|sign here)\b")),
    (
        "consent.privacy",
        re.compile(
            r"privacy (policy|notice|statement)|data (protection|processing|privacy)|gdpr|"
            r"personal (data|information)|\bconsent\b|retain my|talent (pool|community)"
        ),
    ),
    (
        "consent.terms",
        re.compile(
            r"terms (and|&) conditions|terms of (use|service)|\bi (agree|accept)\b|agree to"
        ),
    ),
    (
        "legal.attest",
        re.compile(
            r"\b(certify|certification|declare|declaration|attest|acknowledg\w*|truthful|"
            r"i authori[sz]e)\b|true and (complete|correct)"
        ),
    ),
]
EEO: list[tuple[str, re.Pattern[str]]] = [
    ("eeo.hispanic_latino", re.compile(r"hispanic|latino|latinx")),
    ("eeo.veteran", re.compile(r"veteran|military service")),
    ("eeo.disability", re.compile(r"disabilit")),
    ("eeo.race", re.compile(r"\brace\b|ethnic|racial")),
    (
        "eeo.gender",
        re.compile(
            r"^(what is your |please select your |your )?gender( identity)?\b|\bgender identity\b|^sex$"
        ),
    ),
]
NORMAL: list[tuple[str, re.Pattern[str]]] = [
    (
        "contact.preferred_first_name",
        re.compile(r"preferred (first )?name|nickname|what should we call you"),
    ),
    ("contact.first_name", re.compile(r"^(legal )?(first|given) name$|^first$")),
    ("contact.last_name", re.compile(r"^(legal )?(last|family) name$|^surname$|^last$")),
    ("contact.full_name", re.compile(r"^(your |full |legal |candidate )*name$")),
    ("links.linkedin", re.compile(r"linkedin")),
    ("links.github", re.compile(r"github")),
    ("links.portfolio", re.compile(r"portfolio")),
    (
        "links.website",
        re.compile(r"^(personal |your )?(web ?site|site|blog|url)\b|personal (web ?site|page)"),
    ),
    (
        "employment.current_company",
        re.compile(r"current (company|employer|organi[sz]ation)|present (company|employer)"),
    ),
    ("employment.current_title", re.compile(r"current (job )?(title|position|role)")),
    (
        "compensation.expected",
        re.compile(
            r"(expected|desired|target|preferred|required) (annual |base |total |gross )?(salary|compensation|pay|ctc|remuneration)|salary expectations?|compensation expectations?|expected ctc"
        ),
    ),
    (
        "compensation.current",
        re.compile(
            r"current (annual |base |total |gross )?(salary|compensation|pay|ctc|remuneration)|present (salary|ctc)"
        ),
    ),
    ("notice_period", re.compile(r"notice period|period of notice|how soon can you (join|start)")),
    (
        "start_date",
        re.compile(
            r"(earliest )?(start|joining) date|when can you start|available to start|available to (commence|join)|date available|availability"
        ),
    ),
    (
        "referral.source",
        re.compile(
            r"how did you (hear|find|learn)|where did you (hear|find|learn)|referral source|source of (application|referral)"
        ),
    ),
    ("relocation.willing", re.compile(r"relocat")),
    ("location.city", re.compile(r"^(current )?city$|^location \(city\)$|^town$")),
    (
        "location.full",
        re.compile(
            r"^(current |your )?location( \(city and country\))?$|^where are you (currently )?(located|based|living)"
        ),
    ),
    ("location.region", re.compile(r"^(state|province|region)( ?/ ?(province|region))?$")),
    ("location.country", re.compile(r"^(current )?country( of residence)?$|^country ?/ ?region$")),
]
_SPONSOR = re.compile(r"sponsor")
_AUTH = re.compile(
    r"(authori[sz]ed|eligible|permitted|allowed|entitled|right) to work|work authori[sz]ation|work permit|right to work"
)
_YEARS = re.compile(r"\b(years?|yrs?)\b")
_SKILL_YESNO = re.compile(
    r"^(do|did|are|have|can|could|would|will) (you|we)\b.*\b(experience|experienced|skills?|"
    r"proficien\w*|familiar\w*|knowledge|expertise|worked|working|comfortable|background|"
    r"exposure|expert\w*|fluent|skilled)\b"
)
_SKILL_A = re.compile(
    r"(?:experience|worked|working|exposure|expertise)\b.{0,40}?\b(?:with|in|using|on)\s+"
    r"(?P<s>[a-z0-9+#.\-/()]+(?: [a-z0-9+#.\-/()]+){0,4})\s*(?:\(\s*(?:in )?(?:years|yrs)\s*\))?\s*\??$"
)
_SKILL_B = re.compile(
    r"^(?P<s>[a-z0-9+#.\-/]+(?: [a-z0-9+#.\-/]+){0,2}) experience(?: \(?(?:in )?(?:years|yrs)\)?)?$"
)
_SKILL_C = re.compile(r"years? (?:of )?(?P<s>[a-z0-9+#.\-/]+(?: [a-z0-9+#.\-/]+){0,2}) experience")
_NOT_SKILL = {
    "a", "the", "total", "professional", "relevant", "work", "working", "industry", "overall",
    "of", "years", "year", "yrs", "this", "that", "it", "general", "similar", "prior", "related", "your", "current",
}  # fmt: skip
_TOTAL = re.compile(
    r"total (years? of )?(professional |work |relevant |industry )?experience|"
    r"years? of (professional |work |relevant |industry )?experience$|"
    r"how many years of (professional |work |relevant )?experience (do you have|have you)\s*\??$|"
    r"experience \(years\)$|years of experience (do you have )?in total"
)
_NAME_TOKENS = [
    (re.compile(r"first_?name|fname|given"), "contact.first_name"),
    (re.compile(r"last_?name|lname|surname|family"), "contact.last_name"),
    (re.compile(r"e_?mail"), "contact.email"),
    (re.compile(r"phone|mobile|tel$"), "contact.phone"),
    (re.compile(r"linkedin"), "links.linkedin"),
]
_FILE_RESUME = re.compile(r"resume|\bcv\b|curriculum")
_FILE_COVER = re.compile(r"cover[ _-]?letter|motivation")


_SKILL_ALIAS = {
    "js": "javascript", "ts": "typescript", "reactjs": "react", "react.js": "react",
    "nodejs": "node.js", "node js": "node.js", "node": "node.js", "k8s": "kubernetes",
    "postgres": "postgresql", "gen ai": "generative ai", "genai": "generative ai",
    "llms": "llm", "large language model": "llm", "large language models": "llm",
    "golang": "go", "cpp": "c++", "ml": "machine learning", "dl": "deep learning",
}  # fmt: skip


def canonical_skill(text: str) -> str:
    """Literal, lower-cased skill name with a few spelling aliases (js -> javascript).

    Deliberately NOT the scoring vocabulary: years with LangGraph must not be answered with the
    years for LangChain just because the scorer treats them as one topic.
    """
    t = re.sub(r"\(.*?\)", " ", text.lower())
    t = re.sub(r"[^\w+#./ -]", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" .-/")
    return _SKILL_ALIAS.get(t, t)


def _clean_label(label: str) -> str:
    s = re.sub(r"\s*[*✱]+\s*$", "", (label or "").strip().lower())
    s = re.sub(r"\((required|optional)\)", "", s)
    s = re.sub(r"\s+", " ", s).strip(" :?.")
    return s


def _hint(f: Field) -> str:
    return f"{f.element_id} {f.name} {f.label} {f.accept}".lower()


def _match_file(f: Field) -> RuleMatch | None:
    hint = _hint(f)
    if _FILE_COVER.search(hint):
        return RuleMatch("cover_letter.upload", 0.95, "label" if f.label else "id")
    if _FILE_RESUME.search(hint):
        return RuleMatch("resume.upload", 0.95 if f.label else 0.9, "label" if f.label else "id")
    return None  # an unlabeled file input is not guessed (maybe a certificate)


def _match_phone_country(f: Field, label: str) -> RuleMatch | None:
    """A choice whose options carry dialing codes."""
    codes = sum(bool(re.search(r"\(\+\d{1,4}\)|^\+\d", o)) for o in f.options)
    if f.is_choice and codes >= 3:
        return RuleMatch("contact.phone_country", 0.9, "options")
    return None


def _match_autocomplete(f: Field, label: str) -> RuleMatch | None:
    for token, intent in AUTOCOMPLETE.items():
        if f.autocomplete.split()[-1:] == [token]:
            return RuleMatch(intent, 0.97, "autocomplete")
    return None


def _match_tables(f: Field, label: str) -> RuleMatch | None:
    """Sensitive and EEO patterns (listed first so they are never mistaken for normal fields)."""
    for intent, rx in (*SENSITIVE, *EEO):
        if rx.search(label):
            return RuleMatch(intent, 0.95, "label")
    return None


def _match_authorisation(f: Field, label: str) -> RuleMatch | None:
    sponsor, auth = _SPONSOR.search(label), _AUTH.search(label)
    if sponsor and auth:
        return RuleMatch("work_auth.sponsorship", 0.0, "label", note="ambiguous")
    if sponsor:
        return RuleMatch("work_auth.sponsorship", 0.95, "label")
    if auth:
        return RuleMatch("work_auth.authorized", 0.95, "label")
    return None


def _match_skill_yesno(f: Field, label: str) -> RuleMatch | None:
    """Yes/no "do you have experience / skills with X": answered from the skills you claim."""
    if not ((f.is_choice or f.popup) and f.type != "checkbox" and _SKILL_YESNO.search(label)):
        return None
    if _YEARS.search(label) and "how many" in label:
        return None
    return RuleMatch("experience.skill_yesno", 0.85, "label")


def _match_years(f: Field, label: str) -> RuleMatch | None:
    if not (f.is_text or f.type in {"number", "combobox", "select"}):
        return None
    if not (_YEARS.search(label) or "experience" in label):
        return None
    if _YEARS.search(label):
        for rx in (_SKILL_A, _SKILL_C, _SKILL_B):
            m = rx.search(label)
            skill = m.group("s").strip() if m else ""
            first = skill.split(" ")[0] if skill else ""
            if skill and first not in _NOT_SKILL and skill not in _NOT_SKILL:
                return RuleMatch(
                    f"experience.years.{canonical_skill(skill)}", 0.9, "label", note=skill
                )
    if _TOTAL.search(label):
        return RuleMatch("experience.years_total", 0.9, "label")
    return None


def _match_normal(f: Field, label: str) -> RuleMatch | None:
    for intent, rx in NORMAL:
        if rx.search(label):
            return RuleMatch(intent, 0.95, "label")
    return None


def _match_contact_types(f: Field, label: str) -> RuleMatch | None:
    if f.type == "email" or (f.is_text and re.search(r"(^|\b)e-?mail( address)?$", label)):
        return RuleMatch("contact.email", 0.95 if f.type == "email" else 0.9, "type")
    phone = re.search(r"\b(phone|mobile|telephone|cell)( number)?$", label)
    if f.type == "tel" or (f.is_text and phone):
        return RuleMatch("contact.phone", 0.95 if f.type == "tel" else 0.9, "type")
    return None


def _match_name_tokens(f: Field, label: str) -> RuleMatch | None:
    """Unlabeled controls: only strong name/id tokens count."""
    if label:
        return None
    for rx, intent in _NAME_TOKENS:
        if rx.search(f"{f.name} {f.element_id}".lower()):
            return RuleMatch(intent, 0.85, "name")
    return None


# Order matters: the first matcher that answers wins. Add a new matcher by appending a function.
_MATCHERS = (
    _match_phone_country,
    _match_autocomplete,
    _match_tables,
    _match_authorisation,
    _match_skill_yesno,
    _match_years,
    _match_normal,
    _match_contact_types,
    _match_name_tokens,
)


def match_field(f: Field) -> RuleMatch | None:
    """Best intent for a field, or None. `note='ambiguous'` marks a compound question."""
    if f.type == "file":
        return _match_file(f)
    label = _clean_label(f.label)
    for matcher in _MATCHERS:
        hit = matcher(f, label)
        if hit is not None:
            return hit
    return None


def normalize_label(label: str) -> str:
    return norm(_clean_label(label))
