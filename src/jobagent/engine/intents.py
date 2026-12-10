"""Intent catalogue: the closed set of things a form field can ask for (spec 6.3b / 6.4).

A field is mapped to an intent by rules (engine/rules.py). Only intents whose sensitivity is
`normal` or `eeo` can ever be filled automatically; `legal`, `consent`, `signature` and
`background` fields always go to the user (truthfulness policy, spec 7).
"""

from __future__ import annotations

from dataclasses import dataclass

NORMAL, EEO, LEGAL, CONSENT, SIGNATURE, BACKGROUND = (
    "normal",
    "eeo",
    "legal",
    "consent",
    "signature",
    "background",
)
NEVER_AUTO = frozenset({LEGAL, CONSENT, SIGNATURE, BACKGROUND})


@dataclass(frozen=True)
class Intent:
    key: str
    sensitivity: str
    doc: str


_LIST = [
    Intent("contact.first_name", NORMAL, "first / given name"),
    Intent("contact.last_name", NORMAL, "last / family name"),
    Intent("contact.preferred_first_name", NORMAL, "preferred first name"),
    Intent("contact.full_name", NORMAL, "full name"),
    Intent("contact.email", NORMAL, "email address"),
    Intent("contact.phone", NORMAL, "phone number"),
    Intent("contact.phone_country", NORMAL, "phone country / dialing-code selector"),
    Intent("location.city", NORMAL, "current city"),
    Intent("location.region", NORMAL, "state / region"),
    Intent("location.country", NORMAL, "country of residence"),
    Intent("location.full", NORMAL, "current location (city, region, country)"),
    Intent("links.linkedin", NORMAL, "LinkedIn profile URL"),
    Intent("links.github", NORMAL, "GitHub URL"),
    Intent("links.portfolio", NORMAL, "portfolio URL"),
    Intent("links.website", NORMAL, "personal website URL"),
    Intent("resume.upload", NORMAL, "resume file upload (variant chosen per job)"),
    Intent("cover_letter.upload", NORMAL, "cover letter file upload (never generated)"),
    Intent("employment.current_company", NORMAL, "current company"),
    Intent("employment.current_title", NORMAL, "current job title"),
    Intent("experience.years_total", NORMAL, "total years of professional experience"),
    Intent("experience.years", NORMAL, "years with <skill> (key: experience.years.<skill>)"),
    Intent("experience.skill_yesno", NORMAL, "yes/no: experience with a skill you claim"),
    Intent("work_auth.authorized", NORMAL, "authorized to work in the job's country"),
    Intent("work_auth.sponsorship", NORMAL, "needs visa sponsorship for the job's country"),
    Intent("relocation.willing", NORMAL, "willing to relocate to the job's country"),
    Intent("compensation.expected", NORMAL, "expected annual compensation (job country currency)"),
    Intent("compensation.current", NORMAL, "current annual compensation (job country currency)"),
    Intent("notice_period", NORMAL, "notice period"),
    Intent("start_date", NORMAL, "earliest start date / availability"),
    Intent("referral.source", NORMAL, "how did you hear about this job"),
    Intent("eeo.gender", EEO, "gender (voluntary self-identification)"),
    Intent("eeo.hispanic_latino", EEO, "Hispanic/Latino (voluntary)"),
    Intent("eeo.race", EEO, "race / ethnicity (voluntary)"),
    Intent("eeo.veteran", EEO, "veteran status (voluntary)"),
    Intent("eeo.disability", EEO, "disability status (voluntary)"),
    Intent("legal.attest", LEGAL, "certification / declaration / acknowledgement"),
    Intent("consent.privacy", CONSENT, "privacy policy / data processing consent"),
    Intent("consent.terms", CONSENT, "terms and conditions agreement"),
    Intent("signature.name", SIGNATURE, "electronic signature"),
    Intent("background.check", BACKGROUND, "background check consent"),
    Intent("background.criminal", BACKGROUND, "criminal history question"),
]
INTENTS: dict[str, Intent] = {i.key: i for i in _LIST}


def sensitivity_of(intent: str | None) -> str:
    if not intent:
        return NORMAL
    base = "experience.years" if intent.startswith("experience.years.") else intent
    it = INTENTS.get(base)
    return it.sensitivity if it else NORMAL


def is_known(intent: str) -> bool:
    return intent in INTENTS or (
        intent.startswith("experience.years.") and len(intent) > len("experience.years.")
    )


# Intents the answer bank may supply when the profile has no value (everything else is answered in
# the profile itself: identity, work authorization, compensation, EEO, resumes).
BANK_INTENTS = frozenset(
    {
        "links.linkedin", "links.github", "links.portfolio", "links.website",
        "location.city", "location.region", "location.full", "location.country",
        "employment.current_company", "employment.current_title",
        "referral.source", "notice_period", "start_date",
    }
)  # fmt: skip


def bank_ok(intent: str) -> bool:
    return intent in BANK_INTENTS or intent.startswith("experience.years.")
