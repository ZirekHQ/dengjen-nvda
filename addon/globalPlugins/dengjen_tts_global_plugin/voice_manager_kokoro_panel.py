"""The Kokoro page of the voice manager."""

import addonHandler
import wx

addonHandler.initTranslation()

from . import japanese_dictionary_download, model_catalog
from .sized_controls import SizedPanel


def _install_status(installed: bool) -> str:
    return _("Already installed") if installed else _("Not installed")


class KokoroVoicesPanel(SizedPanel):
    """Installs the single multilingual Kokoro voice and the Japanese dictionary."""

    def __init__(self, parent):
        super().__init__(parent, -1)
        self._catalog = next(
            c for c in model_catalog.AVAILABLE_CATALOGS if c.model_type == "kokoro"
        )
        wx.StaticText(
            self,
            -1,
            _(
                "Kokoro is a single multilingual voice with 54 presets, "
                "installed as one unit. After installing, choose a preset "
                "from NVDA's Speaker setting."
            ),
        )
        self.install_btn = wx.Button(self, -1, _("&Install Kokoro voice"))
        self.status_label = wx.StaticText(self, -1, "")
        self.Bind(wx.EVT_BUTTON, self.on_install, self.install_btn)
        wx.StaticText(
            self,
            -1,
            _(
                "The Japanese presets (jf_ and jm_) need a dictionary. "
                "It is a {size_mb} MB download and takes effect after restarting NVDA."
            ).format(
                size_mb=round(japanese_dictionary_download.EXPECTED_SIZE / 1_000_000)
            ),
        )
        self.dictionary_btn = wx.Button(self, -1, _("Install &Japanese dictionary"))
        self.dictionary_status_label = wx.StaticText(self, -1, "")
        self.Bind(wx.EVT_BUTTON, self.on_install_dictionary, self.dictionary_btn)

    def populate_list(self, force_online=False):
        if not self:
            return
        installed = self._catalog.is_installed()
        self.install_btn.Enable(not installed)
        self.status_label.SetLabel(_install_status(installed))
        dictionary_installed = self._dictionary_catalog().is_installed()
        self.dictionary_btn.Enable(not dictionary_installed)
        self.dictionary_status_label.SetLabel(_install_status(dictionary_installed))

    @staticmethod
    def _dictionary_catalog():
        return japanese_dictionary_download.JapaneseDictionaryCatalog()

    def invalidate_cache(self):
        """No fetched list to clear: `is_installed()` always re-checks the disk."""

    def on_install(self, event):
        def success_callback():
            self.Parent._invalidate_pages_voice_cache()
            wx.CallAfter(self.populate_list)

        self._catalog.install(success_callback)

    def on_install_dictionary(self, event):
        self.dictionary_btn.Disable()

        def refresh():
            wx.CallAfter(self.populate_list)

        self._dictionary_catalog().install(refresh, refresh)
