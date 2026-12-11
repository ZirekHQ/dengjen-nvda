"""Approved RULE-039 fixes. Every case must pass on the new code and fail on the legacy one."""

import json

import pytest
import wx
from support import click, fill, press_ok, rows, submit, voices

pytestmark = pytest.mark.intended_change

AMY = "en_US-amy-low"
GONE = "en_US-gone-low"
GONE_LABEL = f"{GONE} (not installed)"
RESERVED = "The application name cannot start with two underscores."
RESERVED_NAMES = ["__x", "  __Firefox  ", "__"]
VALID = {"model_type": "kokoro", "name": "heart", "language": "en_US"}


def folder(root, name, voice_json=None):
    (root / name).mkdir(parents=True)
    if voice_json is not None:
        (root / name / "voice.json").write_text(voice_json, encoding="utf-8")


def reserved_box(parent):
    return [(RESERVED, "Error", wx.OK | wx.ICON_ERROR, parent)]


@pytest.mark.parametrize("typed", RESERVED_NAMES)
def test_rule039_reserved_name_on_add_shows_error_and_stays_open(env, typed):
    dlg = env.list_dialog()
    click(dlg.add_btn)
    child = env.modals[-1][0]
    assert not submit(env, name=typed, rate="40")
    assert env.boxes == reserved_box(child)
    assert env.manager.calls == []


@pytest.mark.parametrize("typed", RESERVED_NAMES)
def test_rule039_reserved_name_on_edit_leaves_the_old_profile(env, typed):
    env.use_dengjen_voices(AMY)
    dlg = env.list_dialog({"firefox": {"voice": AMY, "rate": 65}})
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    child = env.modals[-1][0]
    assert not submit(env, name=typed)
    assert env.boxes == reserved_box(child)
    assert env.manager.calls == []
    assert env.manager.profiles == {"firefox": {"voice": AMY, "rate": 65}}
    assert rows(dlg.list_ctrl) == [("firefox", AMY, "65")]


def test_rule039_rename_keeps_variant_and_speaker(env):
    env.use_dengjen_voices(AMY)
    old = {"voice": AMY, "rate": 40, "variant": "fast", "speaker": "speaker-1"}
    dlg = env.list_dialog({"firefox": dict(old)})
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    assert submit(env, name="waterfox")
    assert env.manager.profiles == {"waterfox": old}


def test_rule039_rename_onto_existing_name_carries_variant_and_speaker(env):
    env.box_result = wx.YES
    dlg = env.list_dialog(
        {
            "firefox": {"variant": "fast", "speaker": "speaker-1"},
            "slack": {"variant": "standard", "speaker": "speaker-2"},
        }
    )
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    assert submit(env, name="slack")
    assert env.manager.profiles == {
        "slack": {"variant": "fast", "speaker": "speaker-1"}
    }


def test_rule039_unlisted_saved_voice_is_shown_selected_and_kept(env):
    env.use_dengjen_voices(AMY)
    dlg = env.edit_dialog("calc", {"voice": GONE})
    assert voices(dlg)[0] == ""
    assert sorted(voices(dlg)) == ["", AMY, GONE_LABEL]
    assert dlg.voice_choice.GetStringSelection() == GONE_LABEL
    assert press_ok(dlg)
    assert dlg.get_result()[1]["voice"] == GONE


def test_rule039_unlisted_saved_voice_survives_an_edit_of_the_rate(env):
    dlg = env.list_dialog({"calc": {"voice": GONE}})
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    assert submit(env, rate="30")
    assert env.manager.profiles == {"calc": {"voice": GONE, "rate": 30}}


def test_rule039_unlisted_saved_voice_can_still_be_cleared_or_replaced(env):
    env.use_dengjen_voices(AMY)
    dlg = env.edit_dialog("calc", {"voice": GONE})
    assert GONE_LABEL in voices(dlg)
    fill(dlg, voice=AMY)
    assert press_ok(dlg)
    assert dlg.get_result()[1]["voice"] == AMY


