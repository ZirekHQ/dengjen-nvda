import os
import sys
from pathlib import Path

import pytest

IMPL_DIR = Path(
    os.environ.get("IMPL_DIR") or Path(__file__).resolve().parents[1] / "main"
).resolve()

if not (IMPL_DIR / "update_dengjen_tts.py").is_file():
    raise pytest.UsageError(f"no update_dengjen_tts.py in {IMPL_DIR}")

sys.path.insert(0, str(IMPL_DIR))


@pytest.fixture
def install(tmp_path, monkeypatch):
    from support import Install

    return Install(tmp_path, monkeypatch)


@pytest.fixture
def github(monkeypatch):
    from support import Github

    return Github(monkeypatch)
