"""KokoroVoicesPanel and DengjenVoiceManagerDialog: RULE-064, RULE-NONE-voice-manager."""

import pytest
import support
from support import STATE, FakeFuture, Lang, click, online_voice

EN = Lang("en_US", "en", "English", "English (United States)")
DE = Lang("de_DE", "de", "German", "German (Germany)")


@pytest.fixture
def kokoro(impl, parent):
    panel = impl.KokoroVoicesPanel(parent)
    parent.panels.append(panel)
    return panel


def test_rule_none_kokoro_texts_and_button_labels(kokoro):
    assert (
        "Kokoro is a single multilingual voice with 54 presets, installed as one unit. "
        "After installing, choose a preset from NVDA's Speaker setting."
    ) in STATE.texts
    assert (
        "The Japanese presets (jf_ and jm_) need a dictionary. "
        "It is a 31 MB download and takes effect after restarting NVDA."
    ) in STATE.texts
    assert kokoro.install_btn.GetLabel() == "&Install Kokoro voice"
    assert kokoro.dictionary_btn.GetLabel() == "Install &Japanese dictionary"


def test_rule_none_kokoro_populate_not_installed(kokoro):
    kokoro.populate_list()
    assert kokoro.install_btn.fx_enabled is True
    assert kokoro.status_label.GetLabel() == "Not installed"
    assert kokoro.dictionary_btn.fx_enabled is True
    assert kokoro.dictionary_status_label.GetLabel() == "Not installed"


def test_rule_none_kokoro_populate_installed(kokoro):
    STATE.kokoro.installed = STATE.dictionary.installed = True
    kokoro.populate_list(force_online=True)
    assert kokoro.install_btn.fx_enabled is False
    assert kokoro.status_label.GetLabel() == "Already installed"
    assert kokoro.dictionary_btn.fx_enabled is False
    assert kokoro.dictionary_status_label.GetLabel() == "Already installed"


def test_rule_none_kokoro_voice_and_dictionary_states_are_independent(kokoro):
    STATE.kokoro.installed = True
    kokoro.populate_list()
    assert kokoro.install_btn.fx_enabled is False
    assert kokoro.dictionary_btn.fx_enabled is True


def test_rule_none_kokoro_invalidate_cache_is_a_no_op(kokoro):
    assert kokoro.invalidate_cache() is None


def test_rule_none_kokoro_install_uses_kokoro_catalog_and_refreshes_on_success(
    kokoro, parent
):
    click(kokoro, "&Install Kokoro voice")
    ((callback,),) = STATE.kokoro.install_calls
    assert STATE.catalogs[0].install_calls == []
    STATE.kokoro.installed = True
    callback()
    assert parent.invalidations == 1
    assert kokoro.install_btn.fx_enabled is False
    assert kokoro.status_label.GetLabel() == "Already installed"


def test_rule_none_kokoro_dictionary_install_disables_button_until_refresh(kokoro):
    click(kokoro, "Install &Japanese dictionary")
    assert kokoro.dictionary_btn.fx_enabled is False
    ((on_done, on_failed),) = STATE.dictionary.install_calls
    assert on_done is on_failed
    on_done()
    assert kokoro.dictionary_btn.fx_enabled is True
    assert kokoro.dictionary_status_label.GetLabel() == "Not installed"
    STATE.dictionary.installed = True
    on_failed()
    assert kokoro.dictionary_btn.fx_enabled is False
    assert kokoro.dictionary_status_label.GetLabel() == "Already installed"


def make_dialog(impl, initial_language=None):
    STATE.synth = support.FakeSynth("dengjen_neural_voices", "")
    return impl.DengjenVoiceManagerDialog(initial_language)


def pages(dialog):
    return [p for _, p in dialog.notebookCtrl.fx_pages]


def test_rule_none_dialog_has_three_pages_in_order(impl):
    dialog = make_dialog(impl)
    nb = dialog.notebookCtrl
    assert [label for label, _ in nb.fx_pages] == ["Installed", "Download", "Kokoro"]
    kinds = [
        impl.InstalledDengjenVoicesPanel,
        impl.OnlinePiperVoicesPanel,
        impl.KokoroVoicesPanel,
    ]
    assert [type(p) for p in pages(dialog)] == kinds
    assert [p.fx_sizer_type for p in pages(dialog)] == ["vertical"] * 3


def test_rule_none_dialog_window_setup_and_close_button(impl):
    dialog = make_dialog(impl)
    assert dialog.fx_title == "Dengjen voice manager"
    assert dialog.fx_parent == "MAIN_FRAME"
    assert ("SetSize", (500, -1)) in dialog.fx_calls
    assert ("CenterOnScreen",) in dialog.fx_calls
    (button,) = dialog.fx_button_sizer.buttons
    assert (button.fx_args[1], button.fx_label) == (support.ID_CANCEL, "&Close")


def test_rule_none_dialog_populates_installed_page_first(impl):
    make_dialog(impl)
    assert len(STATE.load_calls) == 1
    assert STATE.snak_dialogs == []


def test_rule_none_dialog_initial_language_selects_download_page_and_family(impl):
    dialog = make_dialog(impl, initial_language="de")
    nb = dialog.notebookCtrl
    assert nb.fx_selection == 1
    assert STATE.load_calls == []
    assert len(STATE.snak_dialogs) == 1
    STATE.snak_dialogs[0].kwargs["done_callback"](
        FakeFuture(
            result=[online_voice("en_US-a-low", EN), online_voice("de_DE-b-low", DE)]
        )
    )
    download = nb.GetPage(1)
    assert download.language_choice.GetSelection() == 1
    assert [v.key for v in download.voices_list.objects] == ["de_DE-b-low"]


def test_rule_none_dialog_page_change_populates_selected_page(impl):
    dialog = make_dialog(impl)
    handler = support.find_bind(
        dialog, "EVT_NOTEBOOK_PAGE_CHANGED", source=dialog.notebookCtrl
    )
    handler(support.Event(1))
    assert len(STATE.snak_dialogs) == 1
    handler(support.Event(2))
    assert dialog.notebookCtrl.GetPage(2).status_label.GetLabel() == "Not installed"


def test_rule_none_dialog_installed_page_not_reloaded_without_invalidation(impl):
    dialog = make_dialog(impl)
    handler = support.find_bind(
        dialog, "EVT_NOTEBOOK_PAGE_CHANGED", source=dialog.notebookCtrl
    )
    handler(support.Event(0))
    assert len(STATE.load_calls) == 1


def test_rule064_dialog_cache_invalidation_reaches_every_page(impl):
    dialog = make_dialog(impl)
    nb = dialog.notebookCtrl
    handler = support.find_bind(dialog, "EVT_NOTEBOOK_PAGE_CHANGED", source=nb)
    handler(support.Event(1))
    nb.GetPage(1).set_voices([online_voice("en_US-a-low", EN)])
    nb._invalidate_pages_voice_cache()
    handler(support.Event(0))
    assert len(STATE.load_calls) == 2
    handler(support.Event(1))
    assert len(STATE.snak_dialogs) == 2


def test_rule064_download_success_invalidates_installed_page_through_dialog(impl):
    dialog = make_dialog(impl)
    nb = dialog.notebookCtrl
    download = nb.GetPage(1)
    download.voices_list.selected = online_voice("en_US-a-low", EN)
    click(download, "&Download standard variant")
    STATE.downloaders[0].success_callback()
    support.find_bind(dialog, "EVT_NOTEBOOK_PAGE_CHANGED", source=nb)(support.Event(0))
    assert len(STATE.load_calls) == 2
