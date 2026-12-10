"""Approved behaviour changes. These fail on the old code by design."""

import sys

import pytest

pytestmark = pytest.mark.intended_change


@pytest.mark.parametrize(
    "synth_settings, first_profile",
    [({}, {"speaker": "narrator"}), ({"voice": None}, {"voice": "bob"})],
    ids=["synth lacks the key", "current value is None"],
)
def test_rule038_an_empty_baseline_counts_as_restored(
    env, synth_settings, first_profile
):
    plugin = env.plugin()
    env.profile_manager.profiles = {"a.exe": first_profile, "b.exe": {"rate": 80}}
    synth = env.use_synth(**synth_settings)
    env.focus(plugin, "a.exe")
    env.focus(plugin, "b.exe")
    assert synth.rate == 80
    env.focus(plugin, "c.exe")
    assert synth.rate == 50


def test_rule040_local_install_without_a_synth_skips_the_reload(env):
    env.instance = env.plugin()
    env.run_voice_check()
    env.answer(sys.modules["wx"].ID_NO)
    env.synth = None
    env.local_installs[0]("fr-voice")
    assert len(env.modals) == 1 and env.managers == [] and env.spoken == []


@pytest.fixture
def reloading(env):
    plugin = env.plugin()
    env.profile_manager.profiles = {
        "code.exe": {"rate": 80, "voice": "bob"},
        "mail.exe": {"pitch": 10},
    }
    env.use_synth()
    env.focus(plugin, "code.exe")
    return plugin


def test_rule038_the_baseline_does_not_survive_a_synth_change(env, reloading):
    replacement = env.use_synth(voice="cara", rate=5)
    env.focus(reloading, "notepad.exe")
    assert (replacement.voice, replacement.rate) == ("cara", 5)


def test_rule038_a_reloaded_synth_gets_the_profile_of_the_focused_app(env, reloading):
    synth = env.use_synth(rate=70)
    env.focus(reloading, "code.exe")
    assert (synth.voice, synth.rate, synth.pitch) == ("bob", 80, 40)


def test_rule038_a_reloaded_synth_does_not_receive_the_old_baseline(env, reloading):
    synth = env.use_synth(rate=70)
    env.focus(reloading, "mail.exe")
    assert (synth.voice, synth.rate, synth.pitch) == ("amy", 70, 10)
