"""Profiles follow the focused application."""

import types

import pytest

from tests.global_plugin.fakes import Synth, make_synth

FOCUS_FAILED = "Failed handling focus change for app profile"


class FussySynth(Synth):
    """Refuses to change voice while `refusing` is set."""

    def __setattr__(self, key, value):
        if key == "voice" and self.__dict__.get("refusing"):
            raise RuntimeError("voice unavailable")
        super().__setattr__(key, value)


@pytest.fixture
def focused(env):
    env.instance = env.plugin()
    env.profile_manager.profiles = {
        "code.exe": {"rate": 80, "voice": "bob"},
        "mail.exe": {"pitch": 10},
    }
    env.use_synth()
    return env


def go(env, app_name):
    env.focus(env.instance, app_name)


def settings(synth):
    return (synth.voice, synth.rate, synth.pitch)


def test_the_profile_of_the_focused_app_is_applied(focused):
    go(focused, "code.exe")
    assert settings(focused.synth) == ("bob", 80, 40)


def test_app_names_are_lowercased(focused):
    go(focused, "Code.EXE")
    assert focused.profile_manager.lookups == ["code.exe"]
    assert focused.synth.rate == 80


def test_focus_within_the_same_app_is_ignored(focused):
    go(focused, "code.exe")
    focused.synth.rate = 33
    go(focused, "CODE.exe")
    assert focused.synth.rate == 33
    assert focused.profile_manager.lookups == ["code.exe"]


def test_leaving_restores_the_users_settings(focused):
    go(focused, "code.exe")
    go(focused, "notepad.exe")
    assert settings(focused.synth) == ("amy", 50, 40)


def test_the_baseline_is_restored_before_the_next_profile(focused):
    go(focused, "code.exe")
    focused.synth.events.clear()
    go(focused, "mail.exe")
    assert focused.synth.events == [("voice", "amy"), ("rate", 50), ("pitch", 10)]
    go(focused, "notepad.exe")
    assert settings(focused.synth) == ("amy", 50, 40)


def test_a_restored_baseline_is_not_applied_twice(focused):
    go(focused, "code.exe")
    go(focused, "notepad.exe")
    focused.synth.rate = 22
    go(focused, "explorer.exe")
    assert focused.synth.rate == 22


def test_an_app_without_a_profile_is_still_remembered(focused):
    go(focused, "notepad.exe")
    go(focused, "notepad.exe")
    assert focused.profile_manager.lookups == ["notepad.exe"]
    assert focused.profile_manager.applied == []


def test_a_setting_that_was_none_is_not_restored(focused):
    focused.use_synth(voice=None)
    go(focused, "code.exe")
    go(focused, "notepad.exe")
    assert settings(focused.synth) == ("bob", 50, 40)


def test_a_zero_setting_is_restored(focused):
    focused.use_synth(rate=0)
    go(focused, "code.exe")
    go(focused, "notepad.exe")
    assert focused.synth.rate == 0


def test_the_baseline_does_not_survive_a_synth_change(focused):
    go(focused, "code.exe")
    replacement = focused.use_synth(voice="cara", rate=5)
    go(focused, "notepad.exe")
    assert (replacement.voice, replacement.rate) == ("cara", 5)


@pytest.mark.parametrize("name", [None, "espeak"])
def test_without_a_dengjen_synth_nothing_is_recorded(focused, name):
    focused.synth = make_synth(name) if name else None
    go(focused, "code.exe")
    assert focused.profile_manager.lookups == []
    synth = focused.use_synth()
    go(focused, "code.exe")
    assert synth.rate == 80


@pytest.mark.parametrize(
    "obj",
    [
        object(),
        types.SimpleNamespace(appModule=None),
        types.SimpleNamespace(appModule=types.SimpleNamespace()),
        types.SimpleNamespace(appModule=types.SimpleNamespace(appName="")),
    ],
)
def test_objects_without_an_app_name_are_ignored(focused, obj):
    go(focused, "code.exe")
    focused.focus_object(focused.instance, obj)
    go(focused, "code.exe")
    assert focused.profile_manager.lookups == ["code.exe"]
    assert focused.synth.rate == 80
    assert focused.log.records == []


def test_a_failed_apply_is_retried_from_the_baseline(focused):
    synth = focused.synth = make_synth(cls=FussySynth, refusing=True)
    go(focused, "code.exe")
    assert settings(synth) == ("amy", 50, 40)
    synth.refusing = False
    go(focused, "code.exe")
    assert focused.profile_manager.applied == [
        {"rate": 80, "voice": "bob"},
        {"rate": 50, "voice": "amy"},
        {"rate": 80, "voice": "bob"},
    ]
    assert settings(synth) == ("bob", 80, 40)


def test_a_failed_restore_blocks_the_next_profile_until_it_works(focused):
    synth = focused.synth = make_synth(cls=FussySynth)
    go(focused, "code.exe")
    synth.refusing = True
    go(focused, "mail.exe")
    assert settings(synth) == ("bob", 80, 40)
    synth.refusing = False
    go(focused, "mail.exe")
    assert settings(synth) == ("amy", 50, 10)


def test_after_a_failed_restore_the_previous_app_is_forgotten(focused):
    synth = focused.synth = make_synth(cls=FussySynth)
    go(focused, "code.exe")
    synth.refusing = True
    go(focused, "notepad.exe")
    synth.refusing = False
    go(focused, "code.exe")
    assert focused.profile_manager.lookups == ["code.exe", "notepad.exe", "code.exe"]
    assert settings(synth) == ("bob", 80, 40)


def test_a_reloaded_synth_gets_the_profile_of_the_focused_app(focused):
    go(focused, "code.exe")
    focused.use_synth(rate=70)
    go(focused, "code.exe")
    assert settings(focused.synth) == ("bob", 80, 40)


def test_a_reloaded_synth_does_not_receive_the_old_baseline(focused):
    go(focused, "code.exe")
    focused.use_synth(rate=70)
    go(focused, "mail.exe")
    assert settings(focused.synth) == ("amy", 70, 10)


def test_errors_are_swallowed_and_keep_the_last_app(focused):
    go(focused, "code.exe")
    focused.profile_manager.lookup_error = RuntimeError("config broken")
    go(focused, "mail.exe")
    assert focused.log.messages("debug") == [FOCUS_FAILED]
    focused.profile_manager.lookup_error = None
    go(focused, "code.exe")
    assert focused.profile_manager.lookups == ["code.exe", "mail.exe"]
    go(focused, "mail.exe")
    assert settings(focused.synth) == ("amy", 50, 10)


def test_a_failed_switch_on_a_reloaded_synth_is_retried_in_the_same_app(focused):
    go(focused, "code.exe")
    focused.use_synth(rate=70)
    focused.profile_manager.lookup_error = RuntimeError("config broken")
    go(focused, "code.exe")
    focused.profile_manager.lookup_error = None
    go(focused, "code.exe")
    assert settings(focused.synth) == ("bob", 80, 40)


def test_a_non_text_app_name_is_swallowed(focused):
    go(focused, None)
    assert focused.log.messages("debug") == [FOCUS_FAILED]


def test_next_handler_errors_propagate(focused):
    def broken():
        raise RuntimeError("downstream")

    with pytest.raises(RuntimeError, match="downstream"):
        focused.instance.event_gainFocus(object(), broken)
