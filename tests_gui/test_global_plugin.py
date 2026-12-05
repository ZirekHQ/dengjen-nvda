"""
Menu lifecycle and startup-check tests for globalPlugins/__init__.py against
real wxPython.

The risk in this file is the menu item: it is appended to NVDA's system tray
menu in __init__ and destroyed in terminate(), and a leak there means a
duplicated or dangling entry after an add-on reload. gui.mainFrame's
sysTrayIcon.menu is a real wx.Menu here, so Append/DestroyItem are genuinely
exercised.
"""

import contextlib
import importlib
import sys
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("real wxPython is Windows-only here", allow_module_level=True)

import gui
import wx


@pytest.fixture
def plugin_module(gui_plugin_package):
    return gui_plugin_package


@pytest.fixture
def no_installed_voices(plugin_module, monkeypatch):
    monkeypatch.setattr(
        plugin_module.DengjenTextToSpeechSystem,
        "load_all_voices_from_nvda_config_dir",
        classmethod(lambda cls, backend: iter([])),
    )


@pytest.fixture
def one_installed_voice(plugin_module, sync_executor, monkeypatch):
    monkeypatch.setattr(plugin_module, "DengjenConfig", {"language_offer": {}})
    monkeypatch.setattr(
        plugin_module.download_infra, "THREAD_POOL_EXECUTOR", sync_executor
    )
    monkeypatch.setattr(plugin_module.voice_download, "get_local_catalog", list)
    monkeypatch.setattr(
        plugin_module.DengjenTextToSpeechSystem,
        "load_all_voices_from_nvda_config_dir",
        classmethod(lambda cls, backend: iter([MagicMock()])),
    )


@pytest.fixture
def plugin(plugin_module, nvda_gui):
    instance = plugin_module.GlobalPlugin()
    yield instance
    with contextlib.suppress(Exception):
        instance.terminate()


class TestMenuLifecycle:
    def test_global_plugin_is_a_real_class(self, plugin_module):

        assert isinstance(plugin_module.GlobalPlugin, type)

    def test_secure_screens_get_the_inert_base_plugin(self, plugin_module, monkeypatch):
        base = plugin_module.globalPluginHandler.GlobalPlugin
        try:
            with monkeypatch.context() as secure_screen:
                secure_screen.setattr(plugin_module.globalVars.appArgs, "secure", True)
                importlib.reload(plugin_module)

                assert plugin_module.GlobalPlugin is base
        finally:
            importlib.reload(plugin_module)

    def test_it_appends_the_voice_manager_and_feedback_menu_items(
        self, plugin, nvda_gui
    ):
        assert nvda_gui.sysTrayIcon.menu.GetMenuItemCount() == 2

    def test_the_item_is_labelled_for_the_voice_manager(self, plugin, nvda_gui):
        label = nvda_gui.sysTrayIcon.menu.GetMenuItems()[0].GetItemLabelText()
        assert "voice manager" in label.lower()

    def test_the_second_item_is_the_feedback_submenu(self, plugin, nvda_gui):
        item = nvda_gui.sysTrayIcon.menu.GetMenuItems()[1]
        assert "feedback" in item.GetItemLabelText().lower()
        subItems = item.GetSubMenu().GetMenuItems()
        assert [i.GetItemLabelText().lower() for i in subItems] == [
            "report a bug...",
            "request a feature...",
        ]

    def test_the_bug_item_is_wired_to_open_bug_report(
        self, plugin, plugin_module, nvda_gui, monkeypatch
    ):
        calls = []
        monkeypatch.setattr(
            plugin_module.feedback, "open_bug_report", lambda: calls.append("bug")
        )
        sub_menu = nvda_gui.sysTrayIcon.menu.GetMenuItems()[1].GetSubMenu()
        bug_item = sub_menu.GetMenuItems()[0]
        event = wx.CommandEvent(wx.EVT_MENU.typeId, bug_item.GetId())
        nvda_gui.sysTrayIcon.menu.ProcessEvent(event)
        assert calls == ["bug"]

    def test_the_feature_item_is_wired_to_open_feature_request(
        self, plugin, plugin_module, nvda_gui, monkeypatch
    ):
        calls = []
        monkeypatch.setattr(
            plugin_module.feedback,
            "open_feature_request",
            lambda: calls.append("feature"),
        )
        sub_menu = nvda_gui.sysTrayIcon.menu.GetMenuItems()[1].GetSubMenu()
        feature_item = sub_menu.GetMenuItems()[1]
        event = wx.CommandEvent(wx.EVT_MENU.typeId, feature_item.GetId())
        nvda_gui.sysTrayIcon.menu.ProcessEvent(event)
        assert calls == ["feature"]

    def test_terminate_removes_the_items(self, plugin, nvda_gui):
        plugin.terminate()
        assert nvda_gui.sysTrayIcon.menu.GetMenuItemCount() == 0

    def test_terminate_twice_does_not_raise(self, plugin):
        plugin.terminate()
        plugin.terminate()

    def test_it_registers_a_post_startup_check(self, plugin, plugin_module):
        plugin_module.core.postNvdaStartup.register.assert_called_with(
            plugin._voice_checker
        )

    def test_terminate_unregisters_the_post_startup_check(self, plugin, plugin_module):
        """core.postNvdaStartup is a process-wide singleton that outlives any
        one GlobalPlugin instance -- a reload that doesn't unregister leaks
        one more stale closure onto it per reload, each holding a reference
        to an already-terminated instance."""
        plugin.terminate()
        plugin_module.core.postNvdaStartup.unregister.assert_called_with(
            plugin._voice_checker
        )

    def test_terminate_stops_the_pending_voice_check_timer(self, plugin):
        """_voice_checker (the postNvdaStartup callback) arms a 3s
        wx.CallLater. If a reload happens inside that window, the pending
        timer must not go on to fire _perform_voice_check against an
        already-terminated plugin instance."""
        plugin._voice_checker()
        timer = plugin._voice_check_timer
        assert timer.IsRunning()

        plugin.terminate()

        assert not timer.IsRunning()


