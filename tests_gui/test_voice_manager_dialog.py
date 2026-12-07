"""
Construction and event-wiring smoke tests for voice_manager.py against real
wxPython.

Scope is deliberately narrow: that the dialog builds, that every control the
handlers reach for exists, and that each button reaches the handler it is
meant to. A handler bound to the wrong control is invisible to every other
layer -- voice_manager_logic.py's tests prove the decisions are right, not
that they are wired to anything.

Wiring proof rule: never re-Bind a control and never monkeypatch the handler
under test. self.Bind(...) captures the bound method at construction time, so
re-Binding or swapping the handler afterwards only proves Bind/ProcessEvent
work -- that's wxPython's job. Instead fire a real wx.CommandEvent at the
construction-time binding and observe a side effect on a collaborator (a
mocked gui.* call, a mocked downloader class, or a control's own state).

Never call ShowModal(): with no event loop it blocks until the CI job times
out. Dialogs are constructed, asserted against, and destroyed.
"""

import dataclasses
import re
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("real wxPython is Windows-only here", allow_module_level=True)

import gui
import wx
from wx.adv import CommandLinkButton


@pytest.fixture
def voice_manager(gui_plugin_package):
    from dengjen_tts_global_plugin import voice_manager

    return voice_manager


@pytest.fixture
def installed_module(voice_manager):
    from dengjen_tts_global_plugin import voice_manager_installed_panel

    return voice_manager_installed_panel


@pytest.fixture
def online_module(voice_manager):
    from dengjen_tts_global_plugin import voice_manager_online_panel

    return voice_manager_online_panel


@pytest.fixture
def local_install_module(voice_manager):
    from dengjen_tts_global_plugin import voice_manager_local_install

    return voice_manager_local_install


@pytest.fixture
def preview_module(voice_manager):
    from dengjen_tts_global_plugin import voice_manager_preview

    return voice_manager_preview


@pytest.fixture
def kokoro_module(voice_manager):
    from dengjen_tts_global_plugin import voice_manager_kokoro_panel

    return voice_manager_kokoro_panel


@pytest.fixture
def no_installed_voices(installed_module, monkeypatch):
    """load_all_voices_from_nvda_config_dir touches the NVDA config dir;
    pin it to empty so construction never depends on the host machine."""
    monkeypatch.setattr(
        installed_module.DengjenTextToSpeechSystem,
        "load_all_voices_from_nvda_config_dir",
        classmethod(lambda cls, backend: iter([])),
    )


@pytest.fixture
def espeak_synth(installed_module, monkeypatch):
    """A non-dengjen active synth -- the safe default, since a dengjen synth
    would let update_voices_list call synth.terminate()/__init__()."""
    synth = MagicMock()
    synth.name = "espeak"
    synth.voice = "en"
    monkeypatch.setattr(installed_module.synthDriverHandler, "getSynth", lambda: synth)
    return synth


@pytest.fixture
def offline(online_module, monkeypatch, sync_executor):
    """No network: patches the Download tab's get_available_voices call and
    its executor. Only page 0 populates at dialog construction, so these
    patches matter when a test switches to page 1 (see
    TestNotebookPageChanged), not at construction time."""
    monkeypatch.setattr(
        online_module.voice_download, "get_available_voices", lambda **kw: []
    )
    monkeypatch.setattr(
        online_module.download_infra, "THREAD_POOL_EXECUTOR", sync_executor
    )


@pytest.fixture
def dialog(voice_manager, nvda_gui, no_installed_voices, espeak_synth, offline):
    dlg = voice_manager.DengjenVoiceManagerDialog()
    yield dlg
    dlg.Destroy()


class TestDialogConstruction:
    def test_dialog_builds(self, dialog):
        assert isinstance(dialog, wx.Dialog)

    def test_it_has_three_notebook_pages(self, dialog):
        assert dialog.notebookCtrl.GetPageCount() == 3

    def test_pages_are_labelled_installed_download_and_kokoro(self, dialog):
        labels = [
            dialog.notebookCtrl.GetPageText(i)
            for i in range(dialog.notebookCtrl.GetPageCount())
        ]
        assert labels == ["Installed", "Download", "Kokoro"]

    def test_it_has_a_close_button(self, dialog):
        assert dialog.FindWindowById(wx.ID_CANCEL) is not None


