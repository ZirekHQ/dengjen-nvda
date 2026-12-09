import os
import sys
from pathlib import Path

import pytest

# Loading the legacy module must not leave a __pycache__ beside it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import support

TARGET = os.environ.get("GP_INIT_TARGET", "new")
if TARGET not in ("old", "new"):
    raise pytest.UsageError(f"GP_INIT_TARGET must be 'old' or 'new', not {TARGET!r}")

EXECUTED = {"passed": 0}


@pytest.fixture
def load_env(monkeypatch):
    """Load the target against fresh fakes; a missing implementation fails."""

    def load(secure=False):
        env = support.Env()
        env.app_args.secure = secure
        try:
            return support.load(monkeypatch, env, TARGET)
        except Exception as error:
            pytest.fail(
                f"cannot load {TARGET} implementation: {error!r}", pytrace=False
            )

    yield load
    support.purge()


@pytest.fixture
def env(load_env):
    return load_env()


def pytest_report_header(config):
    return f"gp/__init__ target: {TARGET}"


def pytest_runtest_logreport(report):
    if report.when == "call" and report.passed:
        EXECUTED["passed"] += 1


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"equivalence cases executed: {EXECUTED['passed']}")
