import atexit
import ctypes
import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

# Loading the legacy module must not leave a __pycache__ beside it.
sys.dont_write_bytecode = True

HERE = Path(__file__).resolve()
IMPL_DIR = Path(os.environ.get("IMPL_DIR") or HERE.parents[1] / "main").resolve()
SOURCE = IMPL_DIR / "__init__.py"
MODES = ("legacy", "target")

if not SOURCE.is_file():
    raise pytest.UsageError(f"missing file under test: {SOURCE}")

_state = {"selected": 0}


def _mode(config):
    mode = os.environ.get("CHARACTERIZE", "")
    if mode not in MODES:
        raise pytest.UsageError("set CHARACTERIZE=legacy or CHARACTERIZE=target")
    return mode


def pytest_collection_modifyitems(config, items):
    """legacy runs everything but target_only; target runs everything but legacy_only."""
    excluded = "target_only" if _mode(config) == "legacy" else "legacy_only"
    kept, dropped = [], []
    for item in items:
        (dropped if item.get_closest_marker(excluded) else kept).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = kept
    _state["selected"] = len(kept)
    if not kept:
        raise pytest.UsageError(f"CHARACTERIZE={_mode(config)} selected zero tests")


def pytest_terminal_summary(terminalreporter):
    passed = len(terminalreporter.stats.get("passed", []))
    terminalreporter.write_line(
        f"equivalence cases executed: {passed} of {_state['selected']} selected"
        f" (CHARACTERIZE={os.environ.get('CHARACTERIZE')}, IMPL_DIR={IMPL_DIR})"
    )


@pytest.fixture
def world(tmp_path, monkeypatch):
    from support import (
        ABOVE_NORMAL_PRIORITY_CLASS,
        CREATE_NEW_PROCESS_GROUP,
        DETACHED_PROCESS,
        PKG,
        World,
    )

    w = World(tmp_path)
    w.start_loop()
    for name, module in w.build_modules().items():
        monkeypatch.setitem(sys.modules, name, module)
    w.aio.ENGINE.event_loop = w.engine_loop
    monkeypatch.setattr(ctypes, "WinDLL", w.windll, raising=False)
    monkeypatch.setattr(subprocess, "Popen", w.popen)
    monkeypatch.setattr(subprocess, "DETACHED_PROCESS", DETACHED_PROCESS, raising=False)
    monkeypatch.setattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", CREATE_NEW_PROCESS_GROUP, raising=False
    )
    monkeypatch.setattr(
        subprocess,
        "ABOVE_NORMAL_PRIORITY_CLASS",
        ABOVE_NORMAL_PRIORITY_CLASS,
        raising=False,
    )
    monkeypatch.setattr(secrets, "token_urlsafe", w.token_urlsafe)

    def register(func, *args, **kwargs):
        w.atexit_registered.append(func)
        return func

    monkeypatch.setattr(atexit, "register", register)
    os.makedirs(w.bin_dir)
    yield w
    w.stop_loop()
    for name in [n for n in sys.modules if n == PKG or n.startswith(PKG + ".")]:
        del sys.modules[name]


@pytest.fixture
def vm(world):
    from support import load_module

    return load_module(SOURCE)


@pytest.fixture
def backend(vm):
    return vm.DengjenGrpcBackend()


@pytest.fixture
def ready(backend, world):
    """A backend whose engine is launched (port 50123, token fake-token-AAAA) and channel built."""
    backend.initialize()
    return backend