class TestVoiceCheck:
    """_ask_first_run_voice_action shows a real wx.MessageDialog via
    gui.runScriptModalDialog, which nvda_gui mocks -- so every test here
    that needs a user choice grabs the completion callback from that mock's
    call and fires it directly, the same technique
    tests_gui/test_voice_manager_dialog.py uses for its file dialog."""

    @pytest.fixture(autouse=True)
    def _destroy_the_dialog(self):
        # gui.runScriptModalDialog is mocked here, so the real Destroy() it
        # would otherwise do after the dialog closes never runs.
        yield
        if gui.runScriptModalDialog.called:
            gui.runScriptModalDialog.call_args.args[0].Destroy()

    def _choose(self, retval):
        callback = gui.runScriptModalDialog.call_args.args[1]
        callback(retval)

    def test_it_asks_when_no_voice_is_installed(self, plugin, no_installed_voices):
        plugin._perform_voice_check()
        assert gui.runScriptModalDialog.called

    def test_it_stays_quiet_when_a_voice_is_installed(
        self, plugin, one_installed_voice, monkeypatch
    ):
        monkeypatch.setattr(plugin, "_offer_language_voice", MagicMock())
        plugin._perform_voice_check()
        assert not gui.runScriptModalDialog.called
        plugin._offer_language_voice.assert_called_once()

    def test_it_stays_quiet_once_the_manager_has_been_opened(
        self, plugin, no_installed_voices
    ):
        plugin._GlobalPlugin__voice_manager_shown = True
        plugin._perform_voice_check()
        assert not gui.runScriptModalDialog.called

    def test_choosing_manager_opens_it(self, plugin, no_installed_voices, monkeypatch):
        opened = []
        monkeypatch.setattr(plugin, "on_manager", lambda evt: opened.append(evt))
        plugin._perform_voice_check()
        self._choose(wx.ID_YES)
        assert len(opened) == 1

    def test_choosing_local_file_installs_from_a_local_file(
        self, plugin, plugin_module, no_installed_voices, monkeypatch
    ):
        calls = []
        monkeypatch.setattr(
            plugin_module,
            "install_voice_from_local_file",
            lambda **kwargs: calls.append(kwargs),
        )
        plugin._perform_voice_check()
        self._choose(wx.ID_NO)
        assert calls == [{"on_installed": plugin._on_first_run_voice_installed}]

    def test_choosing_not_now_does_nothing(
        self, plugin, plugin_module, no_installed_voices, monkeypatch
    ):
        opened = []
        installed = []
        monkeypatch.setattr(plugin, "on_manager", lambda evt: opened.append(evt))
        monkeypatch.setattr(
            plugin_module,
            "install_voice_from_local_file",
            lambda **kwargs: installed.append(kwargs),
        )
        plugin._perform_voice_check()
        self._choose(wx.ID_CANCEL)
        assert opened == []
        assert installed == []


