"""Approved behaviour changes. These fail on the previous plugin code."""

import sys

import pytest


@pytest.mark.parametrize(
    "synth_settings, first_profile",
    [({}, {"speaker": "narrator"}), ({"voice": None}, {"voice": "bob"})],
    ids=["synth lacks the key", "current value is None"],
)
def test_an_empty_baseline_counts_as_restored(env, synth_settings, first_profile):
    plugin = env.plugin()
    env.profile_manager.profiles = {"a.exe": first_profile, "b.exe": {"rate": 80}}
    synth = env.use_synth(**synth_settings)
    env.focus(plugin, "a.exe")
    env.focus(plugin, "b.exe")
    assert synth.rate == 80
    env.focus(plugin, "c.exe")
    assert synth.rate == 50


def test_local_install_without_a_synth_skips_the_reload(env):
    env.instance = env.plugin()
    env.run_voice_check()
    env.answer(sys.modules["wx"].ID_NO)
    env.synth = None
    env.local_installs[0]("fr-voice")
    assert len(env.modals) == 1
    assert env.managers == []
    assert env.spoken == []
