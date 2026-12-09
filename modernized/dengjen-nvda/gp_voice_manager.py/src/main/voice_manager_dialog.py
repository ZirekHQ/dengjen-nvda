"""The voice manager dialog: Installed, Download and Kokoro pages."""

import addonHandler
import gui
import wx

addonHandler.initTranslation()

from .components import SimpleDialog
from .voice_manager_installed_panel import InstalledDengjenVoicesPanel
from .voice_manager_kokoro_panel import KokoroVoicesPanel
from .voice_manager_online_panel import OnlinePiperVoicesPanel

DOWNLOAD_PAGE_INDEX = 1


class DengjenVoiceManagerDialog(SimpleDialog):
    def __init__(self, initial_language=None):
        self._initial_language = initial_language
        super().__init__(gui.mainFrame, title=_("Dengjen voice manager"))
        self.SetSize((500, -1))
        self.CenterOnScreen()

    def addControls(self, parent):
        self.notebookCtrl = wx.Notebook(parent, -1)
        self.notebookCtrl.SetSizerProps(expand=True)
        pages = (
            (_("Installed"), InstalledDengjenVoicesPanel(self.notebookCtrl)),
            (_("Download"), OnlinePiperVoicesPanel(self.notebookCtrl)),
            (_("Kokoro"), KokoroVoicesPanel(self.notebookCtrl)),
        )
        for label, panel in pages:
            panel.SetSizerType("vertical")
            self.notebookCtrl.AddPage(panel, label)
        self.Bind(
            wx.EVT_NOTEBOOK_PAGE_CHANGED, self.onNotebookPageChanged, self.notebookCtrl
        )
        self.notebookCtrl._invalidate_pages_voice_cache = (
            self._invalidate_pages_voice_cache
        )
        if self._initial_language:
            self.notebookCtrl.GetPage(DOWNLOAD_PAGE_INDEX).select_language_family(
                self._initial_language
            )
            self.notebookCtrl.ChangeSelection(DOWNLOAD_PAGE_INDEX)
        self.notebookCtrl.GetCurrentPage().populate_list()

    def getButtons(self, parent):
        sizer = wx.StdDialogButtonSizer()
        sizer.AddButton(wx.Button(self, wx.ID_CANCEL, _("&Close")))
        sizer.Realize()
        return sizer

    def onNotebookPageChanged(self, event):
        self.notebookCtrl.GetPage(event.GetSelection()).populate_list()

    def _invalidate_pages_voice_cache(self):
        for index in range(self.notebookCtrl.GetPageCount()):
            self.notebookCtrl.GetPage(index).invalidate_cache()
