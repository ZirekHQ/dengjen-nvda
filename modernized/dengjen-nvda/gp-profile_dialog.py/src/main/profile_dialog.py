# Copyright (c) 2026 Musharraf Omer, Ali Ustek, and contributors
# This file is covered by the GNU General Public License.

"""Dialogs for managing per-application Dengjen voice profiles (RULE-039)."""

import os
import sys
from collections.abc import Mapping
from typing import Any

import addonHandler
import gui
import synthDriverHandler
import wx

addonHandler.initTranslation()

_DIR = os.path.abspath(os.path.dirname(__file__))
_ADDON_ROOT = os.path.abspath(os.path.join(_DIR, os.pardir, os.pardir))
_TTS_MODULE_DIR = os.path.join(_ADDON_ROOT, "synthDrivers")
if _TTS_MODULE_DIR not in sys.path:
    sys.path.insert(0, _TTS_MODULE_DIR)

from dengjen_neural_voices.adapters.nvda.profile_store import app_profile_manager
from dengjen_neural_voices.const import DENGJEN_KOKORO_VOICES_DIR, DENGJEN_VOICES_DIR

from .components import SimpleDialog
from .profile_dialog_logic import (
    field_text,
    installed_voice_ids,
    is_percent_text,
    is_reserved_app_name,
    normalize_app_name,
    parse_percent,
    settings_to_carry_over,
    voice_choices,
)
from .sized_controls import SizedPanel


def _available_voice_ids() -> list[str]:
    """Ask the active Dengjen synth, else scan the disk so no backend is started."""
    synth = synthDriverHandler.getSynth()
    if (
        synth is not None
        and "dengjen" in synth.name.lower()
        and hasattr(synth, "availableVoices")
    ):
        return sorted(synth.availableVoices.keys())
    return installed_voice_ids((DENGJEN_VOICES_DIR, DENGJEN_KOKORO_VOICES_DIR))


def _text_field(parent: wx.Window, label: str, value: str) -> wx.TextCtrl:
    wx.StaticText(parent, label=label)
    control = wx.TextCtrl(parent, value=value)
    control.SetSizerProps(expand=True)
    return control


def _show_error(message: str, parent: wx.Window) -> None:
    gui.messageBox(message, _("Error"), wx.OK | wx.ICON_ERROR, parent)


class DengjenEditProfileDialog(SimpleDialog):
    """Dialog for creating or editing a single app profile."""

    def __init__(
        self,
        parent: wx.Window,
        exe_name: str = "",
        profile: Mapping[str, Any] | None = None,
    ) -> None:
        self._exe_name = exe_name
        self._profile = profile or {}
        self._saved_voice = self._profile.get("voice") or ""
        self._installed_voices = _available_voice_ids()
        self._voice_choices = voice_choices(self._installed_voices, self._saved_voice)
        super().__init__(parent, title=_("Edit App Profile"))

    def addControls(self, parent: wx.Window) -> None:
        parent.SetSizerType("form")
        self.exe_ctrl = _text_field(
            parent, _("Application name (e.g. firefox):"), self._exe_name
        )
        self.voice_choice = self._voice_field(parent)
        self.rate_ctrl = self._number_field(
            parent, _("Rate (0-100, blank=default):"), "rate"
        )
        self.volume_ctrl = self._number_field(
            parent, _("Volume (0-100, blank=default):"), "volume"
        )
        self.pitch_ctrl = self._number_field(
            parent, _("Pitch (0-100, blank=default):"), "pitch"
        )

    def _voice_field(self, parent: wx.Window) -> wx.Choice:
        wx.StaticText(parent, label=_("Voice:"))
        control = wx.Choice(parent, choices=self._voice_labels())
        control.SetSizerProps(expand=True)
        control.SetSelection(self._voice_choices.index(self._saved_voice))
        return control

    def _voice_labels(self) -> list[str]:
        gone = self._saved_voice and self._saved_voice not in self._installed_voices
        return [
            _("{voice} (not installed)").format(voice=voice)
            if gone and voice == self._saved_voice
            else voice
            for voice in self._voice_choices
        ]

    def _number_field(self, parent: wx.Window, label: str, key: str) -> wx.TextCtrl:
        return _text_field(parent, label, field_text(self._profile.get(key)))

    def getButtons(self, parent: wx.Window) -> wx.StdDialogButtonSizer:
        btnsizer = wx.StdDialogButtonSizer()
        ok_btn = wx.Button(self, wx.ID_OK, _("OK"))
        ok_btn.SetDefault()
        btnsizer.AddButton(ok_btn)
        btnsizer.AddButton(wx.Button(self, wx.ID_CANCEL, _("Cancel")))
        btnsizer.Realize()
        ok_btn.Bind(wx.EVT_BUTTON, self._on_ok)
        return btnsizer

    def _on_ok(self, event: wx.CommandEvent) -> None:
        name = normalize_app_name(self.exe_ctrl.GetValue())
        if not name:
            _show_error(_("Please enter an application name."), self)
            return
        if is_reserved_app_name(name):
            _show_error(
                # Translators: shown when a voice profile application name is not allowed.
                _("The application name cannot start with two underscores."),
                self,
            )
            return
        if not self._numbers_are_valid():
            _show_error(
                # Translators: shown when rate, volume or pitch is not a whole number.
                _("Rate, volume and pitch must be whole numbers, or empty."),
                self,
            )
            return
        self._exe_name = name
        self._profile = self._entered_settings()
        event.Skip()

    def _numbers_are_valid(self) -> bool:
        fields = (self.rate_ctrl, self.volume_ctrl, self.pitch_ctrl)
        return all(is_percent_text(field.GetValue()) for field in fields)

    def _entered_settings(self) -> dict[str, Any]:
        return {
            "voice": self._selected_voice(),
            "rate": parse_percent(self.rate_ctrl.GetValue()),
            "volume": parse_percent(self.volume_ctrl.GetValue()),
            "pitch": parse_percent(self.pitch_ctrl.GetValue()),
        }

    def _selected_voice(self) -> str | None:
        index = self.voice_choice.GetSelection()
        return self._voice_choices[index] or None if index != wx.NOT_FOUND else None

    def get_result(self) -> tuple[str, Mapping[str, Any]]:
        return self._exe_name, self._profile


