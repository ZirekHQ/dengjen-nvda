"""Install a voice from a local archive, independent of the voice manager dialog."""

import functools
from collections.abc import Callable

import addonHandler
import gui
import wx
from logHandler import log

addonHandler.initTranslation()

from . import DENGJEN_VOICES_DIR, voice_download


def install_voice_from_local_file(
    on_installed: Callable[[str], None] | None = None,
) -> None:
    """Prompt for a voice archive and install it.

    `on_installed(voice_key)` runs after a successful install. Cancellation, a declined
    replacement and failures are handled here.
    """
    dialog = wx.FileDialog(
        parent=gui.mainFrame,
        message=_("Choose voice archive file "),
        defaultDir=wx.GetUserHome(),
        wildcard=(
            _("Tar archives (*.tar.gz, *.tgz)")
            + "|*.tar.gz;*.tgz|"
            + _("All files")
            + "|*.*"
        ),
        style=wx.FD_OPEN,
    )
    gui.runScriptModalDialog(
        dialog, functools.partial(_process_voice_archive, dialog, on_installed)
    )


def _confirm_replace(voice_key: str) -> bool:
    """RULE-062: replacing an installed voice needs a yes."""
    answer = gui.messageBox(
        _("Voice {voice} is already installed. Replace it?").format(voice=voice_key),
        _("Replace voice?"),
        style=wx.YES_NO | wx.ICON_QUESTION,
        parent=gui.mainFrame,
    )
    return answer == wx.YES


def _process_voice_archive(dialog, on_installed, result) -> None:
    if result != wx.ID_OK:
        return
    filepath = dialog.GetPath().strip()
    if not filepath:
        return
    try:
        voice_key = voice_download.install_voice_from_tar_archive(
            filepath, DENGJEN_VOICES_DIR, confirm_replace=_confirm_replace
        )
    except voice_download.ReplaceDeclinedError:
        return
    except Exception as exc:
        log.error("Failed to install voice from archive", exc_info=True)
        gui.messageBox(
            _(
                "Failed to install voice from archive.\n\n{detail}\n\n"
                "See NVDA's log for more details."
            ).format(detail=str(exc) or type(exc).__name__),
            _("Voice installation failed"),
            style=wx.ICON_ERROR,
            parent=gui.mainFrame,
        )
        return
    gui.messageBox(
        _("Voice {voice} has been installed successfully.").format(voice=voice_key),
        _("Voice installed successfully"),
        style=wx.ICON_INFORMATION,
        parent=gui.mainFrame,
    )
    if on_installed is not None:
        on_installed(voice_key)
