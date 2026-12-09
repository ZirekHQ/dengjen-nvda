"""DengjenAppProfileDialog: list, add, edit and delete flows (RULE-039)."""

import pytest
import wx
from support import activate_item, button, cancel, click, closes, rows, submit

AMY = "en_US-amy-low"
LESSAC = "en_US-lessac-medium"


def two_profiles():
    return {
        "firefox": {"voice": AMY, "rate": 65, "volume": 70, "pitch": 30},
        "slack": {"voice": LESSAC},
    }


@pytest.fixture
def env(env):
    env.use_dengjen_voices(AMY, LESSAC)
    return env


def test_rule039_dialog_title_parent_and_size(env):
    dlg = env.list_dialog()
    assert dlg.GetTitle() == "Dengjen App Profiles"
    assert dlg.GetParent() is env.frame
    assert tuple(dlg.GetSize()) == (520, 420)


def test_rule039_description_columns_and_buttons(env):
    dlg = env.list_dialog()
    description = dlg.list_ctrl.GetParent().GetChildren()[0]
    assert description.GetLabel() == (
        "Configure per-application voice settings.\n"
        "Dengjen will automatically switch to the saved profile\n"
        "when the specified application gains focus."
    )
    columns = range(dlg.list_ctrl.GetColumnCount())
    assert [dlg.list_ctrl.GetColumn(i).GetText() for i in columns] == [
        "Application",
        "Voice",
        "Rate",
    ]
    assert [dlg.list_ctrl.GetColumnWidth(i) for i in columns] == [160, 200, 60]
    assert dlg.add_btn.GetLabel() == "&Add..."
    assert dlg.edit_btn.GetLabel() == "&Edit..."
    assert dlg.delete_btn.GetLabel() == "&Delete"


def test_rule039_close_button_closes_the_dialog(env):
    dlg = env.list_dialog()
    close = button(dlg, wx.ID_CANCEL)
    assert close.GetLabel() == "&Close"
    assert closes(dlg, wx.ID_CANCEL)
    assert env.manager.calls == []


def test_rule039_rows_show_name_voice_and_rate(env):
    dlg = env.list_dialog(
        {
            "zed": {"rate": 0},
            "firefox": {"voice": AMY, "rate": 65, "volume": 70},
            "notepad": {"voice": None, "rate": None},
        }
    )
    assert rows(dlg.list_ctrl) == [
        ("firefox", AMY, "65"),
        ("notepad", "", ""),
        ("zed", "", "0"),
    ]


def test_rule039_add_opens_a_blank_edit_dialog_owned_by_the_list(env):
    dlg = env.list_dialog(two_profiles())
    dlg.list_ctrl.Select(0)
    click(dlg.add_btn)
    assert len(env.modals) == 1
    child = env.modals[0][0]
    assert isinstance(child, env.module.DengjenEditProfileDialog)
    assert child.GetParent() is dlg
    assert child.exe_ctrl.GetValue() == ""
    assert child.rate_ctrl.GetValue() == ""
    assert child.voice_choice.GetSelection() == 0


def test_rule039_add_saves_the_profile_and_refreshes_the_list(env):
    dlg = env.list_dialog()
    click(dlg.add_btn)
    assert submit(env, name=" Calc ", voice=AMY, rate="150", volume="x", pitch="20")
    assert env.manager.profiles == {"calc": {"voice": AMY, "rate": 100, "pitch": 20}}
    assert rows(dlg.list_ctrl) == [("calc", AMY, "100")]


def test_rule039_add_cancelled_stores_nothing(env):
    dlg = env.list_dialog()
    click(dlg.add_btn)
    cancel(env, name="calc", rate="40")
    assert env.manager.calls == []
    assert rows(dlg.list_ctrl) == []


def test_rule039_add_with_empty_name_stores_nothing(env):
    dlg = env.list_dialog()
    click(dlg.add_btn)
    assert not submit(env, name="  ", rate="40")
    assert env.manager.calls == []


def test_rule039_add_onto_existing_name_merges_without_asking(env):
    dlg = env.list_dialog(
        {"firefox": {"voice": AMY, "volume": 70, "variant": "v1", "speaker": "s1"}}
    )
    click(dlg.add_btn)
    assert submit(env, name="FireFox", rate="80")
    assert env.manager.profiles == {
        "firefox": {"rate": 80, "variant": "v1", "speaker": "s1"}
    }
    assert env.boxes == []
    assert rows(dlg.list_ctrl) == [("firefox", "", "80")]


@pytest.mark.parametrize("trigger", ["button", "activation"])
def test_rule039_edit_prefills_the_selected_profile(env, trigger):
    dlg = env.list_dialog(two_profiles())
    dlg.list_ctrl.Select(0)
    if trigger == "button":
        click(dlg.edit_btn)
    else:
        activate_item(dlg.list_ctrl, 0)
    assert len(env.modals) == 1
    child = env.modals[0][0]
    assert child.GetParent() is dlg
    assert child.exe_ctrl.GetValue() == "firefox"
    assert child.voice_choice.GetStringSelection() == AMY
    assert child.rate_ctrl.GetValue() == "65"
    assert child.volume_ctrl.GetValue() == "70"
    assert child.pitch_ctrl.GetValue() == "30"