class DengjenAppProfileDialog(SimpleDialog):
    """Main dialog listing all app profiles with Add / Edit / Delete."""

    def __init__(self) -> None:
        super().__init__(gui.mainFrame, title=_("Dengjen App Profiles"))
        self.SetSize((520, 420))
        self.CenterOnScreen()

    def addControls(self, parent: wx.Window) -> None:
        parent.SetSizerType("vertical")
        description = wx.StaticText(
            parent,
            label=_(
                "Configure per-application voice settings.\n"
                "Dengjen will automatically switch to the saved profile\n"
                "when the specified application gains focus."
            ),
        )
        description.SetSizerProps(expand=True)
        self.list_ctrl = self._profile_list(parent)
        self._add_action_buttons(parent)
        self._refresh_list()

    def _profile_list(self, parent: wx.Window) -> wx.ListCtrl:
        control = wx.ListCtrl(parent, style=wx.LC_REPORT | wx.BORDER_SUNKEN)
        control.InsertColumn(0, _("Application"), width=160)
        control.InsertColumn(1, _("Voice"), width=200)
        control.InsertColumn(2, _("Rate"), width=60)
        control.SetSizerProps(expand=True, proportion=1)
        control.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_edit)
        return control

    def _add_action_buttons(self, parent: wx.Window) -> None:
        panel = SizedPanel(parent, -1)
        panel.SetSizerType("horizontal")
        panel.SetSizerProps(expand=True)
        self.add_btn = wx.Button(panel, label=_("&Add..."))
        self.edit_btn = wx.Button(panel, label=_("&Edit..."))
        self.delete_btn = wx.Button(panel, label=_("&Delete"))
        self.add_btn.Bind(wx.EVT_BUTTON, self._on_add)
        self.edit_btn.Bind(wx.EVT_BUTTON, self._on_edit)
        self.delete_btn.Bind(wx.EVT_BUTTON, self._on_delete)

    def getButtons(self, parent: wx.Window) -> wx.StdDialogButtonSizer:
        btnsizer = wx.StdDialogButtonSizer()
        btnsizer.AddButton(wx.Button(self, wx.ID_CANCEL, _("&Close")))
        btnsizer.Realize()
        return btnsizer

    def _refresh_list(self) -> None:
        self.list_ctrl.DeleteAllItems()
        for name, profile in app_profile_manager.list_profiles():
            row = self.list_ctrl.InsertItem(self.list_ctrl.GetItemCount(), name)
            self.list_ctrl.SetItem(row, 1, profile.get("voice") or "")
            self.list_ctrl.SetItem(row, 2, field_text(profile.get("rate")))

    def _selected_exe(self) -> str | None:
        row = self.list_ctrl.GetFirstSelected()
        return None if row == -1 else self.list_ctrl.GetItemText(row, 0)

    def _open_editor(
        self,
        old_name: str | None = None,
        old_profile: Mapping[str, Any] | None = None,
    ) -> None:
        editor = DengjenEditProfileDialog(
            self, exe_name=old_name or "", profile=old_profile
        )

        def on_done(result: int) -> None:
            if result == wx.ID_OK:
                self._save(*editor.get_result(), old_name, old_profile or {})

        gui.runScriptModalDialog(editor, on_done)

    def _save(
        self,
        name: str,
        settings: Mapping[str, Any],
        old_name: str | None,
        old_profile: Mapping[str, Any],
    ) -> None:
        renamed = old_name is not None and name.lower() != old_name.lower()
        if (renamed or old_name is None) and not self._confirm_merge(name):
            return
        if renamed:
            settings = {**settings_to_carry_over(old_profile), **settings}
        app_profile_manager.set_profile(name, **settings)
        if renamed:
            app_profile_manager.delete_profile(old_name)
        self._refresh_list()

    def _confirm_merge(self, name: str) -> bool:
        if not app_profile_manager.get_profile(name):
            return True
        answer = gui.messageBox(
            # Translators: asked when a new or renamed profile matches a saved one.
            _(
                "A profile for '{app}' already exists. Merge these settings into it?"
            ).format(app=name),
            _("Confirm"),
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        return answer == wx.YES

    def _on_add(self, event: wx.CommandEvent) -> None:
        self._open_editor()

    def _on_edit(self, event: wx.Event) -> None:
        name = self._selected_exe()
        if name is not None:
            self._open_editor(name, app_profile_manager.get_profile(name))

    def _on_delete(self, event: wx.CommandEvent) -> None:
        name = self._selected_exe()
        if name is None:
            return
        answer = gui.messageBox(
            _("Delete profile for '{app}'?").format(app=name),
            _("Confirm"),
            wx.YES_NO | wx.ICON_QUESTION,
            self,
        )
        if answer == wx.YES:
            app_profile_manager.delete_profile(name)
            self._refresh_list()
