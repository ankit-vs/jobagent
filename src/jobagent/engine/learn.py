"""Which form fields to ask you about, and which hand-typed answers to offer to remember.

Pure selection logic (no terminal, no browser): `cli_interactive.py` does the prompting and
`browser/form_values.py` reads the values. Rules that never bend: legal/consent/signature/
background questions are never asked or learned; file uploads are never asked; profile-only items
(contact data, EEO, work authorisation, pay) are used for this form only and point to
`agent profile` instead of the answer bank.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..profile.store import question_key
from .executor import ASKED, FAILED, MISMATCH, SKIPPED, UNVERIFIED, VERIFIED, FieldResult
from .fields import Field
from .intents import NEVER_AUTO, bank_ok, sensitivity_of
from .options import norm, real_options
from .rules import match_field
from .ufe import Analysis

_COUNTRY_SCOPED = ("more than one country", "country-specific")


@dataclass
class Item:
    field: Field
    reason: str
    required: bool
    intent: str | None
    options: list[str]
    bank_key: str | None  # where a remembered answer is stored (None = profile-only item)
    save_default: bool  # default of "save for similar questions?"

    @property
    def label(self) -> str:
        return self.field.label


def _item(f: Field, intent: str | None, reason: str) -> Item | None:
    if f.type in {"file", "checkbox", "checkbox-group"} or not f.label.strip():
        return None
    if sensitivity_of(intent) in NEVER_AUTO:
        return None
    if intent and not bank_ok(intent):
        key = None  # profile-only: typed for this form, saved with `agent profile`
    elif intent and bank_ok(intent):
        key = intent
    else:
        key = question_key(f.label)
    scoped = any(t in reason for t in _COUNTRY_SCOPED)
    return Item(f, reason, f.required, intent, real_options(f.options), key,
                save_default=bool(key) and not scoped)  # fmt: skip


def askable(a: Analysis, results: list[FieldResult]) -> list[Item]:
    """Fields the agent left empty because it had no verified answer (required ones first)."""
    by_id = {f.fid: f for f in a.fields}
    items: list[Item] = []
    for r in results:
        if r.status not in {ASKED, SKIPPED, FAILED}:
            continue
        it = _item(by_id[r.fid], r.intent, r.detail)
        if it:
            items.append(it)
    return sorted(items, key=lambda i: (not i.required, i.field.ord))


def learn_candidates(
    fresh: list[Field], values: dict[int, str], results: list[FieldResult]
) -> list[tuple[Item, str]]:
    """Fields with a value that the agent did NOT fill itself (so you typed them).

    `fresh` comes from a new extraction of the live page (controls are identified by their
    question text, because positions change while a form is being filled)."""
    mine = {norm(r.label) for r in results if r.status in {VERIFIED, UNVERIFIED, MISMATCH}}
    out: list[tuple[Item, str]] = []
    for f in fresh:
        value = values.get(f.ord, "")
        if not value or norm(f.label) in mine:
            continue
        m = match_field(f)
        it = _item(f, m.intent if m else None, "typed by you in the browser")
        if it:
            out.append((it, value))
    return out


def merge_results(
    old: list[FieldResult], new: list[FieldResult], fields: list[Field]
) -> list[FieldResult]:
    """Second-pass results replace the first-pass ones for the same QUESTION (by its text).

    The form can change between passes (a resume upload re-renders it), so ids and positions
    of the second pass are mapped back onto the first pass's fields."""
    by_label = {norm(f.label): f for f in fields if f.label}
    fresh: dict[str, FieldResult] = {}
    for r in new:
        f = by_label.get(norm(r.label))
        if f is not None:
            fresh[norm(r.label)] = replace(r, fid=f.fid, ord=f.ord)
    return [fresh.get(norm(r.label), r) for r in old]


def already_known(bank_value: str | None, value: str) -> bool:
    return bank_value is not None and norm(bank_value) == norm(value)
