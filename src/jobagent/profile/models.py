"""Candidate profile (profile.yaml). LOCAL ONLY: never shipped, never logged, never sent to an LLM.

Every value here was typed by the user into `agent profile` (or edited by hand). Nothing is
invented: a missing value stays missing and the form engine asks instead of guessing.
Per-country blocks (work authorization, relocation, compensation) are keyed by canonical country
names (see engine/locations.py) and chosen by the COUNTRY OF THE JOB, not of the candidate.
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

from ..engine.locations import canonical_country


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid")


CURRENCIES = {
    "INR", "EUR", "GBP", "NZD", "AED", "USD", "CHF", "SGD", "AUD", "CAD", "SEK", "DKK", "NOK",
    "PLN", "CZK", "HUF", "JPY", "CNY", "HKD", "SAR", "QAR", "ILS", "ZAR", "BRL", "MXN", "KRW",
}  # fmt: skip
DEFAULT_CURRENCY = {
    "India": "INR",
    "Germany": "EUR",
    "United Kingdom": "GBP",
    "New Zealand": "NZD",
    "United Arab Emirates": "AED",
}
EEO_KEYS = ("gender", "hispanic_latino", "race", "veteran", "disability")
DECLINE = "decline"  # stored value meaning "choose the decline / prefer-not-to-say option"

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^\+\d{7,15}$")


def normalize_phone(raw: str) -> str:
    """'+91 98765-43210' -> '+919876543210'. Raises ValueError without a leading +country code."""
    s = re.sub(r"[\s().-]", "", raw or "")
    if not _PHONE.match(s):
        raise ValueError("phone must start with + and the country code, 7-15 digits (+91...)")
    return s


def parse_yes_no(raw: Any) -> bool | None:
    s = str(raw if raw is not None else "").strip().lower()
    if s in {"y", "yes", "true", "1"}:
        return True
    if s in {"n", "no", "false", "0"}:
        return False
    return None


def _country(v: str) -> str:
    c = canonical_country(v)
    if not c:
        raise ValueError(f"unknown country '{v}' (use the full country name, e.g. India)")
    return c


Country = Annotated[str, AfterValidator(_country)]


class Identity(_S):
    first_name: str = ""
    last_name: str = ""
    preferred_first_name: str = ""
    email: str = ""
    phone: str = ""  # +<country code><number>

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip()
        if v and not _EMAIL.match(v):
            raise ValueError("not a valid email address")
        return v

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        return normalize_phone(v) if v.strip() else ""


class Residence(_S):
    city: str = ""
    region: str = ""
    country: str = ""

    @field_validator("country")
    @classmethod
    def _c(cls, v: str) -> str:
        return _country(v) if v.strip() else ""


class Links(_S):
    linkedin: str = ""
    github: str = ""
    portfolio: str = ""
    website: str = ""

    @field_validator("linkedin", "github", "portfolio", "website")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"^https?://[^\s/]+\.[^\s/]+", v):
            raise ValueError("links must start with https:// and include a host")
        return v

    @field_validator("linkedin")
    @classmethod
    def _li(cls, v: str) -> str:
        if v and "linkedin.com/" not in v.lower():
            raise ValueError("the LinkedIn link must be a linkedin.com address")
        return v


class CountryTerms(_S):
    """Work authorization and relocation for jobs located in ONE country."""

    authorized: bool | None = None
    needs_sponsorship: bool | None = None
    willing_to_relocate: bool | None = None


class Pay(_S):
    """Annual amounts in ONE currency for jobs located in one country (Q-02)."""

    currency: str
    current: int | None = Field(None, ge=0)
    expected: int | None = Field(None, ge=0)

    @field_validator("currency")
    @classmethod
    def _cur(cls, v: str) -> str:
        v = v.strip().upper()
        if v not in CURRENCIES:
            raise ValueError(f"unknown currency '{v}' (ISO code such as INR, EUR, GBP)")
        return v


class ResumeVariant(_S):
    """An approved resume PDF (Q-07). `keywords` pick it for a job; `default` is the fallback."""

    name: str
    path: str
    keywords: list[str] = Field(default_factory=list)
    default: bool = False

    @field_validator("name")
    @classmethod
    def _n(cls, v: str) -> str:
        v = v.strip().lower()
        if not re.match(r"^[a-z0-9][a-z0-9_-]{0,39}$", v):
            raise ValueError("resume name: letters, digits, - or _ (max 40)")
        return v

    @field_validator("keywords")
    @classmethod
    def _k(cls, v: list[str]) -> list[str]:
        return sorted({k.strip().lower() for k in v if k.strip()})


class Employment(_S):
    company: str
    title: str
    start: str = ""
    end: str = ""
    summary: str = Field("", max_length=1500)  # what you did there, in your own words


class Project(_S):
    """A project you worked on during a job. Used only to help draft answers you then approve."""

    name: str = Field(min_length=1, max_length=200)
    company: str = Field("", max_length=200)  # the employer it belongs to (or blank)
    role: str = Field("", max_length=500)
    summary: str = Field("", max_length=2000)  # what it was and what you built / decided
    tech: list[str] = Field(default_factory=list)
    outcome: str = Field("", max_length=1000)  # measurable result, if any


class Education(_S):
    school: str
    degree: str = ""
    field: str = ""
    start_year: int | None = None
    end_year: int | None = None


class Profile(_S):
    identity: Identity = Field(default_factory=Identity)
    residence: Residence = Field(default_factory=Residence)
    links: Links = Field(default_factory=Links)
    current_company: str = ""
    current_title: str = ""
    years_total: float | None = Field(None, ge=0, le=60)
    skill_years: dict[str, float] = Field(default_factory=dict)
    # Countries where you may work WITHOUT sponsorship. Every other country is answered
    # "not authorised, sponsorship needed". None = never set (such questions are asked).
    authorized_countries: list[Country] | None = None
    # Answer to "willing to relocate?" for every country without its own answer (user decision).
    relocation_default: bool = True
    work_auth: dict[Country, CountryTerms] = Field(default_factory=dict)
    pay: dict[Country, Pay] = Field(default_factory=dict)
    notice_period_days: int | None = Field(None, ge=0, le=365)
    earliest_start: str = ""
    how_heard: str = ""
    eeo: dict[str, str] = Field(default_factory=dict)
    resumes: list[ResumeVariant] = Field(default_factory=list)
    employment: list[Employment] = Field(default_factory=list)
    education: list[Education] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)

    @field_validator("authorized_countries")
    @classmethod
    def _auth(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        out: list[str] = []
        for c in v:
            if c not in out:
                out.append(c)
        return out

    @field_validator("skill_years")
    @classmethod
    def _sy(cls, v: dict[str, float]) -> dict[str, float]:
        out: dict[str, float] = {}
        for k, y in v.items():
            if not (0 <= float(y) <= 60):
                raise ValueError(f"years for '{k}' must be 0-60")
            out[str(k).strip().lower()] = float(y)
        return out

    @field_validator("eeo")
    @classmethod
    def _eeo(cls, v: dict[str, str]) -> dict[str, str]:
        for k in v:
            if k not in EEO_KEYS:
                raise ValueError(f"unknown EEO key '{k}' (allowed: {', '.join(EEO_KEYS)})")
        return {k: str(x).strip() for k, x in v.items() if str(x).strip()}

    @field_validator("resumes")
    @classmethod
    def _resumes(cls, v: list[ResumeVariant]) -> list[ResumeVariant]:
        names = [r.name for r in v]
        if len(set(names)) != len(names):
            raise ValueError("resume names must be unique")
        if sum(r.default for r in v) > 1:
            raise ValueError("only one resume can be the default")
        return v

    # -- derived -------------------------------------------------------------------------
    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.identity.first_name, self.identity.last_name) if p)

    @property
    def location_text(self) -> str:
        return ", ".join(p for p in (self.residence.city, self.residence.region,
                                     self.residence.country) if p)  # fmt: skip