class TestInitialLanguage:
    def test_it_opens_on_the_download_tab(
        self, voice_manager, nvda_gui, no_installed_voices, espeak_synth, offline
    ):
        dlg = voice_manager.DengjenVoiceManagerDialog(initial_language="tr")
        try:
            assert dlg.notebookCtrl.GetSelection() == 1
        finally:
            dlg.Destroy()

    def test_it_opens_on_the_installed_tab_by_default(self, dialog):
        assert dialog.notebookCtrl.GetSelection() == 0


class TestInstalledPanelControls:
    @pytest.fixture
    def panel(self, dialog):
        return dialog.notebookCtrl.GetPage(0)

    @pytest.fixture
    def installed_voice(self, tmp_path):
        """A stand-in for a DengjenTextToSpeechSystem installed-voice record:
        only the attributes the panel's columns and handlers actually touch.
        `location` is a real, empty temp dir -- no MODEL_CARD file inside."""
        return SimpleNamespace(
            key="en_US-amy-medium",
            name="amy",
            variant="medium",
            properties={"quality": "medium"},
            language="en",
            location=tmp_path,
        )

    def test_named_controls_exist(self, panel):
        assert panel.voices_list is not None
        assert panel.model_card_button is not None
        assert panel.remove_voice_button is not None

    def test_buttons_are_disabled_with_no_voices_installed(self, panel):
        assert panel.buttons_panel.IsEnabled() is False

    def test_model_card_with_nothing_selected_does_not_raise(self, panel):
        panel.on_model_card(None)

    def test_model_card_button_reaches_on_model_card(self, panel, installed_voice):
        panel.voices_list.set_objects([installed_voice])
        panel.voices_list.set_focused_item(0)
        _fire_button(panel, panel.model_card_button)

        assert gui.messageBox.called
        assert gui.messageBox.call_args.args[1] == "Not found"

    def test_model_card_button_with_nothing_selected_focuses_first_item(
        self, panel, installed_voice
    ):
        panel.voices_list.set_objects([installed_voice], set_focus=False)
        assert panel.voices_list.GetFocusedItem() == wx.NOT_FOUND
        _fire_button(panel, panel.model_card_button)
        assert panel.voices_list.GetFocusedItem() == 0

    def test_remove_voice_button_reaches_on_remove_voice(
        self, panel, installed_module, monkeypatch, installed_voice
    ):

        monkeypatch.setattr(installed_module.shutil, "rmtree", MagicMock())
        panel.voices_list.set_objects([installed_voice])
        panel.voices_list.set_focused_item(0)
        _fire_button(panel, panel.remove_voice_button)
        assert installed_module.shutil.rmtree.called

    def test_add_voice_button_reaches_on_install_voice_from_tar(self, panel):

        add_voice_button = _find_child_of_type(panel, CommandLinkButton)
        _fire_button(panel, add_voice_button)
        assert gui.runScriptModalDialog.called


