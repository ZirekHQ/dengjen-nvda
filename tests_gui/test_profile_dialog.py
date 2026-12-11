# Copyright (c) 2026 Musharraf Omer, Ali Ustek, and contributors
# This file is covered by the GNU General Public License.

"""
GUI tests for Dengjen app profile dialogs (profile_dialog.py) against real wxPython.
"""

import sys
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("real wxPython is Windows-only here", allow_module_level=True)

import gui
import wx
from dengjen_neural_voices.adapters.nvda.profile_store import app_profile_manager
from dengjen_tts_global_plugin import profile_dialog
from dengjen_tts_global_plugin.profile_dialog import (
    DengjenAppProfileDialog,
    DengjenEditProfileDialog,
    _available_voice_ids,
)


@pytest.fixture(autouse=True)
def clean_app_profiles(monkeypatch):
    """Ensure app_profile_manager has a clean state for each test."""
    profiles = {}
    monkeypatch.setattr(
        app_profile_manager, "list_profiles", lambda: sorted(profiles.items())
    )
    monkeypatch.setattr(
        app_profile_manager, "get_profile", lambda exe: profiles.get(exe, {})
    )

    def _set_profile(exe, **kwargs):
        profiles[exe] = {k: v for k, v in kwargs.items() if v is not None}

    def _delete_profile(exe):
        profiles.pop(exe, None)

    monkeypatch.setattr(app_profile_manager, "set_profile", _set_profile)
    monkeypatch.setattr(app_profile_manager, "delete_profile", _delete_profile)
    return profiles


class TestAvailableVoiceIds:
    def test_returns_voices_from_active_dengjen_synth(self, monkeypatch):
        import synthDriverHandler

        synth = MagicMock()
        synth.name = "dengjen_neural_voices"
        synth.availableVoices = {
            "en_US-libritts-high": MagicMock(),
            "en_US-amy-low": MagicMock(),
        }
        monkeypatch.setattr(synthDriverHandler, "getSynth", lambda: synth)
        assert _available_voice_ids() == ["en_US-amy-low", "en_US-libritts-high"]

    def test_falls_back_to_disk_scan_when_synth_is_not_dengjen(
        self, tmp_path, monkeypatch
    ):
        import synthDriverHandler

        monkeypatch.setattr(synthDriverHandler, "getSynth", lambda: None)
        v_dir = tmp_path / "piper"
        k_dir = tmp_path / "kokoro"
        v_dir.mkdir()
        k_dir.mkdir()
        (v_dir / "en_US-amy+RT-low").mkdir()
        (k_dir / "en_US-bob-low").mkdir()

        monkeypatch.setattr(profile_dialog, "DENGJEN_VOICES_DIR", str(v_dir))
        monkeypatch.setattr(profile_dialog, "DENGJEN_KOKORO_VOICES_DIR", str(k_dir))

        assert _available_voice_ids() == ["en_US-amy-low", "en_US-bob-low"]


