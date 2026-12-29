import signal
import sys

import pytest

from scripts.winvm import commands
from scripts.winvm.__main__ import handle_stop_signals, main

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="winvm needs a Linux host"
)


@pytest.fixture(autouse=True)
def restored_signals():
    names = () if sys.platform == "win32" else (signal.SIGTERM, signal.SIGHUP)
    before = {name: signal.getsignal(name) for name in names}
    yield
    for name, handler in before.items():
        signal.signal(name, handler)


def test_a_closed_terminal_stops_the_run_with_its_signal_code():
    signal.signal(signal.SIGHUP, signal.SIG_DFL)

    handle_stop_signals()

    with pytest.raises(SystemExit) as stopped:
        signal.raise_signal(signal.SIGHUP)
    assert stopped.value.code == 128 + signal.SIGHUP


def test_a_run_under_nohup_survives_a_closed_terminal():
    signal.signal(signal.SIGHUP, signal.SIG_IGN)

    handle_stop_signals()

    signal.raise_signal(signal.SIGHUP)
    assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN


def test_the_processor_model_is_not_passed_to_pytest(monkeypatch):
    runs = []

    def record(ctx, suite, extra):
        runs.append((ctx.cpu, suite, extra))
        return 0

    monkeypatch.setattr(commands, "test", record)

    main(["test", "contract", "--cpu", "Nehalem", "-k", "speak"])
    main(["test", "contract"])

    assert runs == [("Nehalem", "contract", ["-k", "speak"]), ("", "contract", [])]
