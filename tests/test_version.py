"""VERSION file and package version must match (both are bumped on every release)."""

from pathlib import Path

import jobagent


def test_version_file_matches_package() -> None:
    version_file = Path(__file__).resolve().parents[1] / "VERSION"
    assert version_file.read_text().strip() == jobagent.__version__
