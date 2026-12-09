"""
Menu lifecycle and startup-check tests for globalPlugins/__init__.py against
real wxPython. Replaces tests_gui/test_global_plugin.py when the module is ported.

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
def plugin(plugin_module, nvda_gui):
    instance = plugin_module.GlobalPlugin()
    yield instance
    with contextlib.suppress(Exception):
        instance.terminate()


@pytest.fixture
def prompts(plugin):
    return plugin._voice_prompts


def _installed(plugin_module, monkeypatch, voices):
    monkeypatch.setattr(
        plugin_module.DengjenTextToSpeechSystem,
        "load_all_voices_from_nvda_config_dir",
        classmethod(lambda cls, backend: iter(voices)),
    )


@pytest.fixture
def no_installed_voices(plugin_module, monkeypatch):
    _installed(plugin_module, monkeypatch, [])


class _InlineExecutor:
    def submit(self, fn, *args):
        future = Future()
        future.set_result(fn(*args))
        return future


@pytest.fixture(autouse=True)
def _destroy_the_dialog():
    # gui.runScriptModalDialog is mocked, so the Destroy() it would do never runs.
    yield
    run = gui.runScriptModalDialog
    if getattr(run, "called", False) and len(run.call_args.args) > 1:
        run.call_args.args[0].Destroy()


def _choose(retval):
    gui.runScriptModalDialog.call_args.args[1](retval)


def _labels(menu):
    return [item.GetItemLabelText().lower() for item in menu.GetMenuItems()]


def _click(menu, item):
    menu.ProcessEvent(wx.CommandEvent(wx.EVT_MENU.typeId, item.GetId()))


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

    def test_it_appends_the_voice_manager_and_feedback_items(self, plugin, nvda_gui):
        labels = _labels(nvda_gui.sysTrayIcon.menu)
        assert len(labels) == 2
        assert "voice manager" in labels[0]
        assert "feedback" in labels[1]

    def test_the_feedback_submenu_items(self, plugin, nvda_gui):
        sub_menu = nvda_gui.sysTrayIcon.menu.GetMenuItems()[1].GetSubMenu()
        assert _labels(sub_menu) == ["report a bug...", "request a feature..."]

    @pytest.mark.parametrize(
        "index, name", [(0, "open_bug_report"), (1, "open_feature_request")]
    )
    def test_the_feedback_items_are_wired(
        self, plugin, plugin_module, nvda_gui, monkeypatch, index, name
    ):
        calls = []
        monkeypatch.setattr(plugin_module.feedback, name, lambda: calls.append(name))
        menu = nvda_gui.sysTrayIcon.menu
        _click(menu, menu.GetMenuItems()[1].GetSubMenu().GetMenuItems()[index])
        assert calls == [name]

    def test_terminate_removes_the_items(self, plugin, nvda_gui):
        plugin.terminate()
        assert nvda_gui.sysTrayIcon.menu.GetMenuItemCount() == 0

    def test_terminate_twice_does_not_raise(self, plugin):
        plugin.terminate()
        plugin.terminate()

    def test_it_registers_a_post_startup_check(self, plugin_module, prompts):
        register = plugin_module.core.postNvdaStartup.register
        register.assert_called_with(prompts.schedule)

    def test_terminate_unregisters_the_post_startup_check(
        self, plugin, plugin_module, prompts
    ):
        plugin.terminate()
        unregister = plugin_module.core.postNvdaStartup.unregister
        unregister.assert_called_with(prompts.schedule)

    def test_terminate_stops_the_pending_voice_check_timer(self, plugin, prompts):
        prompts.schedule()
        timer = prompts._timer
        assert timer.IsRunning()

        plugin.terminate()

        assert not timer.IsRunning()


class TestVoiceCheck:
    @pytest.fixture
    def actions(self, plugin_module, prompts, monkeypatch):
        calls = []
        monkeypatch.setattr(
            prompts, "_open_manager", lambda event: calls.append("manager")
        )
        monkeypatch.setattr(
            plugin_module.voice_prompts,
            "install_voice_from_local_file",
            lambda **kwargs: calls.append(kwargs),
        )
        return calls

    def test_it_asks_when_no_voice_is_installed(self, prompts, no_installed_voices):
        prompts._check()
        assert gui.runScriptModalDialog.called

    def test_it_stays_quiet_once_the_manager_has_been_opened(
        self, prompts, no_installed_voices
    ):
        prompts.manager_opened()
        prompts._check()
        assert not gui.runScriptModalDialog.called

    def test_choosing_manager_opens_it(self, prompts, no_installed_voices, actions):
        prompts._check()
        _choose(wx.ID_YES)
        assert actions == ["manager"]

    def test_choosing_local_file_installs_from_a_local_file(
        self, prompts, no_installed_voices, actions
    ):
        prompts._check()
        _choose(wx.ID_NO)
        assert actions == [{"on_installed": prompts._reload_synth}]

    def test_choosing_not_now_does_nothing(self, prompts, no_installed_voices, actions):
        prompts._check()
        _choose(wx.ID_CANCEL)
        assert actions == []


class TestLanguageOffer:
    @pytest.fixture
    def offer(self, plugin_module, prompts, monkeypatch):
        module = plugin_module.voice_prompts
        store = {"language_offer": {}}
        monkeypatch.setattr(module, "DengjenConfig", store)
        monkeypatch.setattr(
            module.download_infra, "THREAD_POOL_EXECUTOR", _InlineExecutor()
        )
        monkeypatch.setattr(module.wx, "CallAfter", lambda f, *a: f(*a))

        def arrange(nvda_language, installed="en_US", catalog=("tr",)):
            _installed(
                plugin_module, monkeypatch, [SimpleNamespace(language=installed)]
            )
            voices = [
                SimpleNamespace(language=SimpleNamespace(family=f)) for f in catalog
            ]
            monkeypatch.setattr(
                module.voice_download, "get_local_catalog", lambda: voices
            )
            monkeypatch.setattr(
                module.languageHandler, "getLanguage", lambda: nvda_language
            )
            prompts._check()

        return arrange, store

    def test_it_offers_a_download_for_a_language_with_no_installed_voice(self, offer):
        arrange, _ = offer
        arrange("tr")
        assert gui.runScriptModalDialog.called

    @pytest.mark.parametrize(
        "kwargs", [{"installed": "tr_TR"}, {"catalog": ("de",)}], ids=str
    )
    def test_it_stays_quiet_without_a_gap_to_fill(self, offer, kwargs):
        arrange, _ = offer
        arrange("tr", **kwargs)
        assert not gui.runScriptModalDialog.called

    def test_it_stays_quiet_for_a_declined_language(self, offer):
        arrange, store = offer
        store["language_offer"]["tr"] = {"declined": True}
        arrange("tr")
        assert not gui.runScriptModalDialog.called

    def test_choosing_open_opens_the_manager_on_that_language(
        self, offer, prompts, monkeypatch
    ):
        arrange, _ = offer
        opened = []
        monkeypatch.setattr(
            prompts,
            "_open_manager",
            lambda event, initial_language=None: opened.append(initial_language),
        )
        arrange("tr")
        _choose(wx.ID_YES)
        assert opened == ["tr"]

    @pytest.mark.parametrize(
        "retval, stored",
        [(wx.ID_NO, {"tr": {"declined": True}}), (wx.ID_CANCEL, {})],
        ids=["never", "not now"],
    )
    def test_the_answer_is_persisted(self, offer, retval, stored):
        arrange, store = offer
        arrange("tr")
        _choose(retval)
        assert store["language_offer"] == stored


class TestReloadAfterFirstRunInstall:
    def _use(self, plugin_module, monkeypatch, synth):
        monkeypatch.setattr(plugin_module.synthDriverHandler, "getSynth", lambda: synth)

    def test_reinitializes_the_active_dengjen_synth(
        self, plugin_module, prompts, monkeypatch
    ):
        # __init__() on a MagicMock resets its call records, hence the side effect.
        calls = []
        synth = MagicMock()
        synth.name = "dengjen_neural_voices"
        synth.terminate.side_effect = lambda: calls.append("terminate")
        self._use(plugin_module, monkeypatch, synth)
        prompts._reload_synth("en_US-amy-low")
        assert calls == ["terminate"]

    def test_leaves_a_different_active_synth_alone(
        self, plugin_module, prompts, monkeypatch
    ):
        synth = MagicMock()
        synth.name = "espeak"
        self._use(plugin_module, monkeypatch, synth)
        prompts._reload_synth("en_US-amy-low")
        assert not synth.terminate.called

    def test_does_nothing_without_a_synth(self, plugin_module, prompts, monkeypatch):
        self._use(plugin_module, monkeypatch, None)
        prompts._reload_synth("en_US-amy-low")
