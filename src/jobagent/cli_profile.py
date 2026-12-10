"""`agent profile` (guided, local) and `agent answers`: where YOUR personal values are entered.

Everything typed here goes only to ~/.job-agent/profile.yaml and answers.yaml (mode 0600). Never
paste personal values into chat. Press Enter at a question to keep the current value, type `-` to
clear it. Invalid input is refused and asked again; if you give up nothing is saved.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from . import prompts
from .cli_runtime import EXIT_ERROR, EXIT_OK
from .config import ConfigError, load_config
from .engine.intents import INTENTS, is_known
from .engine.locations import canonical_country
from .engine.render import banner, card, clip, rule, section, table
from .engine.rules import canonical_skill
from .paths import Paths, get_paths
from .profile.models import (
    DEFAULT_CURRENCY,
    EEO_KEYS,
    CountryTerms,
    Education,
    Employment,
    Identity,
    Links,
    Pay,
    Profile,
    Residence,
    ResumeVariant,
    parse_yes_no,
)
from .profile.store import (
    AnswerBank,
    ProfileError,
    load_profile,
    mask_email,
    mask_phone,
    save_profile,
)

SECTIONS = (
    "identity", "residence", "links", "work", "authorization", "countries", "availability", "eeo",
    "resumes",
)  # fmt: skip


class _GiveUp(Exception):
    pass


def _ask(prompt: str, default: str = "") -> str:
    shown = f" [{default}]" if default else ""
    try:
        ans = input(f"{prompt}{shown}: ").strip()
    except EOFError:
        return default
    return default if ans == "" else ("" if ans == "-" else ans)


def _msg(e: Exception) -> str:
    if isinstance(e, ValidationError):
        return str(e.errors()[0]["msg"]).removeprefix("Value error, ")
    return str(e)


def _ask_valid(prompt: str, default: str, check: Any) -> str:
    """Ask until `check(value)` accepts it (3 tries), then give up without saving anything."""
    for _ in range(3):
        v = _ask(prompt, default)
        try:
            check(v)
            return v
        except (ValueError, ValidationError) as e:
            print(f"  not accepted: {_msg(e)}")
    raise _GiveUp(prompt)


def _field_check(model: type[BaseModel], field: str):
    return lambda v: model.model_validate({field: v})


def _yn(prompt: str, current: bool | None) -> bool | None:
    cur = {True: "yes", False: "no", None: ""}[current]
    for _ in range(3):
        v = _ask(f"{prompt} (yes/no)", cur)
        if v == "":
            return None
        r = parse_yes_no(v)
        if r is not None:
            return r
        print("  please answer yes or no (or - to clear)")
    raise _GiveUp(prompt)


def _int(prompt: str, current: int | None) -> int | None:
    for _ in range(3):
        v = _ask(prompt, "" if current is None else str(current)).replace(",", "").replace("_", "")
        if v == "":
            return None
        if v.isdigit():
            return int(v)
        print("  digits only (no currency symbol), or - to clear")
    raise _GiveUp(prompt)


def _accepted_countries(paths: Paths) -> list[str]:
    try:
        cfg = load_config(paths)
    except ConfigError:
        return []
    out: list[str] = []
    for n in cfg.filters.locations_allowed:
        c = canonical_country(n)
        if c and c not in out:
            out.append(c)
    return out


# -- sections -----------------------------------------------------------------------------------


def _sec_identity(p: dict[str, Any]) -> None:
    i = p.setdefault("identity", {})
    print("\n== Identity ==")
    i["first_name"] = _ask_valid("First name", i.get("first_name", ""), lambda v: None)
    i["last_name"] = _ask_valid("Last name", i.get("last_name", ""), lambda v: None)
    i["preferred_first_name"] = _ask("Preferred first name (optional; blank = never filled)",
                                     i.get("preferred_first_name", ""))  # fmt: skip
    i["email"] = _ask_valid("Email", i.get("email", ""), _field_check(Identity, "email"))
    i["phone"] = _ask_valid(
        "Phone with country code, e.g. +91 98765 43210",
        i.get("phone", ""),
        _field_check(Identity, "phone"),
    )


def _sec_residence(p: dict[str, Any]) -> None:
    r = p.setdefault("residence", {})
    print("\n== Where you live now ==")
    r["city"] = _ask("City", r.get("city", ""))
    r["region"] = _ask("State / region", r.get("region", ""))
    r["country"] = _ask_valid(
        "Country (full name)", r.get("country", ""), _field_check(Residence, "country")
    )


def _sec_links(p: dict[str, Any]) -> None:
    ln = p.setdefault("links", {})
    print("\n== Links (full https:// addresses; blank = never filled) ==")
    for key, label in (("linkedin", "LinkedIn profile"), ("github", "GitHub"),
                       ("portfolio", "Portfolio"), ("website", "Personal website")):  # fmt: skip
        ln[key] = _ask_valid(label, ln.get(key, ""), _field_check(Links, key))


def _sec_work(p: dict[str, Any], default_years: float | None) -> None:
    print("\n== Work and experience ==")
    p["current_company"] = _ask("Current (or latest) company", p.get("current_company", ""))
    p["current_title"] = _ask("Current (or latest) job title", p.get("current_title", ""))
    cur = p.get("years_total")
    suggestion = "" if cur is not None else ("" if default_years is None else f"{default_years:g}")
    shown = f"{cur:g}" if cur is not None else suggestion

    def chk(v: str) -> None:
        if v:
            Profile.model_validate({"years_total": float(v)})

    yrs = _ask_valid("Total years of professional experience", shown, chk)
    p["years_total"] = float(yrs) if yrs else None
    sy = dict(p.get("skill_years") or {})
    print("Years per skill, e.g. python=7  (blank line to finish; name=- removes one):")
    print(f"  now: {', '.join(f'{k}={v:g}' for k, v in sorted(sy.items())) or '(none)'}")
    for _ in range(40):
        line = _ask("skill=years")
        if not line:
            break
        name, _, val = line.partition("=")
        name = canonical_skill(name)
        if not name or not _:
            print("  use the form skill=years, e.g. python=7")
            continue
        if val.strip() == "-":
            if sy.pop(name, None) is None:
                print(f"  '{name}' was not in your list")
            continue
        try:
            sy[name] = float(val)
            Profile.model_validate({"skill_years": {name: sy[name]}})
        except (ValueError, ValidationError) as e:
            sy.pop(name, None)
            print(f"  not accepted: {_msg(e)}")
    p["skill_years"] = sy


def parse_country_list(raw: str) -> tuple[list[str], list[str]]:
    """'India, united kingdom' -> (['India', 'United Kingdom'], unknown names). Commas separate."""
    good: list[str] = []
    bad: list[str] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        c = canonical_country(part)
        if c is None:
            bad.append(part)
        elif c not in good:
            good.append(c)
    return good, bad


def _legacy_authorized(p: dict[str, Any]) -> list[str]:
    return [
        c for c, t in (p.get("work_auth") or {}).items()
        if t.get("authorized") is True and t.get("needs_sponsorship") is False
    ]  # fmt: skip


def _sec_authorization(p: dict[str, Any]) -> None:
    print("\n== Where you may work WITHOUT visa sponsorship ==")
    print("Type the countries (full names, comma separated) where you are legally allowed to work")
    print("and need NO sponsorship. Every OTHER country is answered 'not authorised, sponsorship")
    print("needed' on forms. `none` = no country. Enter keeps the current list.")
    cur = p.get("authorized_countries")
    if cur is None:
        cur = _legacy_authorized(p)
        if cur:
            print("  (suggested from your earlier per-country answers: press Enter to accept)")
    shown = ", ".join(cur)
    for _ in range(3):
        raw = _ask("Authorised countries", shown)
        if raw.strip().lower() == "none":
            p["authorized_countries"] = []
            return
        good, bad = parse_country_list(raw)
        if bad:
            print(f"  not a known country: {', '.join(bad)} (use full names, e.g. United Kingdom)")
            continue
        if not good:
            print("  type at least one country, or `none`")
            continue
        p["authorized_countries"] = good
        return
    raise _GiveUp("Authorised countries")


def _authorized_cmd(paths: Paths, args: argparse.Namespace) -> int:
    """`agent profile authorized [list | set A, B | add A | remove A | none]`."""
    p = _load(paths) or Profile()
    names = list(args.names)
    sub = names[0].lower() if names else "list"
    cur = list(p.authorized_countries) if p.authorized_countries is not None else None
    if sub != "list":
        rest = " ".join(names[1:])
        try:
            if sub == "none":
                new: list[str] | None = []
            elif sub in ("set", "add", "remove"):
                good, bad = parse_country_list(rest)
                if bad or not good:
                    why = f"not a known country: {', '.join(bad)}" if bad else "give a country"
                    raise ValueError(f"{why} (full names, comma separated). Nothing was changed.")
                if sub == "set":
                    new = good
                elif sub == "add":
                    new = [*(cur or []), *[c for c in good if c not in (cur or [])]]
                else:
                    missing = [c for c in good if c not in (cur or [])]
                    if missing:
                        raise ValueError(
                            f"not in your list: {', '.join(missing)} (yours: "
                            f"{', '.join(cur or []) or 'none'}). Nothing was changed."
                        )
                    new = [c for c in (cur or []) if c not in good]
            else:
                raise ValueError(
                    "use: agent profile authorized list | set A, B | add A | remove A | none"
                )
            raw = p.model_dump(mode="json")
            raw["authorized_countries"] = new
            save_profile(paths, Profile.model_validate(raw))
            cur = new
        except (ValueError, ValidationError) as e:
            print(f"ERROR: {_msg(e)}", file=sys.stderr)
            return EXIT_ERROR
    print(banner("WORK AUTHORISATION", "where you may work without sponsorship"))
    if cur is None:
        print(" Not set yet: such questions are ASKED, never guessed.")
        print(" Set it:  agent profile authorized set India, Germany   (or: agent profile)")
    else:
        print(f" Authorised (no sponsorship needed): {', '.join(cur) or '(none)'}")
        print(" Any other country is answered: NOT authorised, sponsorship NEEDED.")
    return EXIT_OK


def _sec_countries(p: dict[str, Any], countries: list[str]) -> None:
    print("\n== Per-country answers: relocation and pay (for jobs located in that country) ==")
    if not countries:
        raw = _ask("Countries to answer for (comma separated full names)", "")
        countries = [c for c in (canonical_country(x) for x in raw.split(",")) if c]
        if not countries:
            print("  no known country given: skipped")
            return
    wa = p.setdefault("work_auth", {})
    pay = p.setdefault("pay", {})
    for c in countries:
        print(f"\n-- {c} --")
        t = wa.get(c, {})
        wa[c] = {
            "authorized": t.get("authorized"),  # kept as is; the authorised list decides
            "needs_sponsorship": t.get("needs_sponsorship"),
            "willing_to_relocate": _yn(f"Willing to relocate to {c}?", t.get("willing_to_relocate")),
        }  # fmt: skip
        CountryTerms.model_validate(wa[c])
        pw = pay.get(c, {})
        cur = _ask_valid(
            f"Currency for {c} pay (ISO code)",
            pw.get("currency", DEFAULT_CURRENCY.get(c, "")),
            lambda v: Pay.model_validate({"currency": v}),
        )
        if not cur:
            pay.pop(c, None)
            continue
        pay[c] = {
            "currency": cur,
            "current": _int(f"Current ANNUAL pay in {cur.upper()} (blank = never filled)",
                            pw.get("current")),
            "expected": _int(f"Expected ANNUAL pay in {cur.upper()} (blank = never filled)",
                             pw.get("expected")),
        }  # fmt: skip


def _sec_availability(p: dict[str, Any]) -> None:
    print("\n== Availability and sourcing ==")
    nd = p.get("notice_period_days")
    p["notice_period_days"] = _int(
        "Notice period in DAYS (0 = immediately; blank = never filled)", nd
    )
    p["earliest_start"] = _ask("Earliest start, as you want it worded (e.g. Immediately)",
                               p.get("earliest_start", ""))  # fmt: skip
    p["relocation_default"] = bool(
        _yn("Willing to relocate, for any country without its own answer?",
            p.get("relocation_default", True)) in (True, None)
    )  # fmt: skip
    p["how_heard"] = _ask(
        "'How did you hear about us?' answer (e.g. LinkedIn)", p.get("how_heard", "")
    )


def _sec_eeo(p: dict[str, Any]) -> None:
    print("\n== Voluntary self-identification (EEO) ==")
    print(
        "Type your answer exactly as you want it matched to the form's options, `decline` to pick"
    )
    print("the 'decline / prefer not to say' option, `-` to clear. Blank (nothing set) = the field")
    print("is left unanswered. Stored only here.")
    e = p.setdefault("eeo", {})
    labels = {"gender": "Gender", "hispanic_latino": "Hispanic/Latino", "race": "Race / ethnicity",
              "veteran": "Veteran status", "disability": "Disability status"}  # fmt: skip
    for key in EEO_KEYS:
        v = _ask(labels[key], e.get(key, ""))
        if v:
            e[key] = v
        else:
            e.pop(key, None)


def _sec_resumes(p: dict[str, Any]) -> None:
    print("\n== Approved resumes (PDF files you wrote; never edited by the agent) ==")
    rs = list(p.get("resumes") or [])
    print(f"  now: {', '.join(r['name'] for r in rs) or '(none)'}")
    for _ in range(6):
        name = _ask("Add a resume: short name (blank to finish)").lower()
        if not name:
            break
        path = _ask("  path to the PDF")
        kw = _ask("  keywords that pick it for a job (comma separated; blank = none)")
        make_default = (not rs) or _ask("  use as the default? (y/N)", "n").lower() == "y"
        try:
            rs = _add_resume(rs, name, path, kw, make_default)
        except ValueError as e:
            print(f"  not accepted: {_msg(e)}")
    p["resumes"] = rs


def _add_resume(
    rs: list[dict[str, Any]], name: str, path: str, keywords: str, default: bool
) -> list[dict[str, Any]]:
    f = Path(path).expanduser()
    if not f.is_file():
        raise ValueError(f"file not found: {f}")
    if f.suffix.lower() != ".pdf":
        raise ValueError("the resume must be a .pdf file")
    if f.stat().st_size > 10 * 1024 * 1024:
        raise ValueError("file is larger than 10 MB")
    new = ResumeVariant(
        name=name,
        path=str(f.resolve()),
        keywords=[k for k in keywords.split(",") if k.strip()],
        default=default,
    )
    if any(r["name"] == new.name for r in rs):
        raise ValueError(f"a resume named '{new.name}' already exists (remove it first)")
    out = [dict(r, default=False) if default else dict(r) for r in rs]
    out.append(new.model_dump())
    return out


# -- commands -----------------------------------------------------------------------------------


def _load(paths: Paths) -> Profile | None:
    try:
        return load_profile(paths)
    except ProfileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR) from e


def _skip_questions_cmd(paths: Paths, args: argparse.Namespace) -> int:
    """Questions that are never sent to the LLM: built-in list + yours (engine/skiplist.py)."""
    from .engine import matching, skiplist

    file = paths.skip_questions_file
    add, disable = skiplist.load_user(file)
    names = list(args.names or [])
    act = names[0] if names else "list"
    text = " ".join(names[1:]).strip()
    norm_add = {matching.normalize(x): x for x in add}
    norm_off = {matching.normalize(x): x for x in disable}
    builtin = {matching.normalize(x): x for x in skiplist.BUILTIN}
    if act == "list":
        rows = [[b, "built-in", "OFF" if matching.normalize(b) in norm_off else "on"]
                for b in skiplist.BUILTIN]  # fmt: skip
        rows += [[a, "yours", "on"] for a in sorted(add)]
        print(table(["question text", "from", "status"], rows, left=True))
        print(rule())
        print(
            "Optional questions that closely match are skipped for the AI silently (>= "
            f"{skiplist.SKIP_AUTO:.2f}); weaker matches and every required question ask you."
        )
        return EXIT_OK
    if act not in ("add", "remove") or not text:
        print("ERROR: use: agent profile skip-questions list | add TEXT | remove TEXT",
              file=sys.stderr)  # fmt: skip
        return EXIT_ERROR
    key = matching.normalize(text)
    if act == "add":
        if key in norm_off:  # switching a built-in back on
            disable = [d for d in disable if matching.normalize(d) != key]
            print(f"switched the built-in '{builtin.get(key, text)}' back on")
        elif key in builtin or key in norm_add:
            print(f"'{text}' is already in the list. Nothing was changed.")
            return EXIT_OK
        else:
            add.append(text)
            print(f"added '{text}': such questions are not sent to the AI")
    else:
        if key in norm_add:
            add = [a for a in add if matching.normalize(a) != key]
            print(f"removed '{norm_add[key]}'")
        elif key in builtin and key not in norm_off:
            disable.append(builtin[key])
            print(f"switched the built-in '{builtin[key]}' off (the AI may draft such questions)")
        else:
            near = ", ".join(sorted(norm_add.values())[:5]) or "none added by you"
            print(f"ERROR: '{text}' is not in the list (yours: {near}). Nothing was changed.",
                  file=sys.stderr)  # fmt: skip
            return EXIT_ERROR
    skiplist.save_user(file, add, disable)
    return EXIT_OK


def _simple_action(paths: Paths, act: str, args: argparse.Namespace) -> int | None:
    """Sub-commands that are not the guided wizard; None means "run the wizard"."""
    if act == "show":
        return _show(paths, args.reveal)
    if act == "check":
        return _check(paths)
    if act == "authorized":
        return _authorized_cmd(paths, args)
    if act == "resumes":
        return _resumes_cmd(paths, args)
    if act in ("employment", "education"):
        return _history_cmd(paths, act, args)
    if act == "skip-questions":
        return _skip_questions_cmd(paths, args)
    if act in ("projects", "resume-text", "questions"):
        from . import cli_ai  # late import: it pulls in the LLM client

        return cli_ai.run(paths, args)
    return None


def cmd_profile(args: argparse.Namespace) -> int:
    paths = get_paths()
    act = args.action
    done = _simple_action(paths, act, args)
    if done is not None:
        return done
    if not sys.stdin.isatty() and not args.force_input:
        print("agent profile asks questions: run it in a terminal.", file=sys.stderr)
        return EXIT_ERROR
    existing = _load(paths) or Profile()
    raw = existing.model_dump(mode="json")
    sections = SECTIONS if args.section == "all" else (args.section,)
    try:
        cfg_years = load_config(paths).filters.experience_years
    except ConfigError:
        cfg_years = None
    print(
        "Guided profile. Everything you type is saved ONLY on this Mac, in "
        f"{paths.profile_file}.\nEnter keeps a value, - clears it. Do not paste personal data "
        "into any chat.\n"
    )
    try:
        for s in sections:
            if s == "identity":
                _sec_identity(raw)
            elif s == "residence":
                _sec_residence(raw)
            elif s == "links":
                _sec_links(raw)
            elif s == "work":
                _sec_work(raw, cfg_years)
            elif s == "authorization":
                _sec_authorization(raw)
            elif s == "countries":
                _sec_countries(raw, _accepted_countries(paths))
            elif s == "availability":
                _sec_availability(raw)
            elif s == "eeo":
                _sec_eeo(raw)
            elif s == "resumes":
                _sec_resumes(raw)
        new = Profile.model_validate(raw)
    except _GiveUp as e:
        print(f"\nStopped at '{e}'. Nothing was saved.", file=sys.stderr)
        return EXIT_ERROR
    except ValidationError as e:
        print(f"\nERROR: {_msg(e)}\nNothing was saved. Run `agent profile` again.", file=sys.stderr)
        return EXIT_ERROR
    save_profile(paths, new)
    print(f"\nSaved {paths.profile_file} (private, mode 600).")
    print("NEXT: agent profile check    then    agent form coverage")
    return EXIT_OK


def _show(paths: Paths, reveal: bool) -> int:
    p = _load(paths)
    if p is None:
        print("No profile yet. Run: agent profile", file=sys.stderr)
        return EXIT_ERROR
    i = p.identity
    notset = "(not set)"

    def kv(k: str, v: str) -> None:
        print(f"  {k:<18} {v}")

    print(banner("YOUR PROFILE", "masked; add --reveal to show values on this screen"))
    print(section("IDENTITY AND LINKS"))
    kv("name", p.full_name or notset)
    kv("email", i.email if reveal else mask_email(i.email))
    kv("phone", i.phone if reveal else mask_phone(i.phone))
    kv("lives in", p.location_text or notset)
    for k, v in (("linkedin", p.links.linkedin), ("github", p.links.github),
                 ("portfolio", p.links.portfolio), ("website", p.links.website)):  # fmt: skip
        kv(k, v if reveal else ("set" if v else notset))
    print()
    print(section("WORK"))
    kv("current", f"{p.current_title or '-'} @ {p.current_company or '-'}")
    kv("experience", f"{p.years_total if p.years_total is not None else notset} years total")
    kv("skills", ", ".join(sorted(p.skill_years)) or "(none)")
    kv("notice", f"{p.notice_period_days if p.notice_period_days is not None else notset} days")
    kv("start", p.earliest_start or notset)
    kv("heard about", p.how_heard or notset)
    print()
    print(section("WORK AUTHORISATION"))
    if p.authorized_countries is None:
        kv("authorised", "(not set: such questions are asked)  agent profile authorized set ...")
    else:
        kv("authorised", ", ".join(p.authorized_countries) or "(no country)")
        kv("all others", "not authorised, sponsorship needed")
    kv("relocate (default)", "yes" if p.relocation_default else "no")
    for c, t in sorted(p.work_auth.items()):
        if t.willing_to_relocate is not None:
            kv(f"relocate {c}", "yes" if t.willing_to_relocate else "no")
    print()
    print(section("PAY (annual)"))
    for c, pay in sorted(p.pay.items()):
        cur = (
            f"{pay.current:,}"
            if (reveal and pay.current is not None)
            else ("set" if pay.current else "-")
        )
        exp = (
            f"{pay.expected:,}"
            if (reveal and pay.expected is not None)
            else ("set" if pay.expected else "-")
        )
        kv(c, f"{pay.currency}  current {cur}  expected {exp}")
    if not p.pay:
        print("  (none)")
    print()
    print(section("EEO ANSWERS"))
    kv("set for", ", ".join(sorted(p.eeo)) or "(none: fields left blank)")
    if reveal:
        for k, v in sorted(p.eeo.items()):
            kv(f"  {k}", v)
    print()
    print(section("RESUMES", len(p.resumes)))
    for r in p.resumes:
        ok = "ok" if Path(r.path).expanduser().is_file() else "FILE MISSING"
        d = " (default)" if r.default else ""
        print(
            f"  {r.name}{d}: {Path(r.path).name} [{ok}]  keywords: {', '.join(r.keywords) or '-'}"
        )
    if not p.resumes:
        print("  (none)")
    print(rule())
    print("PROFILE SHOWN. Check it:  agent profile check")
    return EXIT_OK


def check_profile(paths: Paths, p: Profile | None) -> tuple[list[str], list[str]]:
    """(missing essentials, warnings)."""
    missing: list[str] = []
    warn: list[str] = []
    if p is None:
        return ["no profile yet (run: agent profile)"], []
    i = p.identity
    for label, val in (("first name", i.first_name), ("last name", i.last_name),
                       ("email", i.email), ("phone", i.phone),
                       ("city", p.residence.city), ("country", p.residence.country)):  # fmt: skip
        if not val:
            missing.append(label)
    if not any(Path(r.path).expanduser().is_file() for r in p.resumes):
        missing.append("a resume PDF that exists (agent profile resumes add ...)")
    if p.authorized_countries is None:
        warn.append("countries where you may work without sponsorship (agent profile authorized)")
    for c in _accepted_countries(paths):
        if c not in p.pay or p.pay[c].expected is None:
            warn.append(f"expected pay for {c}")
    if p.years_total is None:
        warn.append("total years of experience")
    if p.notice_period_days is None:
        warn.append("notice period")
    for r in p.resumes:
        if not Path(r.path).expanduser().is_file():
            warn.append(f"resume '{r.name}': file not found")
    return missing, warn


def _check(paths: Paths) -> int:
    p = _load(paths)
    missing, warn = check_profile(paths, p)
    print(banner("PROFILE CHECK"))
    for m in missing:
        print(f"MISSING: {m}")
    for w in warn:
        print(f"  not set (such questions will be asked, never guessed): {w}")
    print(rule())
    if missing:
        print("PROFILE INCOMPLETE")
        return EXIT_ERROR
    print("PROFILE OK" + (f" ({len(warn)} optional item(s) not set)" if warn else ""))
    return EXIT_OK


def _resumes_cmd(paths: Paths, args: argparse.Namespace) -> int:
    p = _load(paths) or Profile()
    raw = p.model_dump(mode="json")
    names = args.names
    sub = names[0] if names else "list"
    rs = list(raw["resumes"])
    if sub == "list":
        if rs:
            print(
                table(
                    ["name", "default", "file", "keywords", "path"],
                    [
                        [
                            r["name"],
                            "yes" if r["default"] else "",
                            "ok" if Path(r["path"]).expanduser().is_file() else "MISSING",
                            ", ".join(r["keywords"]) or "-",
                            r["path"],
                        ]
                        for r in rs
                    ],
                    left=True,
                )
            )
        if not rs:
            print(
                "  (no resumes) add one: agent profile resumes add NAME /path/file.pdf --keywords a,b"
            )
        return EXIT_OK
    try:
        if sub == "add":
            if len(names) != 3:
                raise ValueError(
                    "usage: agent profile resumes add NAME PATH [--keywords a,b] [--default]"
                )
            rs = _add_resume(
                rs, names[1].lower(), names[2], args.keywords or "", args.default or not rs
            )
        elif sub == "remove":
            if len(names) != 2:
                raise ValueError("usage: agent profile resumes remove NAME")
            if names[1].lower() not in {r["name"] for r in rs}:
                close = ", ".join(r["name"] for r in rs) or "none"
                raise ValueError(
                    f"no resume named '{names[1]}' (yours: {close}). Nothing was changed."
                )
            rs = [r for r in rs if r["name"] != names[1].lower()]
            if rs and not any(r["default"] for r in rs):
                rs[0]["default"] = True
        else:
            raise ValueError("use: agent profile resumes list|add|remove")
        raw["resumes"] = rs
        save_profile(paths, Profile.model_validate(raw))
    except (ValueError, ValidationError) as e:
        print(f"ERROR: {_msg(e)}", file=sys.stderr)
        return EXIT_ERROR
    print("OK. Your resumes:")
    return _resumes_cmd(paths, argparse.Namespace(names=["list"], keywords=None, default=False))


def _history_cmd(paths: Paths, kind: str, args: argparse.Namespace) -> int:
    """`agent profile employment|education` : list, or guided add (kept simple; used by later ATSs)."""
    p = _load(paths) or Profile()
    items = p.employment if kind == "employment" else p.education
    if not sys.stdin.isatty() and not args.force_input:
        if not items:
            print(f"  (no {kind} saved yet)")
        elif kind == "employment":
            print(
                table(
                    ["company", "title", "start", "end"],
                    [
                        [x.company, x.title, x.start, x.end or "present"]  # type: ignore[union-attr]
                        for x in items
                    ],
                    left=True,
                )
            )
        else:
            print(
                table(
                    ["school", "degree", "field", "end year"],
                    [
                        [x.school, x.degree, x.field, str(x.end_year or "")]  # type: ignore[union-attr]
                        for x in items
                    ],
                    left=True,
                )
            )
        return EXIT_OK
    try:
        if kind == "employment":
            c = _ask_valid("Company (blank to stop)", "", lambda v: None)
            if not c:
                return EXIT_OK
            rec = Employment(company=c, title=_ask("Title"), start=_ask("Start (e.g. 2021-03)"),
                             end=_ask("End (blank = present)"))  # fmt: skip
            p.employment.append(rec)
        else:
            sch = _ask_valid("School (blank to stop)", "", lambda v: None)
            if not sch:
                return EXIT_OK
            ey = _int("End year", None)
            p.education.append(Education(school=sch, degree=_ask("Degree"), field=_ask("Field"),
                                         end_year=ey))  # fmt: skip
        save_profile(paths, Profile.model_validate(p.model_dump()))
    except (_GiveUp, ValidationError) as e:
        print(f"Nothing saved: {_msg(e)}", file=sys.stderr)
        return EXIT_ERROR
    print("Saved.")
    return EXIT_OK


# -- answers ------------------------------------------------------------------------------------


def _yesno(v: Any) -> str:
    return "yes" if v else "no"


def _answer_card(key: str, entry: dict[str, Any]) -> str:
    """One saved answer as a readable block: facts first, then the answer text wrapped."""
    fields = [
        ("question", str(entry.get("label") or "(no question stored)")),
        ("verified", _yesno(entry.get("verified"))),
        ("source", str(entry.get("source") or "-")),
        ("last confirmed", str(entry.get("last_confirmed") or "-")),
    ]
    return card(key, fields, str(entry.get("value", "")))


def cmd_answers(args: argparse.Namespace) -> int:
    paths = get_paths()
    try:
        bank = AnswerBank.load(paths)
    except ProfileError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return EXIT_ERROR
    act = args.action
    if act == "show":
        if args.intents:
            print(
                table(
                    ["intent", "sensitivity", "meaning"],
                    [[k, it.sensitivity, it.doc] for k, it in sorted(INTENTS.items())],
                    left=True,
                )
            )
            return EXIT_OK
        if args.key:  # agent answers show KEY: the whole saved answer
            entry = bank.get(args.key)
            if entry is None:
                print(f"ERROR: '{args.key}' is not saved. See: agent answers show",
                      file=sys.stderr)  # fmt: skip
                return EXIT_ERROR
            print(_answer_card(args.key, entry))
            return EXIT_OK
        print(banner("SAVED ANSWERS", "reused on forms; full text: agent answers show KEY"))
        if not bank.entries:
            print("ANSWERS: none saved yet (they are added by: agent review --answer ID)")
            return EXIT_OK
        if args.full:
            for k, entry in sorted(bank.entries.items()):
                print()
                print(_answer_card(k, entry))
            print(rule())
            print(f"{len(bank.entries)} saved answer(s)")
            return EXIT_OK
        rows = [
            [k, clip(str(e.get("label") or "(no question stored)"), 44),
             clip(" ".join(str(e.get("value", "")).split()), 30), _yesno(e.get("verified")),
             str(e.get("source") or "-"), str(e.get("last_confirmed") or "-")]
            for k, e in sorted(bank.entries.items())
        ]  # fmt: skip
        print(
            table(
                ["key", "question", "answer (start)", "verified", "source", "confirmed"],
                rows,
                left=True,
            )
        )
        print(rule())
        print(f"{len(rows)} saved answer(s).  Whole answers: agent answers show --full "
              "(or show KEY)")  # fmt: skip
        return EXIT_OK
    if not args.key and not (act == "set" and args.question):
        print(
            f"usage: agent answers {act} KEY [VALUE]   |   set --question TEXT --value V",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if act == "remove":
        try:
            bank.remove(args.key)
        except KeyError as e:
            near = ", ".join(sorted(bank.entries)[:5]) or "none saved"
            print(f"ERROR: {e.args[0]} (yours: {near}). Nothing was changed.", file=sys.stderr)
            return EXIT_ERROR
        bank.save()
        print(f"removed {args.key}")
        return EXIT_OK
    key = args.key
    if args.question:
        from .profile.store import question_key

        label, key = args.question, question_key(args.question)
    else:
        label = ""
        if not is_known(key) and not key.startswith("q:"):
            print(f"ERROR: '{key}' is not a known intent. See: agent answers show --intents "
                  "(or use --question \"exact question text\")", file=sys.stderr)  # fmt: skip
            return EXIT_ERROR
    given = args.value_opt if args.value_opt is not None else args.value
    try:
        if getattr(args, "file", None):
            given = prompts.read_file_answer(args.file)
        value = given if given is not None else prompts.check_length(prompts.read_multiline())
    except prompts.AnswerInputError as e:
        print(f"ERROR: {e}. Nothing was changed.", file=sys.stderr)
        return EXIT_ERROR
    try:
        bank.set(key, value, label=label, source="manual")
    except (KeyError, ValueError) as e:
        print(f"ERROR: {_msg(e)} Nothing was changed.", file=sys.stderr)
        return EXIT_ERROR
    bank.save()
    print(f"captured: {prompts.describe(value)}")
    print(f"saved {key} (verified, source=manual)")
    return EXIT_OK


def add_parsers(sub: Any) -> None:
    pr = sub.add_parser("profile", help="guided personal profile (typed locally, never in chat)")
    pr.add_argument("action", nargs="?", default="edit",
                    choices=["edit", "show", "check", "authorized", "resumes", "employment", "education",
                             "projects", "resume-text", "questions", "skip-questions"])  # fmt: skip
    pr.add_argument(
        "names",
        nargs="*",
        help="resumes: list | add NAME PATH | remove NAME;  authorized: list | set A, B | add A | remove A | none;  projects: list | add | remove NAME;  skip-questions: list | add TEXT | remove TEXT;  resume-text: import PATH | show | remove",
    )
    pr.add_argument("--count", type=int, default=12, help="questions: how many to suggest")
    pr.add_argument("--section", choices=[*SECTIONS, "all"], default="all")
    pr.add_argument("--reveal", action="store_true", help="show: print values unmasked")
    pr.add_argument("--keywords", help="resumes add: keywords that pick this resume")
    pr.add_argument("--default", action="store_true", help="resumes add: make it the default")
    pr.add_argument("--force-input", action="store_true", help=argparse.SUPPRESS)
    pr.set_defaults(fn=cmd_profile)

    an = sub.add_parser("answers", help="your saved answers (show | set | remove)")
    an.add_argument("action", choices=["show", "set", "remove"], nargs="?", default="show")
    an.add_argument("key", nargs="?", help="intent key (see: show --intents) or q:... key")
    an.add_argument("value", nargs="?")
    an.add_argument("--full", action="store_true", help="show: print each saved answer's text")
    an.add_argument("--intents", action="store_true", help="show: list the known intent keys")
    an.add_argument("--question", help="set: store an answer for this exact question text")
    an.add_argument("--file", help="set: read the answer from a text file (long answers)")
    an.add_argument("--value", dest="value_opt", help="set: the answer (use with --question)")
    an.set_defaults(fn=cmd_answers)
