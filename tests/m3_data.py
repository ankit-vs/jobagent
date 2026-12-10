"""Shared SYNTHETIC data for the M3 tests (no real personal data anywhere)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jobagent.profile.models import Profile
from jobagent.profile.store import AnswerBank


def profile_dict(tmp: Path) -> dict[str, Any]:
    (tmp / "main.pdf").write_bytes(b"%PDF-1.4 main")
    (tmp / "ml.pdf").write_bytes(b"%PDF-1.4 ml")
    return {
        "identity": {
            "first_name": "Test",
            "last_name": "Person",
            "email": "test.person@example.com",
            "phone": "+91 98765 43210",
        },
        "residence": {"city": "Bengaluru", "region": "Karnataka", "country": "India"},
        "links": {"linkedin": "https://www.linkedin.com/in/test-person"},
        "current_company": "Acme Labs",
        "current_title": "Senior AI Engineer",
        "years_total": 8.2,
        "skill_years": {"python": 7, "langchain": 2},
        "authorized_countries": ["India"],
        "work_auth": {
            "India": {"authorized": True, "needs_sponsorship": False, "willing_to_relocate": True},
            "Germany": {
                "authorized": False,
                "needs_sponsorship": True,
                "willing_to_relocate": True,
            },
        },
        "pay": {
            "India": {"currency": "INR", "current": 3000000, "expected": 4000000},
            "Germany": {"currency": "EUR", "current": None, "expected": 90000},
            "United Kingdom": {"currency": "GBP", "current": None, "expected": 60000},
        },
        "notice_period_days": 30,
        "earliest_start": "Immediately",
        "how_heard": "LinkedIn",
        "eeo": {"gender": "decline", "veteran": "decline"},
        "resumes": [
            {"name": "main", "path": str(tmp / "main.pdf"), "default": True},
            {"name": "ml", "path": str(tmp / "ml.pdf"), "keywords": ["machine learning", "mlops"]},
        ],
    }


def make_profile(tmp: Path) -> Profile:
    return Profile.model_validate(profile_dict(tmp))


def empty_bank(tmp: Path) -> AnswerBank:
    return AnswerBank(tmp / "answers.yaml")


def control(ord_: int, type_: str, label: str, **kw: Any) -> dict[str, Any]:
    d: dict[str, Any] = {"ord": ord_, "type": type_, "label": label, "visible": True}
    d.update(kw)
    return d


def snapshot(*controls: dict[str, Any], **kw: Any) -> dict[str, Any]:
    """Same shape as `agent snapshot form` JSON."""
    return {"controls": list(controls), "buttons": ["Submit application"], "body_hint": "", **kw}


def basic_form() -> dict[str, Any]:
    return snapshot(
        control(0, "text", "First Name", required=True),
        control(1, "text", "Last Name", required=True),
        control(2, "email", "Email", required=True),
        control(3, "tel", "Phone", required=True),
        control(4, "file", "Resume/CV", required=True),
        control(5, "text", "LinkedIn Profile"),
        control(6, "text", "How many years of Python experience do you have?", required=True),
        control(7, "select", "Are you legally authorized to work in India?", required=True,
                options=["Select...", "Yes", "No"]),
        control(8, "select", "Will you now or in the future require sponsorship?", required=True,
                options=["Select...", "Yes", "No"]),
        control(9, "textarea", "Why do you want to work at Acme?", required=True),
        control(10, "select", "Gender", options=["Select...", "Male", "Female",
                "Decline To Self Identify"]),
        control(11, "checkbox", "I agree to the privacy policy", required=True),
    )  # fmt: skip
