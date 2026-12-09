"""Loader contract: see README.md, "What the implementation provides"."""

import importlib
import os
import sys
import types
from pathlib import Path

import pytest

# Loading the legacy module must not leave a __pycache__ beside it.
sys.dont_write_bytecode = True

try:
    import configobj.validate  # noqa: F401
except ImportError as error:
    raise pytest.UsageError(
        f"the real configobj package is required (pip install configobj==5.0.9): {error}"
    ) from error

HERE = Path(__file__).resolve()
IMPL_DIR = Path(os.environ.get("IMPL_DIR") or HERE.parents[1] / "main").resolve()
PACKAGE = "dengjen_neural_voices"
DOMAIN = f"{PACKAGE}.domain.app_profiles"
ADAPTER = f"{PACKAGE}.adapters.nvda.profile_store"

IS_LEGACY = (IMPL_DIR / "app_profiles.py").is_file()
NEW_FILES = (
    "domain/app_profiles.py",
    "ports/profile_store.py",
    "adapters/nvda/profile_store.py",
)
MISSING = [name for name in NEW_FILES if not (IMPL_DIR / name).is_file()]

if not IS_LEGACY and MISSING:
    raise pytest.UsageError(f"missing files under test in {IMPL_DIR}: {MISSING}")


def _package_folders():
    if IS_LEGACY:
        return {PACKAGE: IMPL_DIR.parent, f"{PACKAGE}.domain": IMPL_DIR}
    names = ("", "domain", "ports", "adapters", "adapters/nvda")
    return {
        ".".join(filter(None, [PACKAGE, *n.split("/")])): IMPL_DIR / n for n in names
    }


def _forget_package():
    for name in [n for n in sys.modules if n.split(".")[0] == PACKAGE]:
        del sys.modules[name]


def _load_shared_manager():
    """The only place that knows old and new apart."""
    for name, folder in _package_folders().items():
        package = types.ModuleType(name)
        package.__path__ = [str(folder)]
        sys.modules[name] = package
    owner = importlib.import_module(DOMAIN if IS_LEGACY else ADAPTER)
    return owner.app_profile_manager


@pytest.fixture
def nvda(monkeypatch):
    """Fresh `config` and `logHandler` stubs. Nothing is loaded yet."""
    from support import FakeConfigManager, Nvda, RecordingLog

    state = Nvda(FakeConfigManager(), RecordingLog())
    config = types.ModuleType("config")
    config.conf = state.conf
    log_handler = types.ModuleType("logHandler")
    log_handler.log = state.log
    monkeypatch.setitem(sys.modules, "config", config)
    monkeypatch.setitem(sys.modules, "logHandler", log_handler)
    state.module = config
    return state


@pytest.fixture
def load(nvda):
    """Import the implementation now and return its shared manager."""
    _forget_package()
    yield _load_shared_manager
    _forget_package()


@pytest.fixture
def manager(load):
    return load()


@pytest.fixture
def plain(nvda, load):
    """Swap in a dict-only config, then load. Returns (manager, conf)."""
    from support import PlainConf

    def make(apps=None, conf=None):
        conf = PlainConf(apps) if conf is None else conf
        nvda.module.conf = conf
        return load(), conf

    return make
