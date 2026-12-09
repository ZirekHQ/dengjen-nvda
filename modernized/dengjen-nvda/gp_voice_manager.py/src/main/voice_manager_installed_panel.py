"""The Installed page of the voice manager (RULE-069, RULE-062)."""

import operator
import shutil
import threading
from pathlib import Path

import addonHandler
import gui
import synthDriverHandler
import wx
from logHandler import log
from wx.adv import CommandLinkButton

addonHandler.initTranslation()

from . import (
    DengjenGrpcBackend,
    DengjenTextToSpeechSystem,
    voice_migration,
)
from . import voice_manager_logic as logic
from .components import ColumnDefn, ImmutableObjectListView
from .sized_controls import SizedPanel
from .voice_manager_local_install import install_voice_from_local_file


class InstalledDengjenVoicesPanel(SizedPanel):
    """Lists installed voices; implements RULE-069 (removal) and the local and Sonata installs."""

    def __init__(self, parent):
        super().__init__(parent, -1)
        self._populated = threading.Event()

        wx.StaticText(self, -1, _("Installed voices"))
        self.voices_list = ImmutableObjectListView(
            self,
            -1,
            columns=[
                ColumnDefn(_("Name"), "left", 30, logic.installed_voice_display_name),
                ColumnDefn(
                    _("Quality"),
                    "center",
                    30,
                    lambda v: v.properties.get("quality", "").title(),
                ),
                ColumnDefn(_("Language"), "right", 20, operator.attrgetter("language")),
            ],
        )
        self.buttons_panel = SizedPanel(self, -1)
        self.buttons_panel.SetSizerType("horizontal")
        self.model_card_button = wx.Button(
            self.buttons_panel, -1, _("&Voice model card...")
        )
        self.remove_voice_button = wx.Button(
            self.buttons_panel, -1, _("&Remove voice...")
        )
        add_voice_button = CommandLinkButton(
            self,
            -1,
            _("&Install from local file"),
            _(
                "Install a voice from a local archive.\n"
                "The archive contains the voice model and configuration.\n"
                "The archive should have a (.tar.gz) file extension."
            ),
        )
        self.import_voices_button = CommandLinkButton(
            self,
            -1,
            _("Import voices from &Sonata"),
            _(
                "Copy voices you downloaded with the Sonata Neural Voices add-on.\n"
                "The originals are left in place, so Sonata keeps working."
            ),
        )
        self.import_voices_button.Hide()
        self.Bind(wx.EVT_BUTTON, self.on_model_card, self.model_card_button)
        self.Bind(wx.EVT_BUTTON, self.on_remove_voice, self.remove_voice_button)
        self.Bind(wx.EVT_BUTTON, self._on_install_voice_from_tar, add_voice_button)
        self.Bind(wx.EVT_BUTTON, self._on_import_voices, self.import_voices_button)

    def update_voices_list(self, set_focus=False, invalidate_synth_voices_cache=False):
        voices = list(
            DengjenTextToSpeechSystem.load_all_voices_from_nvda_config_dir(
                DengjenGrpcBackend()
            )
        )
        state = logic.installed_list_state(voices, synthDriverHandler.getSynth().name)
        self.import_voices_button.Show(bool(voice_migration.importable_voice_keys()))
        self.Layout()
        self.buttons_panel.Enable(state.buttons_enabled)
        self.voices_list.set_objects(voices, set_focus=set_focus)
        if state.is_dengjen_synth:
            self.remove_voice_button.Enable(state.remove_enabled)
            if invalidate_synth_voices_cache:
                _reload_synth()

    def populate_list(self):
        if self._populated.is_set():
            return
        self.update_voices_list()
        self._populated.set()

    def invalidate_cache(self):
        self._populated.clear()

    def on_model_card(self, event):
        selected = self.voices_list.get_selected()
        if selected is None:
            self.voices_list.set_focused_item(0)
            return
        model_card = Path(selected.location) / "MODEL_CARD"
        if model_card.exists():
            gui.messageBox(
                logic.sanitize_model_card(model_card.read_text(encoding="utf-8")),
                _("Model card"),
                style=wx.ICON_INFORMATION,
            )
        else:
            gui.messageBox(
                _("Model card information is unavailable for this voice"),
                _("Not found"),
                style=wx.ICON_WARNING,
            )

    def on_remove_voice(self, event):
        selected = self.voices_list.get_selected()
        if selected is None:
            self.voices_list.set_focused_item(0)
            return
        synth = synthDriverHandler.getSynth()
        if logic.is_active_voice(synth.name, synth.voice, selected.key):
            gui.messageBox(
                _("You cannot remove the currently active voice!"),
                _("Error"),
                style=wx.ICON_ERROR,
            )
            return
        answer = gui.messageBox(
            _("Do you want to remove this voice?\nVoice: {name}").format(
                name=selected.key
            ),
            _("Remove voice?"),
            style=wx.YES_NO | wx.ICON_WARNING,
        )
        if answer == wx.YES:
            self._remove_voice_directory(selected.location)

    def _remove_voice_directory(self, location):
        try:
            shutil.rmtree(location)
        except Exception:
            log.exception("Failed to remove voice directory")
            gui.messageBox(
                _("Failed to remove voice.\nSee NVDA's log for more details."),
                _("Failed"),
                style=wx.ICON_WARNING,
            )
            return
        gui.messageBox(
            _("Voice removed successfully."), _("Done"), style=wx.ICON_INFORMATION
        )
        self.update_voices_list(set_focus=True, invalidate_synth_voices_cache=True)

    def _on_import_voices(self, event):
        voice_keys = voice_migration.importable_voice_keys()
        if not voice_keys:
            self.update_voices_list()
            return
        answer = gui.messageBox(
            _(
                "Copy the following voices from the Sonata Neural Voices add-on?\n"
                "{voices}\n\n"
                "The originals are left in place, so Sonata keeps working. This "
                "needs as much free disk space as the voices take up."
            ).format(voices="\n".join(voice_keys)),
            _("Import voices from Sonata?"),
            style=wx.YES_NO | wx.ICON_QUESTION,
        )
        if answer != wx.YES:
            return
        self._copy_sonata_voices()
        self.update_voices_list(set_focus=True, invalidate_synth_voices_cache=True)

    def _copy_sonata_voices(self):
        try:
            copied = voice_migration.copy_voices_from_old_dir()
        except OSError as exc:
            log.exception("Failed to import voices from the Sonata add-on")
            gui.messageBox(
                _(
                    "Failed to import voices.\n\n{detail}\n\n"
                    "See NVDA's log for more details."
                ).format(detail=str(exc) or type(exc).__name__),
                _("Import failed"),
                style=wx.ICON_ERROR,
                parent=gui.mainFrame,
            )
            return
        gui.messageBox(
            _("The following voices were imported:\n{voices}").format(
                voices="\n".join(copied)
            ),
            _("Voices imported"),
            style=wx.ICON_INFORMATION,
        )

    def _on_install_voice_from_tar(self, event):
        install_voice_from_local_file(
            on_installed=self._on_voice_installed_from_local_file
        )

    def _on_voice_installed_from_local_file(self, voice_key):
        self.update_voices_list(set_focus=True, invalidate_synth_voices_cache=True)


def _reload_synth() -> None:
    synth = synthDriverHandler.getSynth()
    synth.terminate()
    synth.__init__()
