"""DengjenEditProfileDialog: RULE-039 behaviour that both implementations share."""

import pytest
import wx
from support import button, closes, fill, press_ok, voices

AMY = "en_US-amy-low"
LESSAC = "en_US-lessac-medium"
NAME_REQUIRED = "Please enter an application name."


def test_rule039_blank_dialog_has_empty_voice_selected(env):
    env.use_dengjen_voices(AMY)
    dlg = env.edit_dialog()
    assert dlg.GetTitle() == "Edit App Profile"
    assert dlg.GetParent() is env.frame
    assert dlg.exe_ctrl.GetValue() == ""
    assert dlg.rate_ctrl.GetValue() == ""
    assert dlg.volume_ctrl.GetValue() == ""
    assert dlg.pitch_ctrl.GetValue() == ""
    assert dlg.voice_choice.GetSelection() == 0
    assert dlg.voice_choice.GetStringSelection() == ""
    assert dlg.get_result() == ("", {})


def test_rule039_each_control_follows_its_label(env):
    dlg = env.edit_dialog()
    children = list(dlg.exe_ctrl.GetParent().GetChildren())
    assert [c.GetLabel() for c in children[0::2]] == [
        "Application name (e.g. firefox):",
        "Voice:",
        "Rate (0-100, blank=default):",
        "Volume (0-100, blank=default):",
        "Pitch (0-100, blank=default):",
    ]
    assert [c.GetId() for c in children[1::2]] == [
        dlg.exe_ctrl.GetId(),
        dlg.voice_choice.GetId(),
        dlg.rate_ctrl.GetId(),
        dlg.volume_ctrl.GetId(),
        dlg.pitch_ctrl.GetId(),
    ]


def test_rule039_ok_is_the_default_button_beside_cancel(env):
    dlg = env.edit_dialog()
    ok = button(dlg, wx.ID_OK)
    assert ok.GetLabel() == "OK"
    assert button(dlg, wx.ID_CANCEL).GetLabel() == "Cancel"
    assert dlg.GetDefaultItem().GetId() == wx.ID_OK


def test_rule039_cancel_closes_without_validating(env):
    dlg = env.edit_dialog()
    assert closes(dlg, wx.ID_CANCEL)
    assert env.boxes == []


def test_rule039_existing_values_are_prefilled(env):
    env.use_dengjen_voices(LESSAC, AMY)
    profile = {"voice": LESSAC, "rate": 60, "volume": 80, "pitch": 40}
    dlg = env.edit_dialog("Notepad", profile)
    assert dlg.exe_ctrl.GetValue() == "Notepad"
    assert dlg.voice_choice.GetStringSelection() == LESSAC
    assert dlg.rate_ctrl.GetValue() == "60"
    assert dlg.volume_ctrl.GetValue() == "80"
    assert dlg.pitch_ctrl.GetValue() == "40"
    assert dlg.get_result() == ("Notepad", profile)


def test_rule039_zero_is_shown_and_missing_or_none_is_blank(env):
    dlg = env.edit_dialog("notepad", {"rate": 0, "volume": None})
    assert dlg.rate_ctrl.GetValue() == "0"
    assert dlg.volume_ctrl.GetValue() == ""
    assert dlg.pitch_ctrl.GetValue() == ""
    assert dlg.voice_choice.GetSelection() == 0


def test_rule039_dengjen_synth_voices_are_listed_sorted_after_empty(env):
    env.use_dengjen_voices(LESSAC, "en_US-libritts-high", AMY)
    (env.piper_dir / "de_DE-ondisk-low").mkdir(parents=True)
    assert voices(env.edit_dialog()) == [
        "",
        AMY,
        LESSAC,
        "en_US-libritts-high",
    ]


@pytest.mark.parametrize("name", ["DengJen_Neural_Voices", "my_dengjen_fork"])
def test_rule039_synth_name_containing_dengjen_in_any_case_is_used(env, name):
    env.use_dengjen_voices("from-the-synth", name=name)
    assert voices(env.edit_dialog()) == ["", "from-the-synth"]


