import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
IMPL_DIR = Path(os.environ.get("IMPL_DIR") or HERE.parents[1] / "main").resolve()

if not (IMPL_DIR / "download_infra.py").is_file():
    raise pytest.UsageError(f"no download_infra.py in {IMPL_DIR}")

sys.path.insert(0, str(HERE.parent))

import support

support.install_stubs()


@pytest.fixture
def di(tmp_path, monkeypatch):
    """A fresh load of the implementation (fresh fallback-context cache) with stub state cleared."""
    support.STATE.reset()
    support.LOG.records.clear()
    support.CONFIG["hosting"].clear()
    module = support.load(IMPL_DIR)
    monkeypatch.setattr(module, "DENGJEN_VOICES_DIR", str(tmp_path / "voices"))
    return module


@pytest.fixture
def serve(di, monkeypatch):
    """Install a scripted fake `request` on the module and return it."""

    def install(*outcomes):
        fake = support.FakeRequest(*outcomes)
        monkeypatch.setattr(di, "request", fake)
        return fake

    return install