class TestLanguageOffer:
    @pytest.fixture
    def offer(self, plugin, plugin_module, monkeypatch):
        store = {"language_offer": {}}
        monkeypatch.setattr(plugin_module, "DengjenConfig", store)
        monkeypatch.setattr(
            plugin_module.download_infra, "THREAD_POOL_EXECUTOR", _InlineExecutor()
        )
        monkeypatch.setattr(plugin_module.wx, "CallAfter", lambda f, *a: f(*a))

        def arrange(nvda_language, installed="en_US", catalog=("tr",)):
            voices = [SimpleNamespace(language=installed)]
            catalog_voices = [
                SimpleNamespace(language=SimpleNamespace(family=f)) for f in catalog
            ]
            monkeypatch.setattr(
                plugin_module.DengjenTextToSpeechSystem,
                "load_all_voices_from_nvda_config_dir",
                classmethod(lambda cls, backend: iter(voices)),
            )
            monkeypatch.setattr(
                plugin_module.voice_download,
                "get_local_catalog",
                lambda: catalog_voices,
            )
            monkeypatch.setattr(
                plugin_module.languageHandler, "getLanguage", lambda: nvda_language
            )
            plugin._perform_voice_check()

        return arrange, store

    @pytest.fixture(autouse=True)
    def _destroy_the_dialog(self):
        yield
        if gui.runScriptModalDialog.called:
            gui.runScriptModalDialog.call_args.args[0].Destroy()

    def _choose(self, retval):
        gui.runScriptModalDialog.call_args.args[1](retval)

    def test_it_offers_a_download_for_a_language_with_no_installed_voice(self, offer):
        arrange, _ = offer
        arrange("tr")
        assert gui.runScriptModalDialog.called

    def test_it_stays_quiet_when_the_language_family_is_installed(self, offer):
        arrange, _ = offer
        arrange("tr", installed="tr_TR")
        assert not gui.runScriptModalDialog.called

    def test_it_stays_quiet_when_the_catalog_has_no_voice_for_the_language(self, offer):
        arrange, _ = offer
        arrange("tr", catalog=("de",))
        assert not gui.runScriptModalDialog.called

    def test_it_stays_quiet_for_a_declined_language(self, offer):
        arrange, store = offer
        store["language_offer"]["tr"] = {"declined": True}
        arrange("tr")
        assert not gui.runScriptModalDialog.called

    def test_choosing_open_opens_the_manager_on_that_language(
        self, offer, plugin, monkeypatch
    ):
        arrange, _ = offer
        opened = []
        monkeypatch.setattr(
            plugin,
            "on_manager",
            lambda evt, initial_language=None: opened.append(initial_language),
        )
        arrange("tr")
        self._choose(wx.ID_YES)
        assert opened == ["tr"]

    def test_choosing_dont_ask_again_persists_the_language(self, offer):
        arrange, store = offer
        arrange("tr")
        self._choose(wx.ID_NO)
        assert store["language_offer"] == {"tr": {"declined": True}}

    def test_choosing_not_now_persists_nothing(self, offer):
        arrange, store = offer
        arrange("tr")
        self._choose(wx.ID_CANCEL)
        assert store["language_offer"] == {}


class _InlineExecutor:
    def submit(self, fn, *args):
        future = Future()
        future.set_result(fn(*args))
        return future


