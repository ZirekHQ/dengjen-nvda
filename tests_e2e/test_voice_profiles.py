"""App profiles against NVDA's real configuration.

The profile store reads NVDA's private ConfigObj members (`isSet`, `_spec`,
`_cache`). Only a real NVDA can show that they behave as the store assumes, so
each test drives the manager the global plugin loaded, inside NVDA.

The file name sorts after test_voice_manager.py on purpose: that file owns the
first install of the add-on and expects it absent.
"""

from __future__ import annotations

import json
import sys

import pytest

if sys.platform == "win32":
    from nvda_testkit.namespaces.addons import AddonState

ADDON_NAME = "dengjen_neural_voices"
PROBE_APP = "dengjen_e2e_probe.exe"
STORE_MODULE = f"{ADDON_NAME}.adapters.nvda.profile_store"


def _manager_call(nvda, call: str):
    """Evaluate `call` on the add-on's `app_profile_manager`, JSON round-tripped."""
    expr = (
        "__import__('json').dumps((lambda manager: "
        + call
        + f")(__import__('sys').modules['{STORE_MODULE}'].app_profile_manager))"
    )
    return json.loads(nvda.eval(expr))


def _get(nvda, app: str = PROBE_APP) -> dict:
    return _manager_call(nvda, f"manager.get_profile({app!r})")


def _set(nvda, **settings) -> None:
    _manager_call(
        nvda, f"(manager.set_profile({PROBE_APP!r}, **{settings!r}), None)[1]"
    )


def _listed(nvda) -> dict:
    return dict(_manager_call(nvda, "manager.list_profiles()"))


def _restart_saving_config(nvda) -> None:
    """The harness disables saving on exit; turn it on so NVDA's own exit path saves."""
    nvda.config.set(["general", "saveConfigurationOnExit"], True)
    nvda.restart_nvda()


@pytest.fixture
def probe(nvda, addon_bundle):
    """Starts each test with no saved probe profile and removes it afterwards."""
    if nvda.addons.state(ADDON_NAME) is not AddonState.ENABLED:
        nvda.addons.install(addon_bundle)
        nvda.relaunch()
    assert nvda.eval(f"'{STORE_MODULE}' in __import__('sys').modules"), (
        "the global plugin did not load the profile store"
    )
    _manager_call(nvda, f"(manager.delete_profile({PROBE_APP!r}), None)[1]")
    yield nvda
    _manager_call(nvda, f"(manager.delete_profile({PROBE_APP!r}), None)[1]")
    nvda.config.set(["general", "saveConfigurationOnExit"], False)


def test_an_unsaved_app_reads_as_empty_and_is_not_listed(probe):
    assert _get(probe) == {}
    assert PROBE_APP not in _listed(probe)
    probe.should_have_no_errors()


def test_a_profile_read_before_it_is_saved_returns_its_values_afterwards(probe):
    assert _get(probe) == {}
    _set(probe, rate=70, voice="v_probe")
    assert _get(probe) == {"rate": 70, "voice": "v_probe"}
    probe.should_have_no_errors()


def test_saved_numbers_come_back_from_disk_as_integers(probe):
    _set(probe, rate=40, volume=30, pitch=60)
    _restart_saving_config(probe)
    profile = _get(probe)
    assert profile == {"rate": 40, "volume": 30, "pitch": 60}
    assert all(isinstance(value, int) for value in profile.values())


def test_a_saved_profile_is_listed_with_its_values(probe):
    _set(probe, rate=55)
    assert _listed(probe)[PROBE_APP] == {"rate": 55}


def test_a_profile_survives_a_restart(probe):
    _set(probe, rate=65, voice="v_probe")
    _restart_saving_config(probe)
    assert _get(probe) == {"rate": 65, "voice": "v_probe"}
    probe.should_have_no_errors()


def test_a_deleted_profile_reads_as_empty_and_stays_gone_after_a_restart(probe):
    _set(probe, rate=65)
    _manager_call(probe, f"(manager.delete_profile({PROBE_APP!r}), None)[1]")
    assert _get(probe) == {}
    assert PROBE_APP not in _listed(probe)
    _restart_saving_config(probe)
    assert _get(probe) == {}
    assert PROBE_APP not in _listed(probe)
    probe.should_have_no_errors()