@pytest.mark.parametrize(
    "name",
    [".downloads", "random", "one-two", "a-b-c-d", "en_US-half-low.importing"],
)
def test_rule039_fallback_skips_folders_the_driver_would_not_load(env, name):
    folder(env.piper_dir, name)
    folder(env.piper_dir, AMY)
    assert voices(env.edit_dialog()) == ["", AMY]


def test_rule039_fallback_skips_importing_folder_even_with_valid_sidecar(env):
    folder(env.kokoro_dir, "af_heart.importing", json.dumps(VALID))
    assert voices(env.edit_dialog()) == [""]


@pytest.mark.parametrize(
    "voice_json",
    [
        "not json",
        "[]",
        json.dumps({"model_type": "kokoro", "name": "heart"}),
        json.dumps({**VALID, "name": 5}),
        json.dumps({**VALID, "description": None}),
        json.dumps({**VALID, "extra": "field"}),
    ],
)
def test_rule039_fallback_skips_invalid_sidecar_without_three_part_name(
    env, voice_json
):
    folder(env.kokoro_dir, "broken", voice_json)
    folder(env.piper_dir, AMY)
    assert voices(env.edit_dialog()) == ["", AMY]


@pytest.mark.parametrize("typed", ["fast", "5.5", "50%"])
@pytest.mark.parametrize("field", ["rate", "volume", "pitch"])
def test_rule039_a_number_that_is_not_whole_is_refused_and_the_dialog_stays_open(
    env, field, typed
):
    dlg = env.list_dialog({"firefox": {"rate": 60}})
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    assert not submit(env, **{field: typed})
    assert len(env.boxes) == 1
    assert env.manager.profiles == {"firefox": {"rate": 60}}


def test_rule039_rename_onto_an_existing_name_asks_and_keeps_both_on_no(env):
    env.box_result = wx.NO
    dlg = env.list_dialog({"firefox": {"rate": 40}, "waterfox": {"pitch": 10}})
    dlg.list_ctrl.Select(rows(dlg.list_ctrl).index(("firefox", "", "40")))
    click(dlg.edit_btn)
    submit(env, name="waterfox")
    assert len(env.boxes) == 1
    assert env.manager.profiles == {"firefox": {"rate": 40}, "waterfox": {"pitch": 10}}


def test_rule039_rename_onto_an_existing_name_merges_on_yes(env):
    env.box_result = wx.YES
    dlg = env.list_dialog(
        {
            "firefox": {"rate": 65},
            "slack": {
                "voice": "en_US-lessac-medium",
                "pitch": 10,
                "variant": "v2",
                "speaker": "s2",
            },
        }
    )
    dlg.list_ctrl.Select(rows(dlg.list_ctrl).index(("firefox", "", "65")))
    click(dlg.edit_btn)
    submit(env, name="slack")
    assert len(env.boxes) == 1
    assert env.manager.profiles == {
        "slack": {"rate": 65, "variant": "v2", "speaker": "s2"}
    }
    assert rows(dlg.list_ctrl) == [("slack", "", "65")]


def test_rule039_add_onto_an_existing_name_merges_on_yes(env):
    env.box_result = wx.YES
    dlg = env.list_dialog(
        {"firefox": {"voice": AMY, "volume": 70, "variant": "v1", "speaker": "s1"}}
    )
    click(dlg.add_btn)
    assert submit(env, name="FireFox", rate="80")
    assert len(env.boxes) == 1
    assert env.manager.profiles == {
        "firefox": {"rate": 80, "variant": "v1", "speaker": "s1"}
    }
    assert rows(dlg.list_ctrl) == [("firefox", "", "80")]


def test_rule039_add_onto_an_existing_name_asks_and_changes_nothing_on_no(env):
    env.box_result = wx.NO
    dlg = env.list_dialog({"firefox": {"rate": 40}})
    click(dlg.add_btn)
    submit(env, name="firefox", rate="90")
    assert len(env.boxes) == 1
    assert env.manager.profiles == {"firefox": {"rate": 40}}