class TestOnFirstRunVoiceInstalled:
    def test_reinitializes_the_active_dengjen_synth(
        self, plugin, plugin_module, monkeypatch
    ):
        # terminate()'s call record can't be read off the mock after this
        # test's own __init__() call below -- that call re-runs
        # NonCallableMock.__init__ on the same instance, which resets its
        # children's call tracking. An independent side effect survives it.
        calls = []
        synth = MagicMock()
        synth.name = "dengjen_neural_voices"
        synth.terminate.side_effect = lambda: calls.append("terminate")
        monkeypatch.setattr(plugin_module.synthDriverHandler, "getSynth", lambda: synth)
        plugin._on_first_run_voice_installed("en_US-amy-low")
        assert calls == ["terminate"]

    def test_leaves_a_different_active_synth_alone(
        self, plugin, plugin_module, monkeypatch
    ):
        synth = MagicMock()
        synth.name = "espeak"
        monkeypatch.setattr(plugin_module.synthDriverHandler, "getSynth", lambda: synth)
        plugin._on_first_run_voice_installed("en_US-amy-low")
        assert not synth.terminate.called


class TestAppFocusProfileHandling:
    def test_handle_app_focus_skips_next_profile_when_restore_fails(
        self, plugin, plugin_module, monkeypatch
    ):
        from dengjen_neural_voices.domain.app_profiles import app_profile_manager

        plugin._active_profile_overrides = {"rate": 50}
        synth = MagicMock()
        synth.rate = 70

        monkeypatch.setattr(
            app_profile_manager, "get_profile", lambda exe: {"rate": 80}
        )
        monkeypatch.setattr(
            app_profile_manager,
            "apply_profile_dict",
            lambda profile, s: profile != {"rate": 50},
        )

        plugin._handle_app_focus("app.exe", synth)

        assert plugin._active_profile_overrides == {"rate": 50}

    def test_handle_app_focus_retains_overrides_when_unprofiled_restore_fails(
        self, plugin, plugin_module, monkeypatch
    ):
        from dengjen_neural_voices.domain.app_profiles import app_profile_manager

        plugin._active_profile_overrides = {"rate": 50}
        synth = MagicMock()

        monkeypatch.setattr(app_profile_manager, "get_profile", lambda exe: {})
        monkeypatch.setattr(
            app_profile_manager, "apply_profile_dict", lambda profile, s: False
        )

        plugin._handle_app_focus("unprofiled.exe", synth)

        assert plugin._active_profile_overrides == {"rate": 50}

    def test_handle_app_focus_clears_overrides_when_unprofiled_restore_succeeds(
        self, plugin, plugin_module, monkeypatch
    ):
        from dengjen_neural_voices.domain.app_profiles import app_profile_manager

        plugin._active_profile_overrides = {"rate": 50}
        synth = MagicMock()

        monkeypatch.setattr(app_profile_manager, "get_profile", lambda exe: {})
        monkeypatch.setattr(
            app_profile_manager, "apply_profile_dict", lambda profile, s: True
        )

        plugin._handle_app_focus("unprofiled.exe", synth)

        assert plugin._active_profile_overrides is None

    def test_handle_app_focus_reports_failure_when_new_profile_fails_to_apply(
        self, plugin, plugin_module, monkeypatch
    ):
        from dengjen_neural_voices.domain.app_profiles import app_profile_manager

        monkeypatch.setattr(
            app_profile_manager, "get_profile", lambda exe: {"rate": 80}
        )
        monkeypatch.setattr(
            app_profile_manager, "apply_profile_dict", lambda profile, s: False
        )

        assert plugin._handle_app_focus("app.exe", MagicMock()) is False

    def test_gain_focus_retries_the_same_app_after_a_failed_update(
        self, plugin, plugin_module, monkeypatch
    ):
        outcomes = iter([False, True])
        monkeypatch.setattr(plugin_module, "_get_dengjen_synth", lambda: MagicMock())
        monkeypatch.setattr(
            plugin, "_handle_app_focus", lambda exe, synth: next(outcomes)
        )
        plugin._last_exe = "previous.exe"
        obj = MagicMock()
        obj.appModule.appName = "App.exe"

        plugin.event_gainFocus(obj, lambda: None)
        assert plugin._last_exe is None

        plugin.event_gainFocus(obj, lambda: None)
        assert plugin._last_exe == "app.exe"
