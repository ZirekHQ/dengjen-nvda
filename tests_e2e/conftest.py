"""conftest.py for the real-NVDA e2e layer.

Deliberately not part of tests/ or tests_gui/: this tree needs a real NVDA
process (nvda-addon-testkit's `nvda` fixture), which only exists on Windows
and is nothing like either of those trees' stubs. pytest.ini's
testpaths=tests keeps it out of a bare `pytest`; collect_ignore_glob below
keeps it out of collection entirely on non-Windows, same pattern as
tests_gui/conftest.py. Run it with `pytest tests_e2e/`.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from typing import Any

if sys.platform == "win32":
    from nvda_testkit.errors import AuthError, RpcError

collect_ignore_glob = [] if sys.platform == "win32" else ["test_*.py"]


def pytest_collection_modifyitems(items):
    """Run `fresh_nvda` tests first, before a session fixture installs the add-on.

    A harness restart keeps installed add-ons, so a test that expects the add-on
    absent must come before any test that asks for `addon_under_test`.
    """
    items.sort(key=lambda item: item.get_closest_marker("fresh_nvda") is None)


def wait_until(
    predicate: Callable[[], Any],
    *,
    timeout: float,
    interval: float = 0.5,
    description: str,
) -> Any:
    """Poll `predicate` until it returns something truthy, or raise on timeout.

    nvda-addon-testkit's namespaces have no generic "wait for a UI control's
    state" primitive -- speech.wait_for/log.wait_for only see NVDA's own
    speech and log output, which a background thread silently filling a
    wx.Choice never produces. This is the fallback for exactly that case.

    A predicate built on voice_manager_state can raise RpcError if it catches
    NVDA between two windows (e.g. next() over GetTopLevelWindows() finding
    none yet) -- treated as "not ready" like a falsy return. AuthError, a
    stale-token RpcError subclass no amount of retrying fixes, still raises
    immediately.
    """
    deadline = time.monotonic() + timeout
    last: Any = None
    last_rpc_error: RpcError | None = None
    while time.monotonic() < deadline:
        try:
            last = predicate()
        except AuthError:
            raise
        except RpcError as exc:
            last = exc
            last_rpc_error = exc
        else:
            if last:
                return last
        time.sleep(interval)
    raise AssertionError(
        f"timed out waiting for {description}; last seen: {last!r}"
    ) from last_rpc_error


def voice_manager_state(nvda, expr: str) -> Any:
    """Evaluate `expr` inside NVDA against the current top-level window.

    `expr` sees `wx`, `dialog` (wx.GetActiveWindow()), and `manager` (the
    top-level window with a notebookCtrl, or None if none currently has one
    -- dialog isn't reliably the voice manager, e.g. mid-download focus can
    land elsewhere, so lookups that need the voice manager dialog itself
    should use manager and guard the None case rather than assume it's
    found). Read-only use only -- a synchronization/assertion oracle, never
    a way to drive controls; driving goes through nvda.keys, because proving
    real keyboard reachability against a real NVDA is the point of this
    suite. Requires allow-eval = true in pyproject.toml.
    """
    return nvda.eval(
        "(lambda wx, dialog, manager: "
        + expr
        + ")(__import__('wx'), __import__('wx').GetActiveWindow(),"
        " next((w for w in __import__('wx').GetTopLevelWindows()"
        " if hasattr(w, 'notebookCtrl')), None))"
    )


def _holds(predicate: Callable[[], Any], *, retries: int = 5) -> bool:
    last: RpcError | None = None
    for _ in range(retries):
        try:
            return bool(predicate())
        except AuthError:
            raise
        except RpcError as exc:
            last = exc
            time.sleep(0.5)
    raise AssertionError(
        f"could not read the state before pressing after {retries} tries"
    ) from last


def press_until(
    nvda,
    gesture: str,
    predicate: Callable[[], Any],
    *,
    attempts: int = 5,
    timeout: float = 2.0,
    description: str = "",
) -> None:
    """Retry a keystroke whose effect can be silently swallowed by a UI-focus
    race, polling `predicate` (a read-only check, e.g. via voice_manager_state)
    after each press. Re-raises the last timeout if every attempt fails.

    `predicate` is checked before every press, so a goal that already holds,
    or a press that landed after its own poll timed out, is never pressed
    again (control+tab would otherwise move past the target tab).
    """
    for attempt in range(attempts):
        if _holds(predicate):
            return
        nvda.keys.press(gesture)
        try:
            wait_until(
                predicate,
                timeout=timeout,
                description=description or f"{gesture!r} to land",
            )
            return
        except AssertionError:
            if attempt == attempts - 1:
                raise