def test_rule039_item_activation_saves_like_edit(env):
    dlg = env.list_dialog(two_profiles())
    dlg.list_ctrl.Select(1)
    activate_item(dlg.list_ctrl, 1)
    assert submit(env, rate="10")
    assert env.manager.profiles["slack"] == {"voice": LESSAC, "rate": 10}


@pytest.mark.parametrize("attr", ["edit_btn", "delete_btn"])
def test_rule039_button_without_selection_does_nothing(env, attr):
    dlg = env.list_dialog(two_profiles())
    click(getattr(dlg, attr))
    assert env.modals == []
    assert env.boxes == []
    assert env.manager.calls == []


def test_rule039_activation_without_selection_does_nothing(env):
    dlg = env.list_dialog(two_profiles())
    activate_item(dlg.list_ctrl, 0)
    assert env.modals == []
    assert env.manager.calls == []


@pytest.mark.parametrize("typed", ["firefox", "  FIREFOX "])
def test_rule039_edit_under_the_same_name_updates_without_deleting(env, typed):
    dlg = env.list_dialog(
        {"firefox": {"voice": AMY, "rate": 65, "variant": "v1", "speaker": "s1"}}
    )
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    assert submit(env, name=typed, rate="", volume="55")
    assert [call for call in env.manager.calls if call[0] == "delete"] == []
    assert env.manager.profiles == {
        "firefox": {"voice": AMY, "volume": 55, "variant": "v1", "speaker": "s1"}
    }
    assert rows(dlg.list_ctrl) == [("firefox", AMY, "")]


def test_rule039_rename_moves_the_profile_and_refreshes(env):
    dlg = env.list_dialog(two_profiles())
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    assert submit(env, name="Waterfox", rate="95")
    assert env.manager.profiles == {
        "waterfox": {"voice": AMY, "rate": 95, "volume": 70, "pitch": 30},
        "slack": {"voice": LESSAC},
    }
    assert rows(dlg.list_ctrl) == [
        ("slack", LESSAC, ""),
        ("waterfox", AMY, "95"),
    ]


def test_rule039_rename_onto_existing_name_merges_without_asking(env):
    dlg = env.list_dialog(
        {
            "firefox": {"rate": 65},
            "slack": {"voice": LESSAC, "pitch": 10, "variant": "v2", "speaker": "s2"},
        }
    )
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    assert submit(env, name="slack")
    assert env.manager.profiles == {
        "slack": {"rate": 65, "variant": "v2", "speaker": "s2"}
    }
    assert env.boxes == []
    assert rows(dlg.list_ctrl) == [("slack", "", "65")]


def test_rule039_edit_cancelled_changes_nothing(env):
    dlg = env.list_dialog(two_profiles())
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    cancel(env, name="waterfox", rate="1")
    assert env.manager.calls == []
    assert env.manager.profiles == two_profiles()


def test_rule039_edit_with_empty_name_keeps_the_old_profile(env):
    dlg = env.list_dialog(two_profiles())
    dlg.list_ctrl.Select(0)
    click(dlg.edit_btn)
    assert not submit(env, name="")
    assert env.manager.calls == []
    assert env.manager.profiles == two_profiles()


def test_rule039_delete_asks_yes_no_then_deletes_and_refreshes(env):
    env.box_result = wx.YES
    dlg = env.list_dialog(two_profiles())
    dlg.list_ctrl.Select(1)
    click(dlg.delete_btn)
    assert env.boxes == [
        (
            "Delete profile for 'slack'?",
            "Confirm",
            wx.YES_NO | wx.ICON_QUESTION,
            dlg,
        )
    ]
    assert env.manager.calls == [("delete", "slack")]
    assert rows(dlg.list_ctrl) == [("firefox", AMY, "65")]


@pytest.mark.parametrize("answer", [wx.NO, wx.CANCEL, wx.OK])
def test_rule039_delete_needs_a_yes(env, answer):
    env.box_result = answer
    dlg = env.list_dialog(two_profiles())
    dlg.list_ctrl.Select(0)
    click(dlg.delete_btn)
    assert len(env.boxes) == 1
    assert env.manager.calls == []
    assert len(rows(dlg.list_ctrl)) == 2


@pytest.mark.parametrize("attr", ["edit_btn", "delete_btn"])
def test_rule039_with_several_selected_only_the_first_is_acted_on(env, attr):
    env.box_result = wx.YES
    dlg = env.list_dialog(two_profiles())
    dlg.list_ctrl.Select(0)
    dlg.list_ctrl.Select(1)
    click(getattr(dlg, attr))
    if attr == "edit_btn":
        assert [d.exe_ctrl.GetValue() for d, _cb in env.modals] == ["firefox"]
    else:
        assert env.manager.calls == [("delete", "firefox")]
