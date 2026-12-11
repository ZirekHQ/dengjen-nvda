"""Fixtures that load the gRPC adapter over fake NVDA, grpc and subprocess modules."""

import atexit
import ctypes
import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import SYNTH_PKG_DIR
from tests.dengjen_grpc.support import (
    ABOVE_NORMAL_PRIORITY_CLASS,
    CREATE_NEW_PROCESS_GROUP,
    DETACHED_PROCESS,
    PKG,
    World,
    load_module,
)

SOURCE = Path(SYNTH_PKG_DIR) / "adapters" / "dengjen_grpc" / "__init__.py"


@pytest.fixture
def world(tmp_path, monkeypatch):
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
    module = load_module(SOURCE)
    yield module
    if module.SERVER_LOG_HANDLE is not None:
        module.SERVER_LOG_HANDLE.close()


@pytest.fixture
def backend(vm):
    return vm.DengjenGrpcBackend()


@pytest.fixture
def ready(backend, world):
    """A backend whose engine is launched (port 50123, token fake-token-AAAA) and channel built."""
    backend.initialize()
    return backend
