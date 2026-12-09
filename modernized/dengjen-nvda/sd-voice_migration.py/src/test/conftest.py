import os
import sys
import types
from pathlib import Path

import pytest

# Loading the legacy module must not leave a __pycache__ beside it.
sys.dont_write_bytecode = True

HERE = Path(__file__).resolve()
IMPL_DIR = Path(os.environ.get("IMPL_DIR") or HERE.parents[1] / "main").resolve()
SOURCE = IMPL_DIR / "voice_migration.py"

if not SOURCE.is_file():
    raise pytest.UsageError(f"missing file under test: {SOURCE}")


class RecordingLog:
    def __init__(self):
        self.calls = []
        self.active_errors = []

    def _record(self, level, args, kwargs):
        self.calls.append((level, args, kwargs))
        self.active_errors.append(sys.exc_info()[1])

    def debug(self, *args, **kwargs):
        self._record("debug", args, kwargs)

    def debugWarning(self, *args, **kwargs):
        self._record("debugWarning", args, kwargs)

    def info(self, *args, **kwargs):
        self._record("info", args, kwargs)

    def warning(self, *args, **kwargs):
        self._record("warning", args, kwargs)

    def error(self, *args, **kwargs):
        self._record("error", args, kwargs)

    def exception(self, *args, **kwargs):
        self._record("exception", args, kwargs)


def _stub(monkeypatch, name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    monkeypatch.setitem(sys.modules, name, module)


@pytest.fixture
def nvda(tmp_path, monkeypatch):
    """Fresh NVDA stubs; `config` is the NVDA user configuration folder."""
    state = types.SimpleNamespace(
        config=tmp_path / "config",
        addons=[],
        addon_queries=0,
        log=RecordingLog(),
    )
    state.config.mkdir()
    state.app_args = types.SimpleNamespace(configPath=str(state.config))

    def get_available_addons():
        state.addon_queries += 1
        return iter(state.addons)

    _stub(monkeypatch, "globalVars", appArgs=state.app_args)
    _stub(monkeypatch, "addonHandler", getAvailableAddons=get_available_addons)
    _stub(monkeypatch, "logHandler", log=state.log)
    return state


@pytest.fixture
def vm(nvda):
    from support import load_module

    return load_module(SOURCE)
