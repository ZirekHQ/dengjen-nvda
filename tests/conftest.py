"""
conftest.py for the stub-based test tree.

The stub apparatus itself lives in nvda_stubs.py, shared with tests_gui/
(which installs the same NVDA stubs but keeps real wxPython). Existing test
modules import REPO_ROOT / SYNTH_PKG_DIR / GLOBAL_PLUGIN_PKG_DIR /
load_module_from_path from here, so those stay re-exported.
"""

import asyncio
from concurrent.futures import Future

import pytest

import vendor_libs
from tests.nvda_stubs import (  # noqa: F401
    GLOBAL_PLUGIN_PKG_DIR,
    REPO_ROOT,
    SYNTH_PKG_DIR,
    install,
    load_module_from_path,
)

vendor_libs.require_fetched()
install(stub_wx=True)


@pytest.fixture
def hosting_overrides():
    """The stub `[hosting]` config section that `hosting_url` reads, cleared before and after each test."""
    import config

    section = config.conf["speech"]["dengjen_neural_voices"]["hosting"]
    section.clear()
    yield section
    section.clear()


@pytest.fixture
def grpc_calls_inline(monkeypatch):
    """Run each backend gRPC call to completion: the stubbed aio has no engine loop."""
    from dengjen_neural_voices.adapters import dengjen_grpc

    call = dengjen_grpc._call_restarting_once

    def run(voice_id, request):
        future = Future()
        try:
            future.set_result(asyncio.run(call(voice_id, request)))
        except Exception as exc:
            future.set_exception(exc)
        return future

    monkeypatch.setattr(dengjen_grpc, "_call_restarting_once", run)
