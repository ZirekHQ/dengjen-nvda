import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import support

support.install_stubs()

EXECUTED = {"passed": 0}


@pytest.fixture(params=["legacy", "new"])
def impl(request):
    """The same test runs against the legacy module and the new one; a missing implementation fails."""
    support.reset()
    try:
        loader = support.load_legacy if request.param == "legacy" else support.load_new
        return loader()
    except Exception as exc:
        pytest.fail(
            f"cannot load {request.param} implementation: {exc!r}", pytrace=False
        )


@pytest.fixture
def new_impl():
    support.reset()
    try:
        return support.load_new()
    except Exception as exc:
        pytest.fail(f"cannot load new implementation: {exc!r}", pytrace=False)


@pytest.fixture
def parent():
    """A panel parent that, like the dialog's notebook, can invalidate every page's cache."""
    widget = support.Widget()
    widget.invalidations = 0
    widget.panels = []

    def invalidate():
        widget.invalidations += 1
        for panel in widget.panels:
            panel.invalidate_cache()

    widget._invalidate_pages_voice_cache = invalidate
    return widget


def pytest_runtest_logreport(report):
    if report.when == "call" and report.passed:
        EXECUTED["passed"] += 1


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"equivalence cases executed: {EXECUTED['passed']}")
