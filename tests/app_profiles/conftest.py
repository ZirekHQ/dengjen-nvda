"""Fixtures that load the profile store over a fake NVDA configuration."""

import importlib
import sys
import types
from pathlib import Path

import pytest

from tests.app_profiles.support import (
    REAL_CONFIGOBJ,
    REAL_VALIDATE,
    FakeConfigManager,
    Nvda,
    PlainConf,
    RecordingLog,
)
from tests.conftest import SYNTH_PKG_DIR

PACKAGE = "dengjen_neural_voices"
ADAPTER = f"{PACKAGE}.adapters.nvda.profile_store"
_FOLDERS = ("", "domain", "ports", "adapters", "adapters/nvda")


def _own_modules():
    return {n: m for n, m in sys.modules.items() if n.split(".")[0] == PACKAGE}


def _install_empty_packages():
    root = Path(SYNTH_PKG_DIR)
    for folder in _FOLDERS:
        name = ".".join(filter(None, [PACKAGE, *folder.split("/")]))
        package = types.ModuleType(name)
        package.__path__ = [str(root / folder)]
        sys.modules[name] = package


@pytest.fixture
def nvda(monkeypatch):
    """Fresh `config` and `logHandler` stubs. Nothing is loaded yet."""
    state = Nvda(FakeConfigManager(), RecordingLog())
    config = types.ModuleType("config")
    config.conf = state.conf
    log_handler = types.ModuleType("logHandler")
    log_handler.log = state.log
    monkeypatch.setitem(sys.modules, "config", config)
    monkeypatch.setitem(sys.modules, "logHandler", log_handler)
    monkeypatch.setitem(sys.modules, "configobj", REAL_CONFIGOBJ)
    monkeypatch.setitem(sys.modules, "configobj.validate", REAL_VALIDATE)
    state.module = config
    return state


@pytest.fixture
def load(nvda):
    """Import the profile store now and return its shared manager."""
    saved = _own_modules()
    for name in saved:
        del sys.modules[name]

    def import_store():
        for name in _own_modules():
            del sys.modules[name]
        _install_empty_packages()
        return importlib.import_module(ADAPTER).app_profile_manager

    yield import_store
    for name in _own_modules():
        del sys.modules[name]
    sys.modules.update(saved)


@pytest.fixture
def manager(load):
    return load()


@pytest.fixture
def plain(nvda, load):
    """Swap in a dict-only config, then load. Returns (manager, conf)."""

    def make(apps=None, conf=None):
        conf = PlainConf(apps) if conf is None else conf
        nvda.module.conf = conf
        return load(), conf

    return make
