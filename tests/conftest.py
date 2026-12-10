import pytest

from jobagent import db
from jobagent.paths import Paths, ensure_dirs


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "home"
    monkeypatch.setenv("JOBAGENT_HOME", str(root))
    return Paths(root=root)


@pytest.fixture
def conn(home):
    ensure_dirs(home)
    c = db.connect(home.db_file)
    db.migrate(c)
    yield c
    c.close()
