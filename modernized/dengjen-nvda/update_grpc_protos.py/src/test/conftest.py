import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
IMPL_DIR = Path(os.environ.get("IMPL_DIR") or HERE.parents[1] / "main").resolve()
SIBLING_DIR = HERE.parents[3] / "update_dengjen_tts.py" / "src" / "main"
UPDATER_DIR = (
    IMPL_DIR if (IMPL_DIR / "update_dengjen_tts.py").is_file() else SIBLING_DIR
)

for directory, script in (
    (IMPL_DIR, "update_grpc_protos.py"),
    (UPDATER_DIR, "update_dengjen_tts.py"),
):
    if not (directory / script).is_file():
        raise pytest.UsageError(f"no {script} in {directory}")

sys.path[:0] = list(dict.fromkeys([str(IMPL_DIR), str(UPDATER_DIR)]))


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from support import Repo

    return Repo(tmp_path, monkeypatch)


@pytest.fixture
def real_repo(tmp_path, monkeypatch):
    from support import RealRepo

    return RealRepo(tmp_path, monkeypatch)
