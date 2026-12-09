import sys
from pathlib import Path

import pytest

# Loading the legacy module must not leave a __pycache__ beside it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import wx
except ImportError as error:
    raise pytest.UsageError(
        f"real wxPython is required (run on Windows): {error}"
    ) from error

import support

EXECUTED = {"passed": 0}


@pytest.fixture(scope="session")
def wx_app():
    app = wx.App()
    yield app
    app.Destroy()


@pytest.fixture(autouse=True)
def handler_errors(monkeypatch):
    """wx prints and swallows exceptions raised in event handlers; fail on them."""
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda kind, value, tb: errors.append(value))
    yield errors
    assert errors == [], f"exception in a wx event handler: {errors!r}"


@pytest.fixture(params=["legacy", "new"])
def env(request, wx_app, monkeypatch, tmp_path):
    """The same test runs against the legacy module and the new one; a missing implementation fails."""
    state = support.Env(tmp_path / "config")
    state.frame = wx.Frame(None)
    try:
        state.module = support.load(monkeypatch, state, request.param)
    except Exception as exc:
        state.frame.Destroy()
        pytest.fail(
            f"cannot load {request.param} implementation: {exc!r}", pytrace=False
        )
    yield state
    state.frame.Destroy()
    support.purge()


def pytest_runtest_logreport(report):
    if report.when == "call" and report.passed:
        EXECUTED["passed"] += 1


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"equivalence cases executed: {EXECUTED['passed']}")
