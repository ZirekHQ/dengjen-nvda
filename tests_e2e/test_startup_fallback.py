"""RULE-023: a start-up the add-on cannot serve ends on another synthesizer.

NVDA is configured to start with this add-on's synthesizer, then relaunched.
Both starts must end with NVDA on a synthesizer that speaks, never on this
add-on and never on silence.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from .conftest import wait_until

SYNTH_NAME = "dengjen_neural_voices"
SPEAKING_SYNTHS = {"oneCore", "sapi5", "espeak"}
ENGINE_EXE = "dengjen-tts-grpc.exe"
REFUSAL_LOG = "Synthesizer will not be available"


def _engine_exe(nvda) -> str:
    return nvda.eval(
        "__import__('os').path.join(next(a.path for a in"
        " __import__('addonHandler').getAvailableAddons()"
        f" if a.name == {SYNTH_NAME!r}), 'synthDrivers', {SYNTH_NAME!r},"
        f" 'bin', {ENGINE_EXE!r})"
    )


VOICE_FOLDERS = ("piper", "kokoro")


def _installed_voice_folders(nvda) -> list[str]:
    return nvda.eval(
        "(lambda os, base: sorted(name"
        f" for kind in {VOICE_FOLDERS!r}"
        " if os.path.isdir(os.path.join(base, kind))"
        " for name in os.listdir(os.path.join(base, kind))))"
        "(__import__('os'), __import__('os').path.join("
        "__import__('globalVars').appArgs.configPath, 'dengjen', 'voices'))"
    )


def _set_configured_synth(nvda, name: str) -> None:
    nvda.exec(
        f"import config\nconfig.conf['speech']['synth'] = {name!r}\nconfig.conf.save()"
    )


def _active_synth(nvda) -> str:
    return wait_until(
        lambda: nvda.eval(
            "getattr(__import__('synthDriverHandler').getSynth(), 'name', None)"
        ),
        timeout=60,
        description="NVDA to finish loading a synthesizer",
    )


@pytest.fixture
def starts_with_this_synth(nvda, addon_under_test) -> Iterator[None]:
    previous = nvda.eval("__import__('config').conf['speech']['synth']")
    _set_configured_synth(nvda, SYNTH_NAME)
    try:
        yield
    finally:
        _set_configured_synth(nvda, previous)
        nvda.relaunch()


@pytest.fixture
def engine_cannot_start(nvda, addon_under_test) -> Iterator[None]:
    exe = _engine_exe(nvda)
    nvda.exec(
        "import subprocess\n"
        f"subprocess.run(['taskkill', '/F', '/IM', {ENGINE_EXE!r}], capture_output=True)\n"
        f"__import__('os').replace({exe!r}, {exe + '.off'!r})"
    )
    try:
        yield
    finally:
        nvda.exec(f"__import__('os').replace({exe + '.off'!r}, {exe!r})")


def _startup_log(nvda) -> str:
    return nvda.eval(
        "open(__import__('globalVars').appArgs.logFileName,"
        " encoding='utf-8', errors='replace').read()"
    )


def _assert_fell_back_to_a_speaking_synth(nvda) -> None:
    active = _active_synth(nvda)
    assert nvda.eval("__import__('config').conf['speech']['synth']") == SYNTH_NAME
    assert REFUSAL_LOG in _startup_log(nvda)
    assert active != SYNTH_NAME
    assert active in SPEAKING_SYNTHS, f"NVDA fell back to {active!r}"
    assert nvda.eval(
        "bool(__import__('synthDriverHandler').getSynth().availableVoices)"
    )


def test_rule023_a_start_with_no_voices_falls_back_to_a_speaking_synth(
    nvda, starts_with_this_synth
):
    assert _installed_voice_folders(nvda) == []
    nvda.relaunch()
    _assert_fell_back_to_a_speaking_synth(nvda)


def test_rule023_a_start_whose_engine_cannot_start_falls_back_to_a_speaking_synth(
    nvda, engine_cannot_start, starts_with_this_synth
):
    nvda.relaunch()
    _assert_fell_back_to_a_speaking_synth(nvda)
