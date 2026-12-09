"""The Download page of the voice manager (RULE-064)."""

import functools
import operator
import threading
import winsound

import addonHandler
import gui
import wx
from logHandler import log

addonHandler.initTranslation()

from . import aio, download_infra, voice_download
from . import voice_manager_logic as logic
from .components import (
    AsyncSnakDialog,
    ColumnDefn,
    ImmutableObjectListView,
    make_sized_static_box,
)
from .sized_controls import SizedPanel
from .voice_manager_preview import play_remote_mp3


class OnlinePiperVoicesPanel(SizedPanel):
    """Lists downloadable Piper voices by language (RULE-064 decides which buttons are enabled)."""

    def __init__(self, parent):
        super().__init__(parent, -1)
        self._populated = threading.Event()
        self.languages = []
        self.lang_to_voices = {}
        self._wanted_family = None
        self._preview_label = _("&Preview")
        self._preview_active = False

        wx.StaticText(self, -1, _("Language"))
        self.language_choice = wx.Choice(self, -1, choices=[])
        wx.StaticText(self, -1, _("Available voices"))
        self.voices_list = ImmutableObjectListView(
            self,
            -1,
            columns=[
                ColumnDefn(_("Name"), "left", 30, operator.attrgetter("name")),
                ColumnDefn(_("Quality"), "center", 30, operator.attrgetter("quality")),
            ],
        )
        self.voices_list.SetSizerProps(expand=True)
        self.buttons_panel = SizedPanel(self, -1)
        self.buttons_panel.SetSizerType("vertical")

        preview_box = make_sized_static_box(self.buttons_panel, _("Preview"))
        preview_box.SetSizerType("horizontal")
        wx.StaticText(preview_box, -1, _("Speaker"))
        self.speaker_choice = wx.Choice(preview_box, -1, choices=[])
        self.preview_btn = wx.Button(preview_box, -1, self._preview_label)
        download_buttons = SizedPanel(self.buttons_panel, -1)
        download_buttons.SetSizerType("horizontal")
        self.download_std_btn = wx.Button(
            download_buttons, -1, _("&Download standard variant")
        )
        self.download_rt_btn = wx.Button(
            download_buttons, -1, _("Download &fast variant")
        )
        refresh_list_btn = wx.Button(self, -1, _("&Refresh voices list"))

        self.Bind(
            wx.EVT_CHOICE, self.on_language_selection_change, self.language_choice
        )
        self.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_voice_selected, self.voices_list)
        self.Bind(wx.EVT_BUTTON, self.on_preview, self.preview_btn)
        self.Bind(wx.EVT_BUTTON, self.on_download, self.download_std_btn)
        self.Bind(wx.EVT_BUTTON, self.on_download_rt, self.download_rt_btn)
        self.Bind(
            wx.EVT_BUTTON,
            lambda e: self.populate_list(force_online=True),
            refresh_list_btn,
        )
        self.speaker_choice.Enable(False)
        self.buttons_panel.Enable(False)

    def populate_list(self, force_online=False):
        if not self or (not force_online and self._populated.is_set()):
            return
        AsyncSnakDialog(
            executor=download_infra.THREAD_POOL_EXECUTOR,
            func=functools.partial(
                voice_download.get_available_voices, force_online=force_online
            ),
            done_callback=self._voice_list_retrieved_callback,
            parent=self,
            message=_("Retrieving voices list. Please wait..."),
            dismiss_callback=lambda: True,
        )

    def _voice_list_retrieved_callback(self, future):
        try:
            result = future.result()
        except Exception:
            log.exception("Failed to retreive voices list")
            wx.CallAfter(
                gui.messageBox,
                _(
                    "Could not retrieve voice list.\nPlease check your connection and try again."
                ),
                _("Error"),
                style=wx.ICON_ERROR,
                parent=gui.mainFrame,
            )
            return
        wx.CallAfter(self.set_voices, result)

    def invalidate_cache(self):
        self._populated.clear()

    def select_language_family(self, family):
        self._wanted_family = family
        self._apply_wanted_family()

    def _apply_wanted_family(self):
        index = logic.first_language_index(self.languages, self._wanted_family)
        if index is None:
            return
        self._wanted_family = None
        self.language_choice.SetSelection(index)
        self._show_language_voices(index)

    def on_language_selection_change(self, event):
        self._show_language_voices(event.GetSelection())

    def _show_language_voices(self, index):
        self.voices_list.Enable(True)
        voices = self.lang_to_voices[self.languages[index]]
        self.voices_list.set_objects(voices, set_focus=False)
        self.voices_list.EnsureVisible(0)
        self.voices_list.Select(0)
        self.voices_list.SetItemState(0, wx.LIST_STATE_FOCUSED, wx.LIST_STATE_FOCUSED)
        self.buttons_panel.Enable(True)
        self.speaker_choice.SetItems([])
        self.speaker_choice.Enable(False)

    def on_voice_selected(self, event):
        self.speaker_choice.SetItems([])
        voice = self.voices_list.get_selected()
        if voice is None:
            return
        state = logic.download_button_state(voice)
        self.download_std_btn.Enable(state.std_enabled)
        self.download_rt_btn.Enable(state.rt_enabled)
        self.speaker_choice.Enable(state.speaker_enabled)
        if state.speaker_enabled:
            self.speaker_choice.SetItems(list(state.speakers))
            self.speaker_choice.SetSelection(0)

    def on_preview(self, event):
        if self._preview_active:
            winsound.PlaySound(None, winsound.SND_PURGE)
            return
        voice = self.voices_list.get_selected()
        if voice is None:
            return
        speaker_idx = (
            self.speaker_choice.GetSelection() if voice.num_speakers > 1 else 0
        )
        preview_url = voice.get_preview_url(speaker_idx=speaker_idx)
        self._preview_active = True
        self.preview_btn.SetLabel(_("&Stop preview"))
        future = aio.call_threaded(play_remote_mp3)(preview_url)
        if future is None:
            self._reset_preview_button()
            return
        future.add_done_callback(lambda f: wx.CallAfter(self._on_preview_done, f))

    def _reset_preview_button(self):
        self._preview_active = False
        self.preview_btn.SetLabel(self._preview_label)

    def _on_preview_done(self, future):
        if not self:
            return
        self._reset_preview_button()
        exc = future.exception()
        if exc is None:
            return
        log.exception(
            "Voice preview failed", exc_info=(type(exc), exc, exc.__traceback__)
        )
        gui.messageBox(
            _("Could not play voice preview.\nCheck your connection and try again."),
            _("Preview failed"),
            style=wx.ICON_ERROR,
            parent=gui.mainFrame,
        )

    def on_download(self, event):
        self._download_selected(voice_download.PiperVoiceDownloader)

    def on_download_rt(self, event):
        self._download_selected(voice_download.PiperRTVoiceDownloader)

    def _download_selected(self, downloader_factory):
        voice = self.voices_list.get_selected()
        if voice is None:
            return
        downloader_factory(voice, success_callback=self._on_downloaded).download()

    def _on_downloaded(self):
        self.Parent._invalidate_pages_voice_cache()
        wx.CallAfter(self.populate_list)
        wx.CallAfter(self.voices_list.SetFocus)

    def set_voices(self, voices):
        if not self:
            return
        self.languages, self.lang_to_voices = logic.group_voices_by_language(voices)
        self.language_choice.SetItems(
            [language.description for language in self.languages]
        )
        self._populated.set()
        self._apply_wanted_family()
