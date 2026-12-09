import sys

import pytest

from tests.global_plugin.fakes import Menu, tr

EXPORTS = [
    "DENGJEN_VOICES_DIR",
    "DengjenGrpcBackend",
    "DengjenTextToSpeechSystem",
    "aio",
    "helpers",
    "voice_migration",
]


def described(menu):
    return [(item.ident, item.label, item.help) for item in menu.items]


@pytest.mark.parametrize("secure", [False, True])
def test_module_reexports_the_synth_package_names(load_env, secure):
    env = load_env(secure=secure)
    assert sorted(env.module.__all__) == EXPORTS
    for name in EXPORTS:
        assert getattr(env.module, name) is env.exports[name]


def test_import_leaves_sys_path_as_it_was(load_env):
    before = list(sys.path)
    load_env()
    assert sys.path == before


def test_addon_label_is_translated_and_used_as_script_category(env):
    assert env.module.ADDON_LABEL == tr("Dengjen Neural Voices")
    assert env.module.GlobalPlugin.scriptCategory == env.module.ADDON_LABEL
    base = sys.modules["globalPluginHandler"].GlobalPlugin
    assert issubclass(env.module.GlobalPlugin, base)
    assert env.module.GlobalPlugin is not base


def test_night_mode_script_is_documented_for_input_gestures(env):
    doc = env.module.GlobalPlugin.script_toggleNightMode.__doc__
    assert doc == tr("Toggles Dengjen night mode (soft, quiet audio)")


def test_secure_mode_exposes_the_inert_base_plugin(load_env):
    env = load_env(secure=True)
    assert env.module.GlobalPlugin is sys.modules["globalPluginHandler"].GlobalPlugin
    env.plugin()
    assert env.tray.items == []
    assert env.preferences.items == []
    assert env.core_action.handlers() == []


@pytest.mark.parametrize("secure", [False, True])
def test_secure_flag_is_read_once_at_import(load_env, secure):
    env = load_env(secure=secure)
    env.app_args.secure = not secure
    env.plugin()
    assert bool(env.tray.items) is not secure


def test_tray_menu_gets_voice_manager_then_feedback_submenu(env):
    env.plugin()
    manager, feedback = env.tray.items
    assert (manager.ident, manager.label, manager.help) == (
        -1,
        tr("Dengjen &voice manager..."),
        tr("Open the voice manager to preview, install or download dengjen voices"),
    )
    assert (feedback.label, feedback.help) == (
        tr("Send &feedback"),
        tr("Report a bug or request a feature for this add-on"),
    )
    assert described(feedback.submenu) == [
        (
            -1,
            tr("Report a &bug..."),
            tr("Open a pre-filled bug report for this add-on in your browser"),
        ),
        (
            -1,
            tr("Request a &feature..."),
            tr("Open a pre-filled feature request for this add-on in your browser"),
        ),
    ]


def test_preferences_menu_gets_the_app_profiles_item(env):
    env.plugin()
    assert described(env.preferences) == [
        (
            -1,
            tr("Dengjen app &profiles..."),
            tr("Configure per-application Dengjen voice profiles"),
        )
    ]


def test_without_a_preferences_menu_there_is_no_profiles_item(env):
    del env.main_frame.sysTrayIcon.preferencesMenu
    plugin = env.plugin()
    assert len(env.tray.items) == 2
    assert env.preferences.items == []
    plugin.terminate()
    assert env.tray.items == []


def test_voice_manager_item_opens_the_manager_without_a_language(env):
    env.plugin()
    env.tray.choose(env.tray.items[0])
    [manager] = env.managers
    assert manager.initial_language is None
    assert env.modals == [(manager, None)]


def test_voice_manager_construction_errors_are_not_swallowed(env):
    env.plugin()
    env.manager_error = RuntimeError("boom")
    with pytest.raises(RuntimeError, match="boom"):
        env.tray.choose(env.tray.items[0])


@pytest.mark.parametrize("index, opened", [(0, "bug"), (1, "feature")])
def test_feedback_items_are_bound_on_the_tray_menu(env, index, opened):
    env.plugin()
    env.tray.choose(env.tray.items[1].submenu.items[index])
    assert env.feedback == [opened]


def test_app_profiles_item_shows_the_profile_dialog(env):
    env.plugin()
    env.preferences.choose(env.preferences.items[0])
    [dialog] = env.profile_dialogs
    assert env.modals == [(dialog, None)]


def test_app_profiles_dialog_errors_are_logged(env):
    env.plugin()
    env.profile_dialog_error = RuntimeError("boom")
    env.preferences.choose(env.preferences.items[0])
    assert env.modals == []
    assert env.log.messages("exception") == [
        "Failed to open Dengjen app profiles dialog"
    ]


def test_app_profiles_show_errors_are_logged_too(env):
    env.plugin()
    env.modal_error = RuntimeError("cannot show")
    env.preferences.choose(env.preferences.items[0])
    assert env.log.messages("exception") == [
        "Failed to open Dengjen app profiles dialog"
    ]


def test_terminate_removes_every_menu_entry_and_the_startup_hook(env):
    plugin = env.plugin()
    manager, feedback = env.tray.items
    [profiles] = env.preferences.items
    plugin.terminate()
    assert env.tray.items == []
    assert env.preferences.items == []
    assert sorted(env.tray.destroyed, key=id) == sorted([manager, feedback], key=id)
    assert env.preferences.destroyed == [profiles]
    env.start_nvda()
    assert env.timers == []
    assert env.log.records == []


def test_terminate_leaves_a_preferences_menu_it_never_added_to(env):
    del env.main_frame.sysTrayIcon.preferencesMenu
    plugin = env.plugin()
    env.main_frame.sysTrayIcon.preferencesMenu = Menu()
    plugin.terminate()
    assert env.main_frame.sysTrayIcon.preferencesMenu.destroyed == []
    assert env.log.records == []


def test_terminate_stops_a_pending_voice_check(env):
    plugin = env.plugin()
    env.start_nvda()
    plugin.terminate()
    [timer] = env.timers
    assert timer.stop_calls == 1
    assert not timer.IsRunning()


def test_terminate_does_not_stop_a_finished_timer(env):
    plugin = env.plugin()
    env.run_voice_check()
    plugin.terminate()
    assert env.timers[0].stop_calls == 0


@pytest.mark.parametrize(
    "broken, message",
    [
        ("hook", "Failed to unregister the post-startup voice check"),
        ("manager", "Failed to remove the Dengjen menu item"),
        ("profiles", "Failed to remove the Dengjen profile menu item"),
        ("feedback", "Failed to remove the Dengjen feedback menu"),
    ],
)
def test_terminate_swallows_each_failure_and_carries_on(env, broken, message):
    plugin = env.plugin()
    manager, feedback = env.tray.items
    [profiles] = env.preferences.items
    env.core_action.failing = broken == "hook"
    env.tray.failing = [{"manager": manager, "feedback": feedback}.get(broken)]
    env.preferences.failing = [profiles] if broken == "profiles" else []
    plugin.terminate()
    left = env.tray.items + env.preferences.items
    expected = {"manager": [manager], "profiles": [profiles], "feedback": [feedback]}
    assert left == expected.get(broken, [])
    assert env.log.messages("debug") == [message]
