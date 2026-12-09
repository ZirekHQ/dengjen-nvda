import gc
import sys

import pytest
from fakes import catalog_voice, installed_voice, make_synth, tr

OFFER_FAILED = "Could not read the voice catalog for the offer"


@pytest.fixture
def started(env):
    """A plugin on a profile with no voices; the plugin is kept alive."""
    env.instance = env.plugin()
    return env


@pytest.fixture
def offering(started):
    """English voices installed, NVDA in French, a French voice in the catalog."""
    started.installed = [installed_voice("en_US")]
    started.catalog = [catalog_voice("en"), catalog_voice("fr")]
    return started


def wx():
    return sys.modules["wx"]


def test_rule040_check_runs_3000_ms_after_nvda_startup(started):
    gc.collect()
    assert started.timers == []
    started.start_nvda()
    [timer] = started.timers
    assert timer.milliseconds == 3000
    assert started.loads == [] and started.modals == []


def test_rule040_installed_voices_are_listed_through_a_grpc_backend(started):
    started.run_voice_check()
    assert started.loads == started.backends
    assert len(started.backends) == 1


def test_rule040_voice_listing_errors_are_not_swallowed(started):
    def broken(backend):
        raise OSError("no engine")

    system = started.module.DengjenTextToSpeechSystem
    system.load_all_voices_from_nvda_config_dir = broken
    started.start_nvda()
    with pytest.raises(OSError, match="no engine"):
        started.timers[0].fire()


@pytest.mark.parametrize("before_startup", [True, False])
def test_rule040_check_is_skipped_once_the_manager_was_opened(started, before_startup):
    if before_startup:
        started.tray.choose(started.tray.items[0])
        started.start_nvda()
    else:
        started.start_nvda()
        started.tray.choose(started.tray.items[0])
    started.timers[0].fire()
    assert started.loads == [] and len(started.modals) == 1


def test_rule040_a_manager_that_failed_to_open_does_not_skip_the_check(started):
    started.manager_error = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        started.tray.choose(started.tray.items[0])
    started.run_voice_check()
    assert len(started.modals) == 1


def test_rule040_no_voices_shows_the_first_run_dialog(started):
    started.run_voice_check()
    [(dialog, callback)] = started.modals
    assert dialog.parent is started.main_frame
    assert dialog.message == tr(
        "No Dengjen voice was found.\n"
        "You can download a voice online, or install one from a "
        "local archive if you already have one."
    )
    assert dialog.caption == tr("Dengjen Neural Voices")
    assert dialog.style == wx().YES_NO | wx().CANCEL | wx().ICON_WARNING
    assert dialog.labels == (
        tr("&Open voice manager"),
        tr("&Install from local file"),
        tr("Not &now"),
    )
    assert callable(callback)
    assert started.executor.queued == []


def test_rule040_yes_opens_the_voice_manager(started):
    started.run_voice_check()
    started.answer(wx().ID_YES)
    [manager] = started.managers
    assert manager.initial_language is None
    assert started.modals[-1] == (manager, None)
    assert started.local_installs == []


def test_rule040_no_installs_from_a_local_file(started):
    started.run_voice_check()
    started.answer(wx().ID_NO)
    [on_installed] = started.local_installs
    assert callable(on_installed)
    assert started.managers == []


@pytest.mark.parametrize("retval", ["ID_CANCEL", "ID_OK"])
def test_rule040_not_now_does_nothing(started, retval):
    started.run_voice_check()
    started.answer(getattr(wx(), retval))
    assert started.managers == [] and started.local_installs == []
    assert len(started.modals) == 1
    assert started.config == {}


def install_locally(env):
    env.run_voice_check()
    env.answer(wx().ID_NO)
    env.local_installs[0]("fr-voice")


@pytest.mark.parametrize("name", ["dengjen_neural_voices", "DengJen"])
def test_rule040_local_install_reloads_a_dengjen_synth(started, name):
    started.synth = make_synth(name)
    install_locally(started)
    assert started.synth.events == ["terminate", "init"]


def test_rule040_local_install_leaves_other_synths_alone(started):
    started.synth = make_synth("espeak")
    install_locally(started)
    assert started.synth.events == []


def test_rule041_catalog_is_read_off_thread_then_handled_on_the_ui_thread(offering):
    offering.run_voice_check()
    assert len(offering.executor.queued) == 1 and offering.modals == []
    offering.executor.run()
    assert len(offering.pending) == 1 and offering.modals == []
    offering.run_pending()
    assert len(offering.modals) == 1


def test_rule041_offer_dialog_wording_buttons_and_style(offering):
    offering.offer_check()
    [(dialog, callback)] = offering.modals
    assert dialog.parent is offering.main_frame
    assert dialog.message == tr(
        "No installed Dengjen voice matches NVDA's language, but one is "
        "available to download."
    )
    assert dialog.caption == tr("Dengjen Neural Voices")
    assert dialog.style == wx().YES_NO | wx().CANCEL | wx().ICON_QUESTION
    assert dialog.labels == (
        tr("&Open voice manager"),
        tr("&Don't ask again"),
        tr("Not &now"),
    )
    assert callable(callback)


@pytest.mark.parametrize(
    "nvda_language, family", [("fr_FR", "fr"), ("pt-BR", "pt"), ("FR", "fr")]
)
def test_rule041_yes_opens_the_manager_on_the_language_family(
    offering, nvda_language, family
):
    offering.nvda_language = nvda_language
    offering.catalog = [catalog_voice(family)]
    offering.offer_check()
    offering.answer(wx().ID_YES)
    [manager] = offering.managers
    assert manager.initial_language == family
    assert offering.modals[-1] == (manager, None)
    assert offering.config == {"language_offer": {}}


def test_rule041_dont_ask_again_stores_the_declined_family(offering):
    offering.config["language_offer"] = {"de": {"declined": True}}
    offering.offer_check()
    offering.answer(wx().ID_NO)
    assert offering.config["language_offer"] == {
        "de": {"declined": True},
        "fr": {"declined": True},
    }
    offering.offer_check()
    assert len(offering.modals) == 1 and offering.managers == []


@pytest.mark.parametrize("retval", ["ID_CANCEL", "ID_OK"])
def test_rule041_not_now_asks_again_next_time(offering, retval):
    offering.offer_check()
    offering.answer(getattr(wx(), retval))
    assert offering.config == {"language_offer": {}} and offering.managers == []
    offering.offer_check()
    assert len(offering.modals) == 2


def test_rule041_an_entry_not_declined_is_still_offered(offering):
    offering.config["language_offer"] = {"fr": {"declined": False}}
    offering.offer_check()
    assert len(offering.modals) == 1


@pytest.mark.parametrize(
    "installed, catalog",
    [
        (["fr_FR"], ["fr"]),
        (["en_US", "fr-ca"], ["fr"]),
        (["en_US"], ["en", "de"]),
        (["en_US"], []),
    ],
)
def test_rule041_no_offer_without_a_gap_the_catalog_can_fill(
    offering, installed, catalog
):
    offering.installed = [installed_voice(code) for code in installed]
    offering.catalog = [catalog_voice(family) for family in catalog]
    offering.offer_check()
    assert offering.modals == []
    assert offering.config == {"language_offer": {}}


def test_rule041_catalog_failure_is_swallowed(offering):
    offering.catalog_error = OSError("catalog unreadable")
    offering.offer_check()
    assert offering.modals == [] and offering.config == {}
    assert offering.log.messages("debug") == [OFFER_FAILED]
