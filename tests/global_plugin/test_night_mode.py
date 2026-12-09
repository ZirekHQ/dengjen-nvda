import pytest

from tests.global_plugin.fakes import Synth, make_synth, tr

ENABLED = [("beep", 300, 80), tr("Night mode enabled")]
DISABLED = [("beep", 600, 80), tr("Night mode disabled")]


class StuckSynth(Synth):
    """Accepts a write to night_mode but stays off."""

    night_mode = property(lambda self: False, lambda self, value: None)


def toggle(env):
    env.plugin().script_toggleNightMode(None)


def test_a_synth_without_night_mode_is_switched_on(env):
    synth = env.use_synth()
    toggle(env)
    assert synth.night_mode is True
    assert env.spoken == ENABLED


@pytest.mark.parametrize("before, spoken", [(False, ENABLED), (True, DISABLED)])
def test_night_mode_is_inverted(env, before, spoken):
    synth = env.use_synth(night_mode=before)
    toggle(env)
    assert synth.night_mode is (not before)
    assert env.spoken == spoken


def test_the_announcement_follows_the_value_read_back(env):
    env.synth = make_synth(cls=StuckSynth)
    toggle(env)
    assert env.spoken == DISABLED


def test_the_synth_name_match_ignores_case(env):
    env.use_synth(synth_name="My_DENGJEN_driver")
    toggle(env)
    assert env.spoken == ENABLED


@pytest.mark.parametrize("name", [None, "espeak"])
def test_without_a_dengjen_synth_it_only_says_so(env, name):
    env.synth = make_synth(name) if name else None
    toggle(env)
    assert env.spoken == [tr("Dengjen is not active")]
    assert env.synth is None or env.synth.events == []
