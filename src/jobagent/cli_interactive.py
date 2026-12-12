"""Terminal conversations during `agent form fill`: --ask (answer unknown fields) and --learn
(remember what you typed in the browser). Everything typed here stays on your machine: answers go
to the form, and to `answers.yaml` only if you say so. Selection rules live in engine/learn.py.
"""

from __future__ import annotations

import re
import sys
from typing import Any

from . import prompts
from .browser.form_values import changed_dropdowns, dropdown_fingerprint, read_values
from .engine.learn import Item, already_known, askable, learn_candidates
from .engine.options import match_text, norm
from .engine.ufe import Analysis, FieldResult
from .profile.store import AnswerBank, ProfileError


def _yes(prompt: str, default: bool) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    raw = prompts.read_single_line(f"{prompt} {hint} ").lower()
    return default if not raw else raw.startswith("y")


def _read_answer(item: Item) -> str:
    """One answer for one question: pick from the options, a line, or several paragraphs."""
    if item.options:
        shown = " | ".join(item.options[:12]) + (" | ..." if len(item.options) > 12 else "")
        print(f"      options: {shown}")
        raw = prompts.read_single_line("      your answer (Enter skips): ")
        if not raw:
            return ""
        hit = match_text(raw, item.options)
        if hit is None:
            print("      not one of the options: skipped (use the browser or 'agent review')")
            return ""
        return hit
    if item.field.type == "textarea":
        print("      type or paste; finish with a line containing only '.' (Enter then '.' skips)")
        return prompts.check_length(prompts.read_multiline(prompt=False))
    raw = prompts.read_single_line("      your answer (Enter or '.' skips): ")
    return "" if raw.strip() == prompts.END_MARK else raw


_PAY_INTENTS = {"compensation.expected": "expected", "compensation.current": "current"}
_AMOUNT = re.compile(r"^\s*([$£€₹])?\s*(\d[\d,._ ]*)\s*([A-Za-z$£€₹]+)?\s*$")
_CUR_WORDS = {
    "$": "USD", "usd": "USD", "dollar": "USD", "dollars": "USD", "£": "GBP", "gbp": "GBP",
    "pound": "GBP", "pounds": "GBP", "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR",
    "₹": "INR", "inr": "INR", "rupee": "INR", "rupees": "INR",
}  # fmt: skip


def parse_amount(value: str) -> tuple[int, str] | None:
    """'90000 Pounds' -> (90000, 'GBP'); '$150,000' -> (150000, 'USD'); '5200000' -> (.., '')."""
    m = _AMOUNT.match(value)
    if not m:
        return None
    word = (m.group(3) or m.group(1) or "").lower()
    cur = _CUR_WORDS.get(word) or (word.upper() if len(word) == 3 else "")
    return int(re.sub(r"\D", "", m.group(2).split(".")[0])), cur


def _save_pay(item: Item, value: str) -> bool:
    """Store a typed salary in profile.yaml pay[country] (amount + ISO currency)."""
    from .engine.locations import canonical_country
    from .paths import get_paths
    from .profile.models import CURRENCIES, Pay, Profile
    from .profile.store import load_profile, save_profile

    parsed = parse_amount(value)
    if not parsed:
        print("      not saved: type the figure as a number plus currency, e.g. 5200000 INR")
        return False
    amount, typed_cur = parsed
    country = canonical_country(
        prompts.read_single_line(
            "      which country is this figure for? (e.g. India; Enter = do not save): "
        )
    )
    if not country:
        print("      not saved to your profile (no valid country): used for this form only")
        return False
    paths = get_paths()
    profile = load_profile(paths) or Profile()
    cur = (typed_cur or (profile.pay[country].currency if country in profile.pay else "")).upper()
    if cur not in CURRENCIES:
        cur = prompts.read_single_line("      currency code (e.g. INR, EUR, GBP): ").upper()
    if cur not in CURRENCIES:
        print("      not saved: unknown currency")
        return False
    field = _PAY_INTENTS[item.intent or ""]
    pay = profile.pay.get(country) or Pay(currency=cur)
    if pay.currency != cur:
        print(f"      not saved: {country} already uses {pay.currency}; edit with agent profile")
        return False
    setattr(pay, field, amount)
    profile.pay[country] = pay
    save_profile(paths, profile)
    print(f"      saved to your profile: {field} pay for {country} ({cur}); reused for jobs there")
    return True


_PROFILE_TEXT = {"contact.preferred_first_name": ("preferred first name", "preferred_first_name")}