class TestEditProfileDialog:
    def test_dialog_construction_and_defaults(self, nvda_gui):
        dlg = DengjenEditProfileDialog(nvda_gui)
        try:
            assert dlg.exe_ctrl.GetValue() == ""
            assert dlg.rate_ctrl.GetValue() == ""
            assert dlg.volume_ctrl.GetValue() == ""
            assert dlg.pitch_ctrl.GetValue() == ""
            assert dlg.voice_choice.GetSelection() == 0
        finally:
            dlg.Destroy()

    def test_dialog_construction_with_existing_profile(self, nvda_gui, monkeypatch):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", lambda: ["v_test"])
        profile = {"voice": "v_test", "rate": 60, "volume": 80, "pitch": 40}
        dlg = DengjenEditProfileDialog(
            nvda_gui, exe_name="notepad.exe", profile=profile
        )
        try:
            assert dlg.exe_ctrl.GetValue() == "notepad.exe"
            assert dlg.rate_ctrl.GetValue() == "60"
            assert dlg.volume_ctrl.GetValue() == "80"
            assert dlg.pitch_ctrl.GetValue() == "40"
            assert dlg.voice_choice.GetStringSelection() == "v_test"
        finally:
            dlg.Destroy()

    def test_on_ok_shows_error_when_exe_is_empty(self, nvda_gui):
        dlg = DengjenEditProfileDialog(nvda_gui)
        try:
            dlg.exe_ctrl.SetValue("   ")
            evt = wx.CommandEvent(wx.EVT_BUTTON.typeId, wx.ID_OK)
            dlg._on_ok(evt)
            assert gui.messageBox.called
        finally:
            dlg.Destroy()

    def test_on_ok_with_no_voice_selected_saves_no_voice(self, nvda_gui, monkeypatch):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", lambda: ["v_a"])
        dlg = DengjenEditProfileDialog(nvda_gui, "app.exe", {"voice": "v_a"})
        try:
            dlg.voice_choice.SetSelection(wx.NOT_FOUND)
            dlg._on_ok(MagicMock())
            assert dlg.get_result()[1]["voice"] is None
        finally:
            dlg.Destroy()

    def test_on_ok_rejects_a_number_that_is_not_whole(self, nvda_gui):
        dlg = DengjenEditProfileDialog(nvda_gui, "app.exe", {"rate": 60})
        try:
            dlg.rate_ctrl.SetValue("fast")
            evt = wx.CommandEvent(wx.EVT_BUTTON.typeId, wx.ID_OK)
            dlg._on_ok(evt)
            assert gui.messageBox.called
            assert not evt.GetSkipped()
            assert dlg.get_result()[1] == {"rate": 60}
        finally:
            dlg.Destroy()

    def test_on_ok_populates_profile_and_skips(self, nvda_gui, monkeypatch):
        monkeypatch.setattr(
            profile_dialog, "_available_voice_ids", lambda: ["v_sample"]
        )
        dlg = DengjenEditProfileDialog(nvda_gui)
        try:
            dlg.exe_ctrl.SetValue("App.EXE")
            dlg.voice_choice.SetSelection(1)  # v_sample
            dlg.rate_ctrl.SetValue("75")
            dlg.volume_ctrl.SetValue("90")
            dlg.pitch_ctrl.SetValue("55")

            evt = wx.CommandEvent(wx.EVT_BUTTON.typeId, wx.ID_OK)
            dlg._on_ok(evt)

            exe, result = dlg.get_result()
            assert exe == "app.exe"
            assert result == {
                "voice": "v_sample",
                "rate": 75,
                "volume": 90,
                "pitch": 55,
            }
        finally:
            dlg.Destroy()


class TestAppProfileDialog:
    def test_dialog_construction_and_controls(self, nvda_gui):
        dlg = DengjenAppProfileDialog()
        try:
            assert dlg.list_ctrl.GetColumnCount() == 3
            assert dlg.add_btn.GetLabel() == _("&Add...")
            assert dlg.edit_btn.GetLabel() == _("&Edit...")
            assert dlg.delete_btn.GetLabel() == _("&Delete")
        finally:
            dlg.Destroy()

    def test_refresh_list_populates_existing_profiles(
        self, nvda_gui, clean_app_profiles
    ):
        clean_app_profiles["firefox.exe"] = {"voice": "voice_a", "rate": 65}
        clean_app_profiles["notepad.exe"] = {"voice": "voice_b", "rate": None}

        dlg = DengjenAppProfileDialog()
        try:
            assert dlg.list_ctrl.GetItemCount() == 2
            assert dlg.list_ctrl.GetItemText(0, 0) == "firefox.exe"
            assert dlg.list_ctrl.GetItemText(0, 1) == "voice_a"
            assert dlg.list_ctrl.GetItemText(0, 2) == "65"

            assert dlg.list_ctrl.GetItemText(1, 0) == "notepad.exe"
            assert dlg.list_ctrl.GetItemText(1, 1) == "voice_b"
            assert dlg.list_ctrl.GetItemText(1, 2) == ""
        finally:
            dlg.Destroy()

    def test_selected_exe_helper(self, nvda_gui, clean_app_profiles):
        clean_app_profiles["code.exe"] = {"voice": "voice_c"}
        dlg = DengjenAppProfileDialog()
        try:
            assert dlg._selected_exe() is None
            dlg.list_ctrl.Select(0)
            dlg.list_ctrl.Focus(0)
            assert dlg._selected_exe() == "code.exe"
        finally:
            dlg.Destroy()

    def test_on_add_flow(self, nvda_gui, clean_app_profiles, monkeypatch):
        dlg = DengjenAppProfileDialog()
        try:

            def fake_run_script_modal(child_dlg, callback=None):
                child_dlg.exe_ctrl.SetValue("calc.exe")
                child_dlg.rate_ctrl.SetValue("80")
                child_dlg._on_ok(wx.CommandEvent())
                if callback:
                    callback(wx.ID_OK)

            monkeypatch.setattr(gui, "runScriptModalDialog", fake_run_script_modal)

            dlg._on_add(wx.CommandEvent())
            assert "calc.exe" in clean_app_profiles
            assert clean_app_profiles["calc.exe"]["rate"] == 80
            assert dlg.list_ctrl.GetItemCount() == 1
        finally:
            dlg.Destroy()

    def test_on_edit_no_selection_is_noop(self, nvda_gui):
        dlg = DengjenAppProfileDialog()
        try:
            dlg._on_edit(wx.CommandEvent())
            assert not gui.runScriptModalDialog.called
        finally:
            dlg.Destroy()

    def test_on_edit_updates_profile(self, nvda_gui, clean_app_profiles, monkeypatch):
        clean_app_profiles["terminal.exe"] = {"voice": "voice_old", "rate": 50}
        dlg = DengjenAppProfileDialog()
        try:
            dlg.list_ctrl.Select(0)
            dlg.list_ctrl.Focus(0)

            def fake_run_script_modal(child_dlg, callback=None):
                child_dlg.exe_ctrl.SetValue("new_terminal.exe")
                child_dlg.rate_ctrl.SetValue("95")
                child_dlg._on_ok(wx.CommandEvent())
                if callback:
                    callback(wx.ID_OK)

            monkeypatch.setattr(gui, "runScriptModalDialog", fake_run_script_modal)

            dlg._on_edit(wx.CommandEvent())
            assert "terminal.exe" not in clean_app_profiles
            assert "new_terminal.exe" in clean_app_profiles
            assert clean_app_profiles["new_terminal.exe"]["rate"] == 95
        finally:
            dlg.Destroy()

    def test_on_delete_confirmed(self, nvda_gui, clean_app_profiles, monkeypatch):
        clean_app_profiles["slack.exe"] = {"voice": "voice_s"}
        dlg = DengjenAppProfileDialog()
        try:
            dlg.list_ctrl.Select(0)
            dlg.list_ctrl.Focus(0)

            monkeypatch.setattr(gui, "messageBox", MagicMock(return_value=wx.YES))

            dlg._on_delete(wx.CommandEvent())
            assert "slack.exe" not in clean_app_profiles
            assert dlg.list_ctrl.GetItemCount() == 0
        finally:
            dlg.Destroy()

    def test_on_delete_cancelled(self, nvda_gui, clean_app_profiles, monkeypatch):
        clean_app_profiles["slack.exe"] = {"voice": "voice_s"}
        dlg = DengjenAppProfileDialog()
        try:
            dlg.list_ctrl.Select(0)
            dlg.list_ctrl.Focus(0)

            monkeypatch.setattr(gui, "messageBox", MagicMock(return_value=wx.NO))

            dlg._on_delete(wx.CommandEvent())
            assert "slack.exe" in clean_app_profiles
            assert dlg.list_ctrl.GetItemCount() == 1
        finally:
            dlg.Destroy()

    def test_on_delete_with_no_selection_is_noop(self, nvda_gui):
        dlg = DengjenAppProfileDialog()
        try:
            dlg._on_delete(wx.CommandEvent())
            assert not gui.messageBox.called
        finally:
            dlg.Destroy()


