# Copyright (c) 2023 Musharraf Omer
# This file is covered by the GNU General Public License.

"""Start-up voice check: first-run prompt (RULE-040), language offer (RULE-041)."""

import addonHandler
import gui
import languageHandler
import wx
from dengjen_neural_voices._config import DengjenConfig
from logHandler import log

from . import (
    DengjenGrpcBackend,
    DengjenTextToSpeechSystem,
    download_infra,
    language_offer_logic,
    voice_download,
)
from .voice_manager import install_voice_from_local_file

addonHandler.initTranslation()

VOICE_CHECK_DELAY_MS = 3000


def _ask(title, message, labels, icon, on_chosen):
    """Show a Yes/No/Cancel dialog with relabelled buttons without blocking.

    Escape means Cancel, and runScriptModalDialog destroys the dialog.
    """
    dialog = wx.MessageDialog(
        gui.mainFrame, message, title, wx.YES_NO | wx.CANCEL | icon
    )
    dialog.SetYesNoCancelLabels(*labels)
    gui.runScriptModalDialog(dialog, on_chosen)


def _declined_families() -> set:
    offers = DengjenConfig.setdefault("language_offer", {})
    return {family for family, entry in offers.items() if entry["declined"]}


class VoicePrompts:
    """Offers to get a voice once, shortly after NVDA starts."""

    def __init__(self, title, open_manager, get_dengjen_synth):
        self._title = title
        self._open_manager = open_manager
        self._get_dengjen_synth = get_dengjen_synth
        self._manager_opened = False
        self._timer = None

    def schedule(self) -> None:
        self._timer = wx.CallLater(VOICE_CHECK_DELAY_MS, self._check)

    def cancel(self) -> None:
        if self._timer is not None and self._timer.IsRunning():
            self._timer.Stop()

    def manager_opened(self) -> None:
        """Suppress the check: the user is already managing voices."""
        self._manager_opened = True

    def _check(self):
        if self._manager_opened:
            return
        voices = list(
            DengjenTextToSpeechSystem.load_all_voices_from_nvda_config_dir(
                DengjenGrpcBackend()
            )
        )
        if voices:
            self._read_catalog_for_offer(voices)
        else:
            self._ask_first_run()

    def _read_catalog_for_offer(self, installed):
        future = download_infra.THREAD_POOL_EXECUTOR.submit(
            voice_download.get_local_catalog
        )
        future.add_done_callback(
            lambda done: wx.CallAfter(self._offer_language, installed, done)
        )

    def _offer_language(self, installed, future):
        try:
            catalog = future.result()
        except Exception:
            log.debug("Could not read the voice catalog for the offer", exc_info=True)
            return
        family = language_offer_logic.language_to_offer(
            languageHandler.getLanguage(), installed, catalog, _declined_families()
        )
        if family:
            self._ask_language(family)

    def _ask_language(self, family):
        _ask(
            self._title,
            _(
                "No installed Dengjen voice matches NVDA's language, but one is "
                "available to download."
            ),
            (_("&Open voice manager"), _("&Don't ask again"), _("Not &now")),
            wx.ICON_QUESTION,
            lambda answer: self._on_language_answer(family, answer),
        )

    def _on_language_answer(self, family, answer):
        if answer == wx.ID_YES:
            self._open_manager(None, initial_language=family)
        elif answer == wx.ID_NO:
            DengjenConfig["language_offer"][family] = {"declined": True}

    def _ask_first_run(self):
        _ask(
            self._title,
            _(
                "No Dengjen voice was found.\n"
                "You can download a voice online, or install one from a "
                "local archive if you already have one."
            ),
            (_("&Open voice manager"), _("&Install from local file"), _("Not &now")),
            wx.ICON_WARNING,
            self._on_first_run_answer,
        )

    def _on_first_run_answer(self, answer):
        if answer == wx.ID_YES:
            self._open_manager(None)
        elif answer == wx.ID_NO:
            install_voice_from_local_file(on_installed=self._reload_synth)

    def _reload_synth(self, voice_key):
        # SynthDriver.voices is a snapshot taken at construction, so only a re-initialised
        # driver sees the new voice.
        synth = self._get_dengjen_synth()
        if synth is not None:
            synth.terminate()
            synth.__init__()