def _save_profile_text(item: Item, value: str) -> bool:
    """Store a simple typed profile value (preferred first name) so every later form gets it."""
    from .paths import get_paths
    from .profile.models import Profile
    from .profile.store import load_profile, save_profile

    what, attr = _PROFILE_TEXT[item.intent or ""]
    value = value.strip()
    if not value or len(value) > 60:
        print(f"      not saved: {what} must be 1-60 characters")
        return False
    paths = get_paths()
    profile = load_profile(paths) or Profile()
    setattr(profile.identity, attr, value)
    try:
        save_profile(paths, profile)
    except (ValueError, ProfileError) as e:
        print(f"      not saved: {e}")
        return False
    print(f"      saved to your profile as your {what}: filled on every later form")
    return True


def _remember(bank: AnswerBank, item: Item, value: str, source: str = "terminal") -> bool:
    """Save to the answer bank when allowed; returns True if saved."""
    if item.bank_key is None:
        if item.intent in _PAY_INTENTS:
            return _save_pay(item, value)
        if item.intent in _PROFILE_TEXT:
            return _save_profile_text(item, value)
        print("      (this belongs in your profile: used for this form only; "
              "save it with: agent profile)")  # fmt: skip
        return False
    try:
        bank.set(item.bank_key, value, label=item.label, source=source)
        bank.save()
    except (KeyError, ValueError, ProfileError) as e:
        print(f"      not saved: {e}")
        return False
    print("      saved: it will be reused for the same or very similar questions")
    return True


def _review_draft(item: Item, draft: Any) -> tuple[str, str]:
    """Show an AI draft; returns (answer, source). ('' , '') = skipped."""
    print(
        f"      AI draft ({draft.confidence} confidence; based on: {', '.join(draft.grounded_in)}):"
    )
    for ln in draft.answer.splitlines() or [""]:
        print(f"        | {ln}")
    raw = prompts.read_single_line(
        "      [Enter] use it   [e] edit / type your own   [s] skip: "
    ).lower()
    if raw in ("s", "skip"):
        return "", ""
    if raw.startswith("e"):
        v = _read_answer(item)
        return v, "terminal"
    return draft.answer, "llm-approved"


def _pay_choice(item: Item, pay_hints: dict[str, str]) -> str:
    """Offer the pay already saved in your profile for one of the job's countries."""
    if item.intent != "compensation.expected" or not pay_hints:
        return ""
    if len(pay_hints) == 1:
        ((country, fig),) = pay_hints.items()
        ok = _yes(f"      use your saved expected pay for {country} ({fig})?", True)
        return fig if ok else ""
    print("      saved expected pay: " + "; ".join(f"{c} {f}" for c, f in pay_hints.items()))
    pick = prompts.read_single_line("      type a country from the list to use its figure "
                                    "(Enter = type another): ")  # fmt: skip
    for c, f in pay_hints.items():
        if pick and c.lower().startswith(pick.lower()):
            return f
    return ""


def ask_in_terminal(
    a: Analysis, results: list[FieldResult], bank: AnswerBank,
    drafts: dict[str, Any] | None = None, pay_hints: dict[str, str] | None = None,
) -> dict[str, str]:  # fmt: skip
    """Ask each empty/unknown field. Returns {normalised question: answer} for THIS form.

    `drafts` ({normalised question: Draft}) are AI suggestions you accept, edit or skip.
    """
    drafts = drafts or {}
    items = askable(a, results)
    if not items:
        print("\n  Nothing to ask: every field is filled or needs the browser.")
        return {}
    if not sys.stdin.isatty():
        print("\n  --ask needs an interactive terminal: skipped.")
        return {}
    print(f"\n  {len(items)} field(s) are empty. Answer now, or press Enter to skip a question.")
    typed: dict[str, str] = {}
    for n, item in enumerate(items, 1):
        req = "required" if item.required else "optional"
        print(f"\n  [{n}/{len(items)}] {item.label[:90]}   ({req}, {item.field.type})")
        print(f"      why asked: {item.reason[:100]}")
        source = "terminal"
        picked = _pay_choice(item, pay_hints or {})
        if picked:
            typed[norm(item.label)] = picked
            print(f"      using {picked} (from your profile)")
            continue
        try:
            draft = drafts.get(norm(item.label))
            if draft is not None and item.bank_key is not None:
                value, source = _review_draft(item, draft)
            else:
                value = _read_answer(item)
        except prompts.AnswerInputError as e:
            print(f"      {e}: skipped")
            continue
        if not value:
            continue
        print(f"      captured: {prompts.describe(value)}")
        typed[norm(item.label)] = value
        if item.bank_key is None:
            if item.intent in _PAY_INTENTS and _yes("      save this to your profile pay?", True):
                _remember(bank, item, value)
            elif item.intent in _PROFILE_TEXT:
                if _yes("      save this to your profile (used on every later form)?", True):
                    _remember(bank, item, value)
            elif item.intent not in _PAY_INTENTS:
                _remember(bank, item, value)  # prints the "profile" hint
        elif _yes("      remember for similar questions?", item.save_default):
            _remember(bank, item, value, source)
        elif item.bank_key is not None:
            print("      used for this form only")
    return typed