def test_rule039_dengjen_synth_without_voices_does_not_scan_disk(env):
    env.use_dengjen_voices()
    (env.piper_dir / "de_DE-ondisk-low").mkdir(parents=True)
    assert voices(env.edit_dialog()) == [""]


def test_rule039_other_synth_voices_are_ignored(env):
    env.use_dengjen_voices("espeak-voice", name="espeak")
    (env.piper_dir / "de_DE-ondisk-low").mkdir(parents=True)
    assert voices(env.edit_dialog()) == ["", "de_DE-ondisk-low"]


def test_rule039_dengjen_synth_without_available_voices_scans_disk(env):
    env.use_dengjen_voices()
    del env.synth.availableVoices
    (env.piper_dir / "de_DE-ondisk-low").mkdir(parents=True)
    assert voices(env.edit_dialog()) == ["", "de_DE-ondisk-low"]


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("firefox", "firefox"),
        ("  FireFox  ", "firefox"),
        ("App.EXE", "app.exe"),
        ("My App", "my app"),
        ("_private", "_private"),
        ("a__b", "a__b"),
    ],
)
def test_rule039_ok_trims_and_lowercases_the_name(env, typed, stored):
    dlg = env.edit_dialog()
    fill(dlg, name=typed)
    assert press_ok(dlg)
    assert dlg.get_result() == (
        stored,
        {"voice": None, "rate": None, "volume": None, "pitch": None},
    )
    assert env.boxes == []


def test_rule039_ok_returns_chosen_voice_and_numbers_without_saving(env):
    env.use_dengjen_voices(AMY, LESSAC)
    dlg = env.edit_dialog()
    fill(dlg, name="calc", voice=LESSAC, rate="75", volume="90", pitch="55")
    assert press_ok(dlg)
    assert dlg.get_result() == (
        "calc",
        {"voice": LESSAC, "rate": 75, "volume": 90, "pitch": 55},
    )
    assert env.manager.calls == []


@pytest.mark.parametrize("setting", ["rate", "volume", "pitch"])
@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("", None),
        ("   ", None),
        ("fast", None),
        ("12.5", None),
        ("50%", None),
        ("0", 0),
        ("50", 50),
        (" 75 ", 75),
        ("007", 7),
        ("+7", 7),
        ("1_0", 10),
        ("100", 100),
        ("101", 100),
        ("999999", 100),
        ("-1", 0),
        ("-10", 0),
    ],
)
def test_rule039_numbers_are_clamped_or_unset_without_a_message(
    env, setting, typed, stored
):
    dlg = env.edit_dialog()
    fill(dlg, name="calc", **{setting: typed})
    assert press_ok(dlg)
    assert dlg.get_result()[1][setting] == stored
    assert env.boxes == []


@pytest.mark.parametrize("typed", ["", "   "])
def test_rule039_empty_name_shows_error_and_stays_open(env, typed):
    dlg = env.edit_dialog()
    fill(dlg, name=typed, rate="40")
    assert not press_ok(dlg)
    assert env.boxes == [(NAME_REQUIRED, "Error", wx.OK | wx.ICON_ERROR, dlg)]
    assert dlg.get_result() == ("", {})


def test_rule039_name_can_be_corrected_after_the_error(env):
    dlg = env.edit_dialog()
    assert not press_ok(dlg)
    fill(dlg, name="calc")
    assert press_ok(dlg)
    assert dlg.get_result()[0] == "calc"
    assert len(env.boxes) == 1


def test_rule039_listed_saved_voice_appears_once_and_is_kept(env):
    env.use_dengjen_voices(AMY, LESSAC)
    dlg = env.edit_dialog("calc", {"voice": AMY})
    assert voices(dlg) == ["", AMY, LESSAC]
    assert press_ok(dlg)
    assert dlg.get_result()[1]["voice"] == AMY


def test_rule039_choosing_the_empty_voice_unsets_it(env):
    env.use_dengjen_voices(AMY)
    dlg = env.edit_dialog("calc", {"voice": AMY})
    fill(dlg, voice="")
    assert press_ok(dlg)
    assert dlg.get_result()[1]["voice"] is None
