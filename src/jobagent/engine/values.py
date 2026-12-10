"""Value resolution (UFE step 5): intent -> the user's VERIFIED value, or an honest 'ask'.

Values come only from profile.yaml and answers.yaml (typed by the user). This module never
invents, rounds up or infers a value. Anything it cannot place exactly becomes `ask`.
The returned values are consumed by the executor and are NEVER logged or stored in the database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..profile.models import DECLINE, Profile
from ..profile.store import AnswerBank
from .fields import Field
from .intents import NEVER_AUTO, sensitivity_of
from .locations import countries_in_text, countries_of_location, parse_location
from .options import Want, norm, pick, real_options
from .rules import FILL_MIN, RuleMatch
from .similar import AUTO, AUTO_LONG, SUGGEST, best_match  # noqa: F401

# Final statuses of a field decision
FILL, ASK, SKIP, NEVER = "fill", "ask", "skip", "never"


@dataclass
class JobContext:
    """What the form is for. `country` selects the per-country answers (Q-01, Q-02)."""

    country: str | None = None
    countries: tuple[str, ...] = ()  # every country the job's location text names
    title: str = ""
    description: str = ""
    company: str = ""
    skills: Any = None  # the SkillBook from skills.yaml (what you claim), when available

    @property
    def all_countries(self) -> tuple[str, ...]:
        return self.countries or ((self.country,) if self.country else ())

    @classmethod
    def from_job(cls, row: dict[str, object]) -> JobContext:
        country = row.get("country")
        if not country and row.get("location"):
            country = parse_location(str(row["location"])).country
        spans = countries_of_location(str(row.get("location") or ""))
        return cls(
            country=str(country) if country else None,
            countries=tuple(spans) if len(spans) > 1 else (),
            title=str(row.get("title") or ""),
            description=str(row.get("description") or ""),
            company=str(row.get("company") or ""),
        )


@dataclass
class Resolution:
    status: str
    intent: str | None = None
    value: str | None = None  # text to type / option text to choose / file path: never logged
    source: str = ""  # where the value came from (no value inside)
    verified: bool = False
    reason: str = ""
    option: str | None = None
    want: Want | None = None  # combobox whose options are only known once opened
    mode: str = "type"  # type | pick | typeahead
    detail: str = ""
    extra: dict[str, str] = field(default_factory=dict)


def choose_resume(profile: Profile, job: JobContext) -> tuple[str, str] | None:
    """Pick an approved resume deterministically (spec 7.4): keyword hits, title counts triple.

    Returns (variant name, file path) or None when no usable variant exists. Ties and no hits
    fall back to the default variant, then to the only variant.
    """
    usable = [r for r in profile.resumes if Path(r.path).expanduser().is_file()]
    if not usable:
        return None
    title, desc = job.title.lower(), job.description.lower()

    def score(r) -> int:
        return sum(3 * (k in title) + (k in desc) for k in r.keywords)

    scored = sorted(usable, key=lambda r: -score(r))
    best = scored[0]
    tied = [r for r in scored if score(r) == score(best)]
    if score(best) > 0 and len(tied) == 1:
        return best.name, str(Path(best.path).expanduser())
    default = next((r for r in usable if r.default), None)
    if default:
        return default.name, str(Path(default.path).expanduser())
    if len(usable) == 1:
        return usable[0].name, str(Path(usable[0].path).expanduser())
    return None


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def _yes_no_want(want: Want, text: str) -> Want:
    """A saved sentence that opens with yes/no ("Yes, I built APIs...") answers a Yes/No list."""
    if want.kind != "text":
        return want
    first = norm(text).split(" ")[0] if norm(text) else ""
    if first in {"yes", "y"}:
        return Want("yes_no", text, flag=True)
    if first in {"no", "n"}:
        return Want("yes_no", text, flag=False)
    return want


class _Ask(Exception):
    """Raised inside resolution when the honest outcome is 'ask the user'."""


# intents where an exact answer you typed beats "the rules could not decide"
OWN_ANSWER_INTENTS = {"experience.skill_yesno"}
TYPEAHEAD_INTENTS = {"location.city", "location.full", "location.region"}


class Resolver:
    def __init__(
        self,
        profile: Profile,
        bank: AnswerBank,
        job: JobContext,
        session: dict[str, str] | None = None,
    ) -> None:
        self.p, self.bank, self.job = profile, bank, job
        # answers typed in the terminal for THIS form only (key: normalised question text)
        self.session = session or {}

    # -- entry point ----------------------------------------------------------------------
    def resolve(self, f: Field, m: RuleMatch | None) -> Resolution:
        r = self._resolve(f, m)
        typed = self.session.get(norm(f.label)) if f.label else None
        if typed is None or r.status != ASK or f.type == "file":
            return r
        if sensitivity_of(m.intent if m else None) in NEVER_AUTO:
            return r
        try:
            out = self._deliver(f, Want("text", typed), typed, "typed:terminal", True, None)
        except _Ask:
            return r
        out.intent = m.intent if m else None
        return out

    def _resolve(self, f: Field, m: RuleMatch | None) -> Resolution:
        intent = m.intent if m else None
        sens = sensitivity_of(intent)

        def unresolved(reason: str) -> Resolution:
            return Resolution(ASK if f.required else SKIP, intent, reason=reason)

        try:
            if m is None:
                own = self._own_answer(f)
                if own:
                    return own
                near = self._similar(f)
                if isinstance(near, Resolution):
                    return near
                return unresolved(
                    near or "no rule understands this question and no saved answer matches it"
                )
            if m.note == "ambiguous":
                return self._own_answer(f) or unresolved("one question mixes two topics")
            if sens in NEVER_AUTO:
                return Resolution(
                    NEVER if f.required else SKIP,
                    intent,
                    reason=f"{sens} item: only you answer it, on the form",
                )
            if m.confidence < FILL_MIN:
                return unresolved(f"low confidence ({m.confidence:.2f})")
            try:
                r = self._for_intent(f, m)
            except _Ask:
                # a skill question the rules cannot decide: your own exact answer to it wins
                own = self._own_answer(f) if intent in OWN_ANSWER_INTENTS else None
                if own is None:
                    raise
                return own
        except _Ask as e:
            return unresolved(str(e))
        r.intent = intent
        return r

    def _own_answer(self, f: Field) -> Resolution | None:
        """Your saved answer to this exact question (same wording), if there is one."""
        hit = self.bank.find_by_label(f.label) if f.label else None
        if not hit:
            return None
        key, entry = hit
        value = str(entry["value"])
        try:
            return self._deliver(
                f, Want("text", value), value, f"answer_bank:{key}",
                bool(entry.get("verified")), None,
            )  # fmt: skip
        except _Ask:
            return None

    def _similar(self, f: Field) -> Resolution | str | None:
        """Reuse a very similar question you answered, or return a hint about a near one."""
        if not f.label:
            return None
        cands = {
            k: str(e["label"])
            for k, e in self.bank.entries.items()
            if k.startswith("q:") and e.get("label")
        }
        m = best_match(f.label, cands) if cands else None
        if m is None:
            return None
        need = AUTO_LONG if f.type == "textarea" else AUTO
        if m.same_anchors and m.score >= need:
            entry = self.bank.entries[m.key]
            v = str(entry["value"])
            try:
                return self._deliver(
                    f, Want("text", v), v, f"answer_bank:similar {m.key}",
                    bool(entry.get("verified")), None,
                )  # fmt: skip
            except _Ask as e:
                return f"similar to a question you answered ({m.score:.0%}) but: {e}"
        why = "" if m.same_anchors else " (names or numbers differ)"
        return (
            f"looks like a question you answered ({m.score:.0%}: '{m.label[:50]}'){why}: "
            "not reused automatically; answer it once with agent review --answer"
        )

    # -- delivery -------------------------------------------------------------------------
    def _deliver(
        self, f: Field, want: Want, text: str, source: str, verified: bool, intent: str | None
    ) -> Resolution:
        """Turn a verified want into a fill decision for this concrete field."""
        if f.type == "file":
            raise _Ask("a file field cannot be answered from text")
        if f.type == "date":
            raise _Ask("date pickers are not driven in this version")
        if f.type == "checkbox":
            raise _Ask("a single checkbox is not answered automatically")
        if f.is_choice:
            exact = want
            want = _yes_no_want(want, text)
            opts = real_options(f.options)
            if opts:
                opt = pick(exact, opts) or pick(want, opts)
                if not opt:
                    raise _Ask("your saved answer does not match exactly one of the options")
                return Resolution(
                    FILL, value=text, option=opt, source=source, verified=verified, mode="pick"
                )
            if f.popup:  # options appear only when the list is opened: match then
                mode = "typeahead" if intent in TYPEAHEAD_INTENTS else "pick"
                return Resolution(
                    FILL, value=text, want=want, source=source, verified=verified, mode=mode
                )
            raise _Ask("this choice has no readable options")
        if f.popup and intent in TYPEAHEAD_INTENTS:
            return Resolution(FILL, value=text, source=source, verified=verified, mode="typeahead")
        return Resolution(FILL, value=text, source=source, verified=verified)

    def _text(self, f: Field, value: str, source: str, intent: str) -> Resolution:
        return self._deliver(f, Want("text", value), value, source, True, intent)

    def _country(self, f: Field) -> str:
        """The ONE country a country-specific answer is for; otherwise ask (never guess).

        A job whose location names several countries is ambiguous unless the question itself
        names exactly one of them.
        """
        job_countries = self.job.all_countries
        if not job_countries:
            raise _Ask("the job's country is unknown (country-specific answer)")
        mentioned = countries_in_text(f.label)
        named = mentioned - {"EU"}
        if "EU" in mentioned and not named:
            raise _Ask("the question is about the EU, not one country")
        if named:
            if len(named) == 1 and next(iter(named)) in job_countries:
                return next(iter(named))
            if len(job_countries) == 1 and job_countries[0] in named:
                return job_countries[0]
            raise _Ask(
                f"the question is about {', '.join(sorted(named))} but the job is in "
                f"{', '.join(job_countries)}"
            )
        if len(job_countries) > 1:
            raise _Ask(
                f"the job is located in more than one country ({', '.join(job_countries)}): "
                "answer for the country you will apply for"
            )
        return job_countries[0]

    def _bank_or_ask(self, f: Field, intent: str, what: str) -> Resolution:
        entry = self.bank.get(intent)
        if entry:
            v = str(entry["value"])
            return self._deliver(
                f, Want("text", v), v, f"answer_bank:{intent}", bool(entry.get("verified")), intent
            )
        raise _Ask(f"{what} is not in your profile or answers")

    # -- per intent -----------------------------------------------------------------------
    # -- per intent: one small handler each; DISPATCH maps an intent (or a prefix) to it ---------
    def _for_intent(self, f: Field, m: RuleMatch) -> Resolution:
        i = m.intent
        if i in self._SIMPLE:
            return self._h_simple(f, i)
        handler = self._EXACT.get(i)
        if handler is None:
            for prefix, name in self._PREFIX:
                if i.startswith(prefix):
                    handler = name
                    break
        if handler is None:
            raise _Ask(f"no value source for '{i}'")
        return getattr(self, handler)(f, i)

    # intent -> (profile attribute path, source reference)
    _SIMPLE = {
        "contact.first_name": ("identity.first_name", "profile:identity.first_name"),
        "contact.last_name": ("identity.last_name", "profile:identity.last_name"),
        "contact.preferred_first_name": (
            "identity.preferred_first_name", "profile:identity.preferred_first_name"),
        "contact.full_name": ("full_name", "profile:identity.name"),
        "contact.email": ("identity.email", "profile:identity.email"),
        "contact.phone": ("identity.phone", "profile:identity.phone"),
        "location.city": ("residence.city", "profile:residence.city"),
        "location.region": ("residence.region", "profile:residence.region"),
        "location.full": ("location_text", "profile:residence"),
        "links.linkedin": ("links.linkedin", "profile:links.linkedin"),
        "links.github": ("links.github", "profile:links.github"),
        "links.portfolio": ("links.portfolio", "profile:links.portfolio"),
        "links.website": ("links.website", "profile:links.website"),
        "employment.current_company": ("current_company", "profile:current_company"),
        "employment.current_title": ("current_title", "profile:current_title"),
        "referral.source": ("how_heard", "profile:how_heard"),
    }  # fmt: skip
    _EXACT = {
        "contact.phone_country": "_h_phone_country",
        "location.country": "_h_country_of_residence",
        "resume.upload": "_h_resume",
        "cover_letter.upload": "_h_cover_letter",
        "work_auth.authorized": "_h_work_auth",
        "work_auth.sponsorship": "_h_work_auth",
        "experience.skill_yesno": "_skill_yesno",
        "relocation.willing": "_relocation",
        "compensation.expected": "_compensation",
        "compensation.current": "_compensation",
        "notice_period": "_notice",
        "start_date": "_h_start_date",
        "experience.years_total": "_h_years_total",
    }
    _PREFIX = (("experience.years.", "_h_years_skill"), ("eeo.", "_h_eeo"))

    def _profile_value(self, path: str) -> str:
        obj: Any = self.p
        for part in path.split("."):
            obj = getattr(obj, part)
        return str(obj or "")

    def _h_simple(self, f: Field, i: str) -> Resolution:
        path, source = self._SIMPLE[i]
        value = self._profile_value(path)
        if value:
            res = self._text(f, value, source, i)
            if i.startswith("location."):
                res.extra = {"region": self.p.residence.region, "country": self.p.residence.country}
            return res
        return self._bank_or_ask(f, i, i.split(".")[-1].replace("_", " "))

    def _h_phone_country(self, f: Field, i: str) -> Resolution:
        phone = self.p.identity.phone
        if not phone:
            raise _Ask("phone number is missing (needed for the country code)")
        return self._deliver(f, Want("dialing", phone), phone, "profile:identity.phone", True, i)

    def _h_country_of_residence(self, f: Field, i: str) -> Resolution:
        c = self.p.residence.country
        if not c:
            return self._bank_or_ask(f, i, "country of residence")
        return self._deliver(f, Want("country", c), c, "profile:residence.country", True, i)

    def _h_resume(self, f: Field, i: str) -> Resolution:
        if f.type != "file":
            raise _Ask("resume question is not a file upload")
        pickd = choose_resume(self.p, self.job)
        if not pickd:
            raise _Ask("no usable approved resume (agent profile resumes add)")
        name, path = pickd
        return Resolution(
            FILL, value=path, source=f"profile:resume[{name}]", verified=True,
            extra={"variant": name},
        )  # fmt: skip

    def _h_cover_letter(self, f: Field, i: str) -> Resolution:
        raise _Ask("cover letters are never generated; upload one yourself")

    def _h_work_auth(self, f: Field, i: str) -> Resolution:
        p = self.p
        c = self._country(f)
        if p.authorized_countries is not None:
            listed = c in p.authorized_countries
            val: bool | None = listed if i == "work_auth.authorized" else not listed
            src = f"profile:authorized_countries[{'listed' if listed else 'not listed'} {c}]"
        else:  # older profiles: per-country answers
            t = p.work_auth.get(c)
            val = None
            if t is not None:
                val = t.authorized if i == "work_auth.authorized" else t.needs_sponsorship
            if val is None:
                raise _Ask(
                    "you have not saved where you may work without sponsorship "
                    "(run: agent profile authorized set COUNTRY, COUNTRY)"
                )
            src = f"profile:work_auth[{c}].{i.split('.')[-1]}"
        return self._deliver(
            f, Want("yes_no", flag=bool(val)), "Yes" if val else "No", src, True, i
        )

    def _h_start_date(self, f: Field, i: str) -> Resolution:
        if self.p.earliest_start:
            return self._text(f, self.p.earliest_start, "profile:earliest_start", i)
        return self._bank_or_ask(f, i, "start date")

    def _h_years_total(self, f: Field, i: str) -> Resolution:
        return self._years(f, self.p.years_total, "profile:years_total", i)

    def _h_years_skill(self, f: Field, i: str) -> Resolution:
        skill = i.removeprefix("experience.years.")
        y = self.p.skill_years.get(skill)
        if y is not None:
            return self._years(f, y, f"profile:skill_years[{skill}]", i)
        entry = self.bank.get(i)
        if entry:
            try:
                return self._years(f, float(str(entry["value"]).strip()), f"answer_bank:{i}", i)
            except ValueError:
                raise _Ask("saved years answer is not a number") from None
        raise _Ask(f"years with '{skill}' are not in your profile (agent profile)")

    def _h_eeo(self, f: Field, i: str) -> Resolution:
        return self._eeo(f, i.removeprefix("eeo."))

    def _skill_yesno(self, f: Field, i: str = "experience.skill_yesno") -> Resolution:
        """Yes only when the skills you claim cover the question; never a guessed No."""
        book = self.job.skills
        label = f.label
        low = label.lower()
        claimed: set[str] = set()
        mentioned: set[str] = set()
        if book is not None:
            mentioned = set(book.find(label))
            claimed = {s for s in mentioned if s in book.have}
        for lit, yrs in self.p.skill_years.items():  # skills with years typed in your profile
            if re.search(rf"(?<![\w+#.]){re.escape(lit)}(?![\w+#])", low):
                mentioned.add(lit)
                if yrs > 0:
                    claimed.add(lit)
        if not mentioned:
            raise _Ask("none of the skills in this question is in your skill list (skills.yaml)")
        tail = re.split(r"\b(?:in|with|of|using|on)\b", low, maxsplit=1)[-1]
        items = [x for x in re.split(r",|/|&|\band/or\b|\bor\b|\band\b", tail) if x.strip()]
        any_of = bool(re.search(r"\bor\b|and/or|/", tail))
        m = re.search(r"(\d+)\s*\+?\s*(?:years?|yrs?)", low)
        if m:  # "5+ years with Python": compare with the years you typed
            need = float(m.group(1))
            known = [self.p.skill_years[s] for s in mentioned if s in self.p.skill_years]
            if not known or len(mentioned) != 1:
                raise _Ask("a years threshold needs the years of that skill in your profile")
            val = known[0] >= need
        elif re.search(r"\b(expert|advanced|senior|lead)\b", low):
            ys = [self.p.skill_years[s] for s in claimed if s in self.p.skill_years]
            if not ys or len(ys) != len(claimed) or max(ys) < 5:
                raise _Ask("'expert' level is not backed by years in your profile")
            val = True
        elif any_of:
            if not claimed:
                raise _Ask("you do not claim any of the listed skills (not answered No for you)")
            val = True
        else:
            if claimed != mentioned or len(items) > len(mentioned) + 1:
                raise _Ask("your skill list does not cover every skill in this question")
            val = True
        label_src = " ".join(sorted(re.sub(r"[^A-Za-z0-9_. -]", "", s) for s in claimed))
        return self._deliver(
            f, Want("yes_no", flag=val), "Yes" if val else "No",
            f"profile:skills[{label_src or 'listed'}]", True, "experience.skill_yesno",
        )  # fmt: skip

    def _relocation(self, f: Field, i: str = "relocation.willing") -> Resolution:
        """A country's own answer wins; every other country gets the user's default (Q-17)."""
        p = self.p
        named = countries_in_text(f.label) - {"EU"}
        relevant = list(named) if len(named) == 1 else list(self.job.all_countries)
        explicit: dict[str, bool] = {
            c: willing
            for c in relevant
            if c in p.work_auth and (willing := p.work_auth[c].willing_to_relocate) is not None
        }
        if len(set(explicit.values())) > 1:  # countries disagree: the user decides
            raise _Ask("your relocation answers differ between the job's countries")
        if explicit:
            c, val = next(iter(explicit.items()))
            src = f"profile:work_auth[{c}].willing_to_relocate"
        else:
            val, src = p.relocation_default, "profile:relocation_default"
        return self._deliver(f, Want("yes_no", flag=val), "Yes" if val else "No", src, True,
                             "relocation.willing")  # fmt: skip

    def _years(self, f: Field, y: float | None, source: str, intent: str) -> Resolution:
        if y is None:
            raise _Ask("years of experience are not in your profile")
        return self._deliver(f, Want("range", _num(y), num=y), _num(y), source, True, intent)

    def _compensation(self, f: Field, intent: str) -> Resolution:
        c = self._country(f)
        pay = self.p.pay.get(c)
        if pay is None:
            raise _Ask(f"no compensation saved for {c} (run: agent profile)")
        amount = pay.expected if intent.endswith("expected") else pay.current
        if amount is None:
            raise _Ask(f"{intent} is not saved for {c}")
        label = f.label.lower()
        if re.search(r"month|hour|weekly|lpa|lakh|crore|per day|daily|bonus|variable|stock", label):
            raise _Ask("the question's unit/part is not annual base pay (you store annual amounts)")
        cur = re.findall(r"\b(inr|eur|gbp|nzd|aed|usd|chf|sgd|aud|cad)\b", label)
        if cur and any(x.upper() != pay.currency for x in cur):
            raise _Ask(f"the question asks in {cur[0].upper()} but you store {pay.currency}")
        return self._deliver(
            f,
            Want("range", str(amount), num=float(amount)),
            str(amount),
            f"profile:pay[{c}]",
            True,
            intent,
        )

    def _notice(self, f: Field, i: str = "notice_period") -> Resolution:
        n = self.p.notice_period_days
        if n is None:
            return self._bank_or_ask(f, "notice_period", "notice period")
        label = f.label.lower()
        if not f.is_choice and re.search(r"week|month", label):
            raise _Ask("the question's unit is not days")
        txt = str(n) if (f.type == "number" or "days" in label) else f"{n} days"
        return self._deliver(
            f,
            Want("days", txt, num=float(n)),
            txt,
            "profile:notice_period_days",
            True,
            "notice_period",
        )

    def _eeo(self, f: Field, key: str) -> Resolution:
        ans = self.p.eeo.get(key)
        if not ans:
            raise _Ask("no EEO answer saved (voluntary: left blank unless you set one)")
        if not f.is_choice:
            raise _Ask("EEO question is not a choice list")
        want = Want("decline") if ans.strip().lower() == DECLINE else Want("text", ans)
        return self._deliver(f, want, ans, f"profile:eeo.{key}", True, f"eeo.{key}")