def _readable(fresh: list[Any]) -> list[Any]:
    """EVERY field is read (v0.9.0, D-40 amended): the ones the agent filled, the ones you typed
    and the empty ones alike. File uploads and checkbox groups have no readable text value."""
    return [f for f in fresh if f.type not in {"file", "checkbox", "checkbox-group"}]


def _agent_filled(results: list[FieldResult]) -> set[str]:
    return {norm(r.label) for r in results if r.status in {"verified", "unverified", "mismatch"}}


def _offer_updates(
    fresh: list[Any], values: dict[int, str], results: list[FieldResult], bank: AnswerBank
) -> int:
    keys = {
        norm(r.label): r.source.removeprefix("answer_bank:")
        for r in results
        if r.source.startswith("answer_bank:") and r.status in {"verified", "unverified"}
    }
    done = 0
    for f in fresh:
        key = keys.get(norm(f.label), "")
        entry = bank.get(key) if key and not key.startswith(("profile:", "skill")) else None
        if f.is_choice or f.popup:  # a dropdown shows the chosen option, not the saved sentence
            continue
        new = values.get(f.ord, "")
        if entry is None or not new or already_known(str(entry.get("value", "")), new):
            continue
        print(f"\n  You changed your saved answer to: {f.label[:90]}")
        print(f"      saved:  {prompts.describe(str(entry.get('value', '')))}")
        print(f"      now:    {prompts.describe(new)}")
        if _yes("      replace the saved answer with the new text?", True):
            try:
                bank.set(key, new, label=f.label, source="terminal")
                bank.save()
                done += 1
                print("      saved: reused for the same or very similar questions")
            except (KeyError, ValueError, ProfileError) as e:
                print(f"      not saved: {e}")
    return done


def learn_from_browser(
    target: Any, a: Analysis, results: list[FieldResult], bank: AnswerBank
) -> int:
    """After you filled fields by hand: read them back and offer to remember each one."""
    from .browser.form_extract import extract
    from .engine.fields import fields_from_data
    from .engine.ufe import _drop_companions

    if not sys.stdin.isatty():
        print("\n  --learn needs an interactive terminal: skipped.")
        return 0
    print("\n  Now fill the remaining fields yourself in Chrome. Nothing is read until you")
    print("  press Enter here; the agent never submits.")
    prompts.read_single_line("  >> Press Enter when you are done in the browser... ")
    try:
        fresh = _drop_companions(fields_from_data(extract(target)))  # the form as it is NOW
    except Exception as e:  # noqa: BLE001 - the page may have navigated away
        print(f"  Could not read the form again ({type(e).__name__}): nothing learned.")
        return 0
    readable = _readable(fresh)
    before = dropdown_fingerprint(target)
    values = read_values(target, readable)
    for name, was, now in changed_dropdowns(before, dropdown_fingerprint(target)):
        print(
            f"  WARNING: reading changed the dropdown '{name[:50]}' ({was or '(empty)'} -> "
            f"{now or '(empty)'}). Please check it in Chrome and tell me which form this was."
        )
    mine = _agent_filled(results)
    typed_by_you = sum(1 for f in readable if values.get(f.ord) and norm(f.label) not in mine)
    print(
        f"  read {len(readable)} field(s): {sum(1 for f in readable if norm(f.label) in mine)} "
        f"filled by the agent, {typed_by_you} typed by you, "
        f"{sum(1 for f in readable if not values.get(f.ord))} empty."
    )
    updated = _offer_updates(fresh, values, results, bank)
    found = learn_candidates(fresh, values, results)
    if not found and updated:
        print(f"\n  updated {updated} saved answer(s).")
        return updated
    if not found:
        print(
            f"  Nothing new to learn (looked at {len(fresh)} fields; none had a hand-typed answer)."
        )
        return 0
    saved = 0
    for item, value in found:
        existing = bank.find_by_label(item.label)
        if existing and already_known(str(existing[1].get("value", "")), value):
            continue
        print(f"\n  I read your answer to: {item.label[:90]}")
        print(f"      {prompts.describe(value)}")
        if item.bank_key is None:
            if item.intent in _PAY_INTENTS and _yes("      save this to your profile pay?", True):
                saved += int(_remember(bank, item, value))
            elif item.intent in _PROFILE_TEXT and _yes(
                "      save this to your profile (used on every later form)?", True
            ):
                saved += int(_remember(bank, item, value))
            else:
                print("      (profile item: save it with agent profile, not here)")
            continue
        if _yes("      remember for similar questions?", item.save_default):
            saved += int(_remember(bank, item, value))
    print(f"\n  learned {saved} answer(s).")
    return saved
