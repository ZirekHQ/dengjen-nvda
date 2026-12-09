# Copyright (c) 2023 Musharraf Omer
# This file is covered by the GNU General Public License.

import os
import sys

import addonHandler
import core
import globalPluginHandler
import globalVars
import gui
import synthDriverHandler
import ui
from logHandler import log

addonHandler.initTranslation()


_DIR = os.path.abspath(os.path.dirname(__file__))
_ADDON_ROOT = os.path.abspath(os.path.join(_DIR, os.pardir, os.pardir))
_TTS_MODULE_DIR = os.path.join(_ADDON_ROOT, "synthDrivers")
sys.path.insert(0, _TTS_MODULE_DIR)
try:
    from dengjen_neural_voices import (
        DENGJEN_VOICES_DIR,
        DengjenTextToSpeechSystem,
        aio,
        helpers,
        voice_migration,
    )
    from dengjen_neural_voices.adapters.dengjen_grpc import DengjenGrpcBackend
    from dengjen_neural_voices.adapters.nvda.profile_store import app_profile_manager
finally:
    sys.path.remove(_TTS_MODULE_DIR)
del _DIR, _ADDON_ROOT, _TTS_MODULE_DIR


# Sibling modules import these names from the package.
__all__ = [
    "DENGJEN_VOICES_DIR",
    "DengjenGrpcBackend",
    "DengjenTextToSpeechSystem",
    "aio",
    "helpers",
    "voice_migration",
]

# Imported after `__all__`: these modules import names from this package while it loads.
from . import feedback
from .app_profile_switcher import AppProfileSwitcher
from .profile_dialog import DengjenAppProfileDialog
from .tray_menu import TrayMenu
from .voice_manager import DengjenVoiceManagerDialog
from .voice_prompts import VoicePrompts

ADDON_LABEL = _("Dengjen Neural Voices")


def _get_dengjen_synth():
    synth = synthDriverHandler.getSynth()
    if synth is not None and "dengjen" in synth.name.lower():
        return synth
    return None


def _app_name(obj) -> str:
    app = getattr(obj, "appModule", None)
    return getattr(app, "appName", "").lower() if app else ""


def _toggle_night_mode(synth):
    import tones

    synth.night_mode = not getattr(synth, "night_mode", False)
    if synth.night_mode:
        tones.beep(300, 80)
        ui.message(_("Night mode enabled"))
    else:
        tones.beep(600, 80)
        ui.message(_("Night mode disabled"))


def _disable_in_secure_mode(cls):
    """Return NVDA's inert base plugin on secure screens, where NVDA runs as SYSTEM.

    The secure flag is read once, when the module is imported.
    """
    if globalVars.appArgs.secure:
        return globalPluginHandler.GlobalPlugin
    return cls


@_disable_in_secure_mode
class GlobalPlugin(globalPluginHandler.GlobalPlugin):
    """Connects NVDA's events, scripts and menus to the add-on's features."""

    scriptCategory = ADDON_LABEL

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._app_profiles = AppProfileSwitcher(app_profile_manager)
        self._voice_prompts = VoicePrompts(
            ADDON_LABEL, self.on_manager, _get_dengjen_synth
        )
        core.postNvdaStartup.register(self._voice_prompts.schedule)
        self._menu = TrayMenu(
            self.on_manager,
            self.on_app_profiles,
            self.on_report_bug,
            self.on_request_feature,
        )

    def on_manager(self, event, initial_language=None):
        dialog = DengjenVoiceManagerDialog(initial_language=initial_language)
        gui.runScriptModalDialog(dialog)
        self._voice_prompts.manager_opened()

    def on_app_profiles(self, event):
        try:
            gui.runScriptModalDialog(DengjenAppProfileDialog())
        except Exception:
            log.exception("Failed to open Dengjen app profiles dialog", exc_info=True)

    def on_report_bug(self, event):
        feedback.open_bug_report()

    def on_request_feature(self, event):
        feedback.open_feature_request()

    def script_toggleNightMode(self, gesture):
        synth = _get_dengjen_synth()
        if synth is None:
            ui.message(_("Dengjen is not active"))
        else:
            _toggle_night_mode(synth)

    script_toggleNightMode.__doc__ = _("Toggles Dengjen night mode (soft, quiet audio)")

    def event_gainFocus(self, obj, next_handler):
        try:
            app = _app_name(obj)
            if self._app_profiles.is_new_app(app):
                synth = _get_dengjen_synth()
                if synth is not None:
                    self._app_profiles.focus(app, synth)
        except Exception:
            log.debug("Failed handling focus change for app profile", exc_info=True)
        next_handler()

    def terminate(self):
        try:
            core.postNvdaStartup.unregister(self._voice_prompts.schedule)
        except Exception:
            log.debug(
                "Failed to unregister the post-startup voice check", exc_info=True
            )
        self._voice_prompts.cancel()
        self._menu.remove()
