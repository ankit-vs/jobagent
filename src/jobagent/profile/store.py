"""Reading and writing profile.yaml / answers.yaml (local, mode 0600, atomic writes)."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from ..engine.intents import NEVER_AUTO, bank_ok, is_known, sensitivity_of
from ..paths import Paths
from .models import Profile


class ProfileError(Exception):
    pass


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)
    try:
        path.chmod(0o600)
    except OSError:
        pass


_HEADER = (
    "# Your personal profile. LOCAL ONLY: never share this file, never commit it.\n"
    "# Edit with: agent profile   (guided)   or by hand. Unknown keys are rejected on load.\n"
)


def load_profile(paths: Paths) -> Profile | None:
    """None if the file does not exist; ProfileError (with the reason) if it is invalid."""
    if not paths.profile_file.exists():
        return None
    try:
        raw = yaml.safe_load(paths.profile_file.read_text(encoding="utf-8")) or {}
        return Profile.model_validate(raw)
    except (yaml.YAMLError, ValidationError) as e:
        raise ProfileError(f"{paths.profile_file.name} is invalid: {_first_line(e)}") from e


def _first_line(e: Exception) -> str:
    return " ".join(str(e).split())[:300]


def save_profile(paths: Paths, profile: Profile) -> None:
    """Validate (round-trip) and write. A backup of the previous file is kept as .bak."""
    data = Profile.model_validate(profile.model_dump()).model_dump(mode="json")
    if paths.profile_file.exists():
        _atomic_write(
            paths.profile_file.with_suffix(".yaml.bak"),
            paths.profile_file.read_text(encoding="utf-8"),
        )
    _atomic_write(
        paths.profile_file,
        _HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
    )


def mask_email(v: str) -> str:
    if "@" not in v:
        return "(not set)" if not v else "***"
    name, host = v.split("@", 1)
    return f"{name[:1]}***@{host}"


def mask_phone(v: str) -> str:
    return "(not set)" if not v else f"{v[:3]}******{v[-2:]}" if len(v) > 6 else "***"


# -- answer bank -------------------------------------------------------------------------------

_QKEY = re.compile(r"^q:[0-9a-f]{10}$")


def label_key(label: str) -> str:
    """Normalised question text used to match a question seen again on another form."""
    s = re.sub(r"[^a-z0-9 ]+", " ", (label or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def question_key(label: str) -> str:
    return "q:" + hashlib.sha256(label_key(label).encode()).hexdigest()[:10]


class AnswerBank:
    """answers.yaml: intent -> answer, plus verbatim questions the user answered once.

    Every entry carries verified/source/last_confirmed (spec 6.4). Entries are written only
    from the user's own typing (`agent profile`, `agent review --answer`, `agent answers set`).
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: dict[str, dict[str, Any]] = {}
        if path.exists():
            try:
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except yaml.YAMLError as e:
                raise ProfileError(f"{path.name} is invalid YAML: {_first_line(e)}") from e
            self.entries = dict(raw.get("answers") or {})
            for k, v in self.entries.items():
                if not isinstance(v, dict) or "value" not in v:
                    raise ProfileError(f"{path.name}: entry '{k}' needs a 'value'")

    @classmethod
    def load(cls, paths: Paths) -> AnswerBank:
        return cls(paths.answers_file)

    def save(self) -> None:
        text = (
            "# Your reusable answers. LOCAL ONLY. Each entry: value, verified, source, "
            "last_confirmed.\n# Manage with: agent answers show|set|remove, agent review --answer\n"
            + yaml.safe_dump({"answers": self.entries}, sort_keys=True, allow_unicode=True)
        )
        _atomic_write(self.path, text)

    def validate_key(self, key: str) -> str | None:
        """None if `key` may hold an answer, else the reason."""
        if _QKEY.match(key):
            return None
        if not is_known(key):
            return f"'{key}' is not a known intent (see: agent answers show --intents)"
        if sensitivity_of(key) in NEVER_AUTO:
            return f"'{key}' is a legal/consent/signature item: only you answer it, on the form"
        if not bank_ok(key):
            return f"'{key}' is answered in your profile (run: agent profile), not in answers"
        return None

    def set(
        self,
        key: str,
        value: str,
        *,
        label: str = "",
        source: str = "manual",
        verified: bool = True,
    ) -> None:
        bad = self.validate_key(key)
        if bad:
            raise KeyError(bad)
        if not str(value).strip():
            raise ValueError("an empty answer is not saved")
        self.entries[key] = {
            "value": str(value).strip(),
            "verified": verified,
            "source": source,
            "last_confirmed": date.today().isoformat(),
            **({"label": label.strip()[:200]} if label else {}),
        }

    def remove(self, key: str) -> None:
        if key not in self.entries:
            raise KeyError(f"'{key}' is not in your answers")
        del self.entries[key]

    def get(self, key: str) -> dict[str, Any] | None:
        return self.entries.get(key)

    def find_by_label(self, label: str) -> tuple[str, dict[str, Any]] | None:
        key = question_key(label)
        if key in self.entries:
            return key, self.entries[key]
        return None