class TestApprovedProfileDialogChanges:
    @pytest.mark.parametrize("typed", ["__x", "  __Firefox  ", "__"])
    def test_reserved_name_shows_an_error_and_keeps_the_dialog_open(
        self, nvda_gui, monkeypatch, typed
    ):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", list)
        monkeypatch.setattr(gui, "messageBox", MagicMock())
        dlg = DengjenEditProfileDialog(nvda_gui)
        try:
            dlg.exe_ctrl.SetValue(typed)
            event = MagicMock()
            dlg._on_ok(event)
            message = gui.messageBox.call_args.args[0]
            assert message == _(
                "The application name cannot start with two underscores."
            )
            event.Skip.assert_not_called()
        finally:
            dlg.Destroy()

    def test_rename_keeps_variant_and_speaker(
        self, nvda_gui, clean_app_profiles, monkeypatch
    ):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", list)
        old = {"rate": 40, "variant": "fast", "speaker": "speaker-1"}
        clean_app_profiles["firefox"] = dict(old)
        dlg = DengjenAppProfileDialog()
        try:
            dlg.list_ctrl.Select(0)

            def fake_run_script_modal(child_dlg, callback=None):
                child_dlg.exe_ctrl.SetValue("waterfox")
                child_dlg._on_ok(MagicMock())
                callback(wx.ID_OK)

            monkeypatch.setattr(gui, "runScriptModalDialog", fake_run_script_modal)
            dlg._on_edit(wx.CommandEvent())
            assert clean_app_profiles == {"waterfox": old}
        finally:
            dlg.Destroy()

    def _edit_as(self, dlg, monkeypatch, typed):
        def fake_run_script_modal(child_dlg, callback=None):
            child_dlg.exe_ctrl.SetValue(typed)
            child_dlg._on_ok(MagicMock())
            callback(wx.ID_OK)

        monkeypatch.setattr(gui, "runScriptModalDialog", fake_run_script_modal)
        dlg.list_ctrl.Select(0)
        dlg._on_edit(wx.CommandEvent())

    def test_failed_rename_write_keeps_the_original_profile(
        self, nvda_gui, clean_app_profiles, monkeypatch
    ):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", list)
        clean_app_profiles["firefox"] = {"rate": 40}

        def refuse(exe, **kwargs):
            raise RuntimeError("write refused")

        monkeypatch.setattr(app_profile_manager, "set_profile", refuse)
        dlg = DengjenAppProfileDialog()
        try:
            with pytest.raises(RuntimeError):
                self._edit_as(dlg, monkeypatch, "waterfox")
            assert clean_app_profiles == {"firefox": {"rate": 40}}
        finally:
            dlg.Destroy()

    def test_case_only_rename_keeps_the_profile(
        self, nvda_gui, clean_app_profiles, monkeypatch
    ):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", list)
        clean_app_profiles["firefox"] = {"rate": 40}

        def set_lowercased(exe, **kwargs):
            clean_app_profiles[exe.lower()] = dict(kwargs)

        monkeypatch.setattr(app_profile_manager, "set_profile", set_lowercased)
        dlg = DengjenAppProfileDialog()
        try:
            self._edit_as(dlg, monkeypatch, "FireFox")
            assert list(clean_app_profiles) == ["firefox"]
        finally:
            dlg.Destroy()

    def _add_as(self, dlg, monkeypatch, typed):
        def fake_run_script_modal(child_dlg, callback=None):
            child_dlg.exe_ctrl.SetValue(typed)
            child_dlg.rate_ctrl.SetValue("90")
            child_dlg._on_ok(MagicMock())
            callback(wx.ID_OK)

        monkeypatch.setattr(gui, "runScriptModalDialog", fake_run_script_modal)
        dlg._on_add(wx.CommandEvent())

    def test_rename_onto_an_existing_name_asks_and_keeps_both_on_no(
        self, nvda_gui, clean_app_profiles, monkeypatch
    ):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", list)
        clean_app_profiles["firefox"] = {"rate": 40}
        clean_app_profiles["waterfox"] = {"pitch": 10}
        monkeypatch.setattr(gui, "messageBox", MagicMock(return_value=wx.NO))
        dlg = DengjenAppProfileDialog()
        try:
            self._edit_as(dlg, monkeypatch, "waterfox")
            assert clean_app_profiles == {
                "firefox": {"rate": 40},
                "waterfox": {"pitch": 10},
            }
        finally:
            dlg.Destroy()

    def test_rename_onto_an_existing_name_merges_on_yes(
        self, nvda_gui, clean_app_profiles, monkeypatch
    ):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", list)
        clean_app_profiles["firefox"] = {"rate": 40}
        clean_app_profiles["waterfox"] = {"pitch": 10}
        monkeypatch.setattr(gui, "messageBox", MagicMock(return_value=wx.YES))
        dlg = DengjenAppProfileDialog()
        try:
            self._edit_as(dlg, monkeypatch, "waterfox")
            assert list(clean_app_profiles) == ["waterfox"]
        finally:
            dlg.Destroy()

    def test_add_onto_an_existing_name_asks_and_changes_nothing_on_no(
        self, nvda_gui, clean_app_profiles, monkeypatch
    ):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", list)
        clean_app_profiles["firefox"] = {"rate": 40}
        monkeypatch.setattr(gui, "messageBox", MagicMock(return_value=wx.NO))
        dlg = DengjenAppProfileDialog()
        try:
            self._add_as(dlg, monkeypatch, "firefox")
            assert clean_app_profiles == {"firefox": {"rate": 40}}
        finally:
            dlg.Destroy()

    def test_add_with_a_new_name_does_not_ask(
        self, nvda_gui, clean_app_profiles, monkeypatch
    ):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", list)
        monkeypatch.setattr(gui, "messageBox", MagicMock())
        dlg = DengjenAppProfileDialog()
        try:
            self._add_as(dlg, monkeypatch, "firefox")
            assert list(clean_app_profiles) == ["firefox"]
            assert not gui.messageBox.called
        finally:
            dlg.Destroy()

    def test_saved_voice_missing_from_the_list_stays_listed_marked_and_selected(
        self, nvda_gui, monkeypatch
    ):
        monkeypatch.setattr(profile_dialog, "_available_voice_ids", lambda: ["a"])
        dlg = DengjenEditProfileDialog(nvda_gui, "calc", {"voice": "gone"})
        try:
            assert dlg.voice_choice.GetStrings() == ["", "a", "gone (not installed)"]
            assert dlg.voice_choice.GetStringSelection() == "gone (not installed)"
            dlg._on_ok(MagicMock())
            assert dlg.get_result()[1]["voice"] == "gone"
        finally:
            dlg.Destroy()