class TestInstallVoiceFromLocalFile:
    """install_voice_from_local_file is the panel's tar-install flow pulled
    out into a free function, so a first-run "no voice found" check can
    offer it without going through the voice manager dialog at all.
    gui.runScriptModalDialog is mocked (see nvda_gui), so the completion
    callback it would invoke is grabbed from the mock's call and fired
    directly to simulate the user finishing the file dialog."""

    def test_it_opens_a_file_dialog(self, voice_manager, nvda_gui):
        voice_manager.install_voice_from_local_file()
        assert gui.runScriptModalDialog.called
        opened_dialog = gui.runScriptModalDialog.call_args.args[0]
        assert isinstance(opened_dialog, wx.FileDialog)
        opened_dialog.Destroy()

    def _complete_dialog(self, path, res=wx.ID_OK):
        # gui.runScriptModalDialog is mocked here, so the real Destroy() it
        # would otherwise do after the dialog closes never runs.
        dialog = gui.runScriptModalDialog.call_args.args[0]
        dialog.SetPath(path)
        callback = gui.runScriptModalDialog.call_args.args[1]
        try:
            callback(res)
        finally:
            dialog.Destroy()

    def test_cancel_does_not_install(
        self, voice_manager, local_install_module, nvda_gui, monkeypatch
    ):
        install = MagicMock()
        monkeypatch.setattr(
            local_install_module.voice_download,
            "install_voice_from_tar_archive",
            install,
        )
        voice_manager.install_voice_from_local_file()
        self._complete_dialog("/tmp/whatever.tar.gz", res=wx.ID_CANCEL)
        assert not install.called

    def test_empty_path_does_not_install(
        self, voice_manager, local_install_module, nvda_gui, monkeypatch
    ):
        install = MagicMock()
        monkeypatch.setattr(
            local_install_module.voice_download,
            "install_voice_from_tar_archive",
            install,
        )
        voice_manager.install_voice_from_local_file()
        self._complete_dialog("")
        assert not install.called

    def test_success_calls_on_installed_with_the_voice_key(
        self, voice_manager, local_install_module, nvda_gui, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(
            local_install_module.voice_download,
            "install_voice_from_tar_archive",
            lambda filepath, voices_dir, confirm_replace: "en_US-amy-low",
        )
        installed = []
        voice_manager.install_voice_from_local_file(on_installed=installed.append)
        self._complete_dialog(str(tmp_path / "voice.tar.gz"))

        assert installed == ["en_US-amy-low"]
        assert gui.messageBox.called
        assert "amy" in gui.messageBox.call_args.args[0]

    def test_failure_shows_an_error_and_skips_on_installed(
        self, voice_manager, local_install_module, nvda_gui, monkeypatch, tmp_path
    ):
        def _raise(filepath, voices_dir, confirm_replace):
            raise ValueError("corrupt archive")

        monkeypatch.setattr(
            local_install_module.voice_download,
            "install_voice_from_tar_archive",
            _raise,
        )
        installed = []
        voice_manager.install_voice_from_local_file(on_installed=installed.append)
        self._complete_dialog(str(tmp_path / "voice.tar.gz"))

        assert installed == []
        assert gui.messageBox.called
        assert gui.messageBox.call_args.kwargs["style"] == wx.ICON_ERROR


class TestOnlinePanelControls:
    @pytest.fixture
    def panel(self, dialog):
        return dialog.notebookCtrl.GetPage(1)

    def test_named_controls_exist(self, panel):
        assert panel.language_choice is not None
        assert panel.speaker_choice is not None
        assert panel.preview_btn is not None
        assert panel.download_std_btn is not None
        assert panel.download_rt_btn is not None

    def test_speaker_choice_starts_disabled(self, panel):

        assert panel.speaker_choice.IsThisEnabled() is False

    def test_buttons_panel_starts_disabled(self, panel):
        assert panel.buttons_panel.IsEnabled() is False

    def test_set_voices_fills_the_language_choice(self, panel, online_voices):
        panel.set_voices(online_voices)
        assert panel.language_choice.GetCount() == 2

    @pytest.mark.parametrize(
        "standard_variant_installed, expected_std_enabled",
        [(False, True), (True, False)],
    )
    def test_voice_selection_enables_the_matching_download_buttons(
        self,
        panel,
        online_voices,
        standard_variant_installed,
        expected_std_enabled,
    ):
        voice = dataclasses.replace(
            online_voices[0], standard_variant_installed=standard_variant_installed
        )
        panel.set_voices(online_voices)
        panel.voices_list.set_objects([voice])
        panel.voices_list.set_focused_item(0)
        _fire_list_item_selected(panel, panel.voices_list, 0)

        assert panel.download_std_btn.IsThisEnabled() is expected_std_enabled

        assert panel.download_rt_btn.IsThisEnabled() is False

    def test_language_selection_populates_voices_and_enables_buttons(
        self, panel, online_voices
    ):
        panel.set_voices(online_voices)
        event = wx.CommandEvent(wx.EVT_CHOICE.typeId, panel.language_choice.GetId())
        event.SetEventObject(panel.language_choice)
        event.SetInt(0)
        panel.ProcessEvent(event)
        assert panel.voices_list.ItemCount == 1
        assert panel.buttons_panel.IsEnabled() is True

    def test_a_requested_family_is_selected_once_voices_arrive(
        self, panel, online_voices
    ):
        panel.select_language_family("de")
        panel.set_voices(online_voices)
        assert panel.language_choice.GetSelection() == 1
        assert panel.voices_list.ItemCount == 1

    def test_a_requested_family_missing_from_the_catalog_selects_nothing(
        self, panel, online_voices
    ):
        panel.select_language_family("tr")
        panel.set_voices(online_voices)
        assert panel.language_choice.GetSelection() == wx.NOT_FOUND

    def test_refresh_button_forces_an_online_lookup(
        self, panel, online_module, monkeypatch, sync_executor
    ):
        calls = []

        def fake_get_available_voices(**kwargs):
            calls.append(kwargs)
            return []

        monkeypatch.setattr(
            online_module.voice_download,
            "get_available_voices",
            fake_get_available_voices,
        )
        monkeypatch.setattr(
            online_module.download_infra, "THREAD_POOL_EXECUTOR", sync_executor
        )

        refresh_btn = _find_child_of_type(panel, wx.Button)
        _fire_button(panel, refresh_btn)
        assert calls == [{"force_online": True}]

    def test_the_wait_toast_it_raises_can_be_dismissed(
        self, panel, online_module, monkeypatch
    ):

        captured = {}
        monkeypatch.setattr(
            online_module, "AsyncSnakDialog", lambda **kwargs: captured.update(kwargs)
        )
        panel.populate_list(force_online=True)
        assert captured["dismiss_callback"]() is True

    def test_play_remote_mp3_fetches_through_the_cert_fallback_and_plays_the_decoded_audio(
        self, voice_manager, preview_module, monkeypatch
    ):
        fetched, played = [], []
        response = SimpleNamespace(body=b"mp3", raise_for_status=lambda: None)
        monkeypatch.setattr(
            preview_module.download_infra,
            "get_with_cert_fallback",
            lambda url: fetched.append(url) or response,
        )
        monkeypatch.setattr(
            preview_module,
            "miniaudio",
            SimpleNamespace(
                decode=lambda body, **kwargs: body,
                wav_write_file=lambda path, decoded: played.append(("wav", decoded)),
            ),
            raising=False,
        )
        monkeypatch.setattr(
            preview_module.winsound,
            "PlaySound",
            lambda path, flags: played.append(("play", path)),
        )

        voice_manager.play_remote_mp3("https://example.test/p.mp3")

        assert fetched == ["https://example.test/p.mp3"]
        assert [kind for kind, _ in played] == ["wav", "play"]

    def test_preview_button_reaches_on_preview(
        self, panel, online_module, monkeypatch, sync_executor, online_voices
    ):
        monkeypatch.setattr(online_module.aio.ENGINE, "executor", sync_executor)
        calls = []
        monkeypatch.setattr(online_module, "play_remote_mp3", calls.append)
        selected_voice = online_voices[0]
        panel.voices_list.set_objects([selected_voice])
        panel.voices_list.set_focused_item(0)
        _fire_button(panel, panel.preview_btn)

        assert calls == [selected_voice.get_preview_url(speaker_idx=0)]

        assert panel._preview_active is False
        assert "Preview" in panel.preview_btn.GetLabel()

    def test_preview_button_resets_state_when_the_engine_is_shut_down(
        self, panel, online_module, monkeypatch, online_voices
    ):

        class _RejectingExecutor:
            def submit(self, fn, *args, **kwargs):
                raise RuntimeError("executor is shut down")

        monkeypatch.setattr(online_module.aio.ENGINE, "executor", _RejectingExecutor())
        calls = []
        monkeypatch.setattr(online_module, "play_remote_mp3", calls.append)
        selected_voice = online_voices[0]
        panel.voices_list.set_objects([selected_voice])
        panel.voices_list.set_focused_item(0)
        _fire_button(panel, panel.preview_btn)
        assert calls == []
        assert panel._preview_active is False
        assert "Preview" in panel.preview_btn.GetLabel()

    def test_download_std_button_reaches_on_download(
        self, panel, online_module, monkeypatch, online_voices
    ):

        downloader_cls = MagicMock()
        monkeypatch.setattr(
            online_module.voice_download, "PiperVoiceDownloader", downloader_cls
        )
        panel.voices_list.set_objects([online_voices[0]])
        panel.voices_list.set_focused_item(0)
        _fire_button(panel, panel.download_std_btn)
        assert downloader_cls.called
        assert downloader_cls.return_value.download.called

    def test_download_rt_button_reaches_on_download_rt(
        self, panel, online_module, monkeypatch, online_voices
    ):
        downloader_cls = MagicMock()
        monkeypatch.setattr(
            online_module.voice_download, "PiperRTVoiceDownloader", downloader_cls
        )
        panel.voices_list.set_objects([online_voices[0]])
        panel.voices_list.set_focused_item(0)
        _fire_button(panel, panel.download_rt_btn)
        assert downloader_cls.called
        assert downloader_cls.return_value.download.called


class TestKokoroJapaneseDictionary:
    @pytest.fixture
    def panel(self, dialog):
        return dialog.notebookCtrl.GetPage(2)

    def test_the_dictionary_button_starts_the_dictionary_download(
        self, panel, kokoro_module, monkeypatch
    ):
        downloader = MagicMock()
        monkeypatch.setattr(
            kokoro_module.japanese_dictionary_download,
            "JapaneseDictionaryDownloader",
            downloader,
        )
        monkeypatch.setattr(
            kokoro_module.japanese_dictionary_download,
            "is_installed",
            lambda _dictionary_dir: False,
        )

        panel.populate_list()
        _fire_button(panel, panel.dictionary_btn)

        downloader.assert_called_once()
        downloader.return_value.download.assert_called_once()
        assert panel.dictionary_btn.IsThisEnabled() is False

    def test_an_installed_dictionary_disables_its_button(
        self, panel, kokoro_module, monkeypatch
    ):
        monkeypatch.setattr(
            kokoro_module.japanese_dictionary_download,
            "is_installed",
            lambda _dictionary_dir: True,
        )

        panel.populate_list()

        assert panel.dictionary_btn.IsThisEnabled() is False
        assert panel.dictionary_status_label.GetLabel() == "Already installed"

    def test_a_missing_dictionary_enables_its_button(
        self, panel, kokoro_module, monkeypatch
    ):
        monkeypatch.setattr(
            kokoro_module.japanese_dictionary_download,
            "is_installed",
            lambda _dictionary_dir: False,
        )

        panel.populate_list()

        assert panel.dictionary_btn.IsThisEnabled() is True
        assert panel.dictionary_status_label.GetLabel() == "Not installed"


class TestKeyboardAccess:
    """Nothing else in this tree touches the keyboard: ProcessEvent dispatches
    straight at the binding, so it fires a handler whether or not a user could
    ever have reached the control (#97)."""

    def test_every_button_carries_an_access_key(self, dialog):

        buttons = list(_buttons(dialog))

        assert len(buttons) >= 9
        assert [
            button.GetLabel().splitlines()[0]
            for button in buttons
            if _access_key(button) is None
        ] == []

    @pytest.mark.parametrize("page", [0, 1])
    def test_access_keys_do_not_collide_on_a_page(self, dialog, page):
        # _access_keys(dialog) recurses the whole tree regardless of which
        # notebook page is selected, so every *other* page's keys have to be
        # subtracted -- not just "the one other page" (1 - page), now that a
        # third (Kokoro) page exists. Kokoro itself isn't parametrized here:
        # its single button plus the dialog's Close button can't reach this
        # test's >= 3 minimum, which was calibrated for the two
        # button-heavy Piper panels.
        other_pages = (
            dialog.notebookCtrl.GetPage(i)
            for i in range(dialog.notebookCtrl.GetPageCount())
            if i != page
        )
        hidden = [key for other in other_pages for key in _access_keys(other)]
        visible = _access_keys(dialog)
        for key in hidden:
            visible.remove(key)

        assert len(visible) >= 3
        assert len(visible) == len(set(visible)), sorted(visible)

    @pytest.mark.parametrize("page", [0, 1])
    def test_the_voices_list_is_reachable_by_tab(self, dialog, page):

        panel = dialog.notebookCtrl.GetPage(page)
        assert _reachable_by_tab(panel.voices_list) is True

    def test_the_close_button_is_reachable_by_tab(self, dialog):
        assert _reachable_by_tab(dialog.FindWindowById(wx.ID_CANCEL)) is True

    def test_a_disabled_button_is_not_reachable_by_tab(self, dialog):

        panel = dialog.notebookCtrl.GetPage(1)
        assert panel.buttons_panel.IsEnabled() is False
        assert _reachable_by_tab(panel.download_std_btn) is False

    def test_the_installed_pages_controls_all_precede_the_close_button(self, dialog):
        panel = dialog.notebookCtrl.GetPage(0)

        panel.buttons_panel.Enable()
        order = _tab_order_from(panel.voices_list)
        close = dialog.FindWindowById(wx.ID_CANCEL)
        assert close.GetId() in order
        assert order[: order.index(close.GetId()) + 1] == _ids(
            panel.voices_list,
            panel.model_card_button,
            panel.remove_voice_button,
            _find_child_of_type(panel, CommandLinkButton),
            close,
        )

    def test_the_download_pages_controls_all_precede_the_close_button(self, dialog):

        dialog.notebookCtrl.SetSelection(1)
        panel = dialog.notebookCtrl.GetPage(1)
        panel.buttons_panel.Enable()
        order = _tab_order_from(panel.language_choice)
        close = dialog.FindWindowById(wx.ID_CANCEL)
        assert close.GetId() in order
        assert order[: order.index(close.GetId()) + 1] == _ids(
            panel.language_choice,
            panel.voices_list,
            panel.preview_btn,
            panel.download_std_btn,
            panel.download_rt_btn,
            _find_child_of_type(panel, wx.Button),
            close,
        )

        assert panel.speaker_choice.GetId() not in order


class TestNotebookPageChanged:
    def test_switching_to_the_download_tab_reaches_its_populate_list(
        self, dialog, online_module, monkeypatch, sync_executor, online_voices
    ):
        calls = []

        def fake_get_available_voices(**kwargs):
            calls.append(kwargs)
            return online_voices

        monkeypatch.setattr(
            online_module.voice_download,
            "get_available_voices",
            fake_get_available_voices,
        )
        monkeypatch.setattr(
            online_module.download_infra, "THREAD_POOL_EXECUTOR", sync_executor
        )
        online_panel = dialog.notebookCtrl.GetPage(1)

        dialog.notebookCtrl.SetSelection(1)
        assert calls == [{"force_online": False}]
        assert online_panel.language_choice.GetCount() == 2


def _ids(*windows):
    return [window.GetId() for window in windows]


def _tab_order_from(control, limit=15):
    """The ids of the windows Tab visits from `control`, starting with it.

    Navigate() raises the same wxNavigationKeyEvent a Tab press does, and it is
    the only way to get the order here: wx.UIActionSimulator exists on the
    runner but its keystrokes land nowhere, the job having no foreground
    session. Walking off the end of the page and into the notebook is an
    artefact of that -- entering a page from the tab strip is native handling a
    synthetic event never reaches -- so callers slice at the Close button (#97).

    Ids rather than the windows themselves: for a control the add-on keeps no
    Python reference to, wx builds a fresh wrapper per lookup, so the Close
    button FindFocus() returns is never the object FindWindowById() does.
    """
    control.SetFocus()
    order = []
    while len(order) < limit:
        current = wx.Window.FindFocus()
        if current is None or current.GetId() in order:
            break
        order.append(current.GetId())
        current.Navigate()
    return order


def _reachable_by_tab(window):

    return window.AcceptsFocusFromKeyboard() and window.IsEnabled()


def _buttons(window):
    for child in window.GetChildren():
        if isinstance(child, wx.Button):
            yield child
        else:
            yield from _buttons(child)


def _access_key(button):

    match = re.search(r"&(\w)", button.GetLabel().replace("&&", ""))
    return match.group(1).lower() if match else None


def _access_keys(window):
    return [key for key in map(_access_key, _buttons(window)) if key]


def _fire_button(window, button):
    event = wx.CommandEvent(wx.EVT_BUTTON.typeId, button.GetId())
    event.SetEventObject(button)
    window.ProcessEvent(event)


def _fire_list_item_selected(window, list_ctrl, index):
    event = wx.ListEvent(wx.EVT_LIST_ITEM_SELECTED.typeId, list_ctrl.GetId())
    event.SetEventObject(list_ctrl)
    event.SetIndex(index)
    window.ProcessEvent(event)


def _find_child_of_type(window, cls):
    for child in window.GetChildren():
        if isinstance(child, cls):
            return child
    raise AssertionError(f"No child of type {cls!r} found under {window!r}")


@pytest.fixture
def online_voices(gui_plugin_package):
    from dengjen_tts_global_plugin import voice_download

    def language(code, name_english):
        return voice_download.PiperVoiceLanguage(
            code=code,
            family=code.split("_")[0],
            region=code.split("_")[-1],
            name_native=name_english,
            name_english=name_english,
            country_english="Country",
        )

    def voice(key, name, lang, **kwargs):
        return voice_download.PiperVoice(
            key=key,
            name=name,
            quality=voice_download.PiperVoiceQualityLevel.Medium,
            num_speakers=1,
            speaker_id_map={},
            language=lang,
            files=[],
            has_rt_variant=kwargs.pop("has_rt_variant", False),
            standard_variant_installed=False,
            fast_variant_installed=False,
        )

    en = language("en_US", "English")
    de = language("de_DE", "German")
    return [
        voice("en_US-amy-medium", "amy", en),
        voice("de_DE-thorsten-medium", "thorsten", de),
    ]
