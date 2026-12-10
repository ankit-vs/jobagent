"""Runtime locations. Everything lives under ~/.job-agent (override with JOBAGENT_HOME)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOME = "~/.job-agent"
DEFAULT_USER_DATA_DIR = "~/.job-agent/chrome-profile"


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def config_file(self) -> Path:
        return self.root / "config.json"

    @property
    def db_file(self) -> Path:
        return self.root / "jobagent.db"

    @property
    def profile_file(self) -> Path:
        return self.root / "profile.yaml"

    @property
    def answers_file(self) -> Path:
        return self.root / "answers.yaml"

    @property
    def resume_text_file(self) -> Path:
        return self.root / "resume.txt"

    @property
    def skip_questions_file(self) -> Path:
        return self.root / "skip_questions.yaml"

    @property
    def runs_dir(self) -> Path:
        return self.root / "runs"

    @property
    def stop_file(self) -> Path:
        return self.root / "STOP"

    @property
    def lock_file(self) -> Path:
        return self.root / "run.lock"

    @property
    def default_chrome_profile(self) -> Path:
        return self.root / "chrome-profile"


def get_paths() -> Paths:
    root = Path(os.environ.get("JOBAGENT_HOME", DEFAULT_HOME)).expanduser()
    return Paths(root=root)


def ensure_dirs(paths: Paths) -> None:
    paths.root.mkdir(parents=True, exist_ok=True)
    try:
        paths.root.chmod(0o700)
    except OSError:
        pass
    paths.runs_dir.mkdir(parents=True, exist_ok=True)
