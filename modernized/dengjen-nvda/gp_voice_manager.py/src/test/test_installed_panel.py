"""InstalledDengjenVoicesPanel and install_voice_from_local_file: RULE-069, RULE-NONE-voice-manager."""

import pytest
import support
from support import (
    ICON_ERROR,
    ICON_INFORMATION,
    ICON_QUESTION,
    ICON_WARNING,
    ID_CANCEL,
    ID_OK,
    NO,
    STATE,
    VOICES_DIR,
    YES,
    YES_NO,
    FakeSynth,
    click,
    installed_voice,
)

AMY = "en_US-amy-medium"
LESSAC = "en_US-lessac-medium"


def make_panel(impl, voices=(), synth=("dengjen_neural_voices", AMY)):
    STATE.installed_voices = list(voices)
    STATE.synth = FakeSynth(*synth)
    return impl.InstalledDengjenVoicesPanel(support.Widget())


def two_voices(tmp_path=None):
    return [installed_voice(AMY, name="amy"), installed_voice(LESSAC, name="lessac")]


def test_rule_none_import_button_starts_hidden(impl):
    panel = make_panel(impl)
    assert panel.import_voices_button.fx_shown is False


def test_rule_none_columns_name_quality_language(impl):
    panel = make_panel(impl)
    cols = panel.voices_list.columns
    voice = installed_voice(
        AMY, name="amy", variant="medium", language="en_US", quality="high"
    )
    assert [(c.title, c.align, c.width) for c in cols] == [
        ("Name", "left", 30),
        ("Quality", "center", 30),
        ("Language", "right", 20),
    ]
    assert [c.getter(voice) for c in cols] == ["amy (medium)", "High", "en_US"]
    assert cols[1].getter(installed_voice(AMY, quality="")) == ""


def test_rule069_update_two_voices_enables_buttons_and_remove(impl):
    panel = make_panel(impl, two_voices())
    panel.update_voices_list()
    assert panel.buttons_panel.fx_enabled is True
    assert panel.remove_voice_button.fx_enabled is True
    assert len(panel.voices_list.set_calls) == 1
    assert panel.voices_list.set_calls[0][1] is False
    assert [v.key for v in panel.voices_list.objects] == [AMY, LESSAC]
    assert isinstance(STATE.load_calls[0], impl.DengjenGrpcBackend)
    assert panel.fx_layouts >= 1


def test_rule069_update_passes_set_focus_through(impl):
    panel = make_panel(impl, two_voices())
    panel.update_voices_list(set_focus=True)
    assert panel.voices_list.set_calls[-1][1] is True


def test_rule069_update_one_voice_disables_remove_keeps_buttons(impl):
    panel = make_panel(impl, two_voices()[:1])
    panel.update_voices_list()
    assert panel.buttons_panel.fx_enabled is True
    assert panel.remove_voice_button.fx_enabled is False


def test_rule069_update_no_voices_disables_buttons_and_remove(impl):
    panel = make_panel(impl, [])
    panel.update_voices_list()
    assert panel.buttons_panel.fx_enabled is False
    assert panel.remove_voice_button.fx_enabled is False


def test_rule069_two_voice_limit_ignored_when_other_synth_active(impl):
    panel = make_panel(impl, two_voices()[:1], synth=("oneCore", "x"))
    panel.update_voices_list()
    assert panel.remove_voice_button.fx_enabled is True


def test_rule069_import_button_follows_importable_voices(impl):
    panel = make_panel(impl)
    STATE.importable = ["en_US-old-medium"]
    panel.update_voices_list()
    assert panel.import_voices_button.fx_shown is True
    STATE.importable = []
    panel.update_voices_list()
    assert panel.import_voices_button.fx_shown is False


def test_rule069_synth_reloaded_only_with_invalidate_flag_on_dengjen_synth(impl):
    panel = make_panel(impl, two_voices())
    panel.update_voices_list()
    assert STATE.synth.calls == []
    panel.update_voices_list(invalidate_synth_voices_cache=True)
    assert STATE.synth.calls == ["terminate", "__init__"]


def test_rule069_no_reload_for_other_synth_even_with_invalidate_flag(impl):
    panel = make_panel(impl, two_voices(), synth=("oneCore", "x"))
    panel.update_voices_list(invalidate_synth_voices_cache=True)
    assert STATE.synth.calls == []


def test_rule069_reload_for_synth_name_merely_containing_dengjen(impl):
    panel = make_panel(impl, two_voices(), synth=("my_dengjen_synth", "x"))
    panel.update_voices_list(invalidate_synth_voices_cache=True)
    assert STATE.synth.calls == ["terminate", "__init__"]


def test_rule_none_populate_list_runs_once_until_cache_invalidated(impl):
    panel = make_panel(impl, two_voices())
    panel.populate_list()
    panel.populate_list()
    assert len(STATE.load_calls) == 1
    panel.invalidate_cache()
    panel.populate_list()
    assert len(STATE.load_calls) == 2


def test_rule_none_model_card_without_selection_focuses_first_item(impl):
    panel = make_panel(impl, two_voices())
    panel.on_model_card(None)
    assert ("set_focused_item", 0) in panel.voices_list.fx_calls
    assert STATE.boxes == []


def test_rule_none_model_card_shows_sanitized_file(impl, tmp_path):
    (tmp_path / "MODEL_CARD").write_text("# Amy é\n**fast**", encoding="utf-8")
    panel = make_panel(impl, two_voices())
    panel.voices_list.selected = installed_voice(AMY, location=tmp_path)
    panel.on_model_card(None)
    assert STATE.boxes == [
        support.Box(" Amy é\nfast", "Model card", ICON_INFORMATION, None)
    ]


def test_rule_none_model_card_missing_file_warns(impl, tmp_path):
    panel = make_panel(impl, two_voices())
    panel.voices_list.selected = installed_voice(AMY, location=tmp_path)
    panel.on_model_card(None)
    assert STATE.boxes == [
        support.Box(
            "Model card information is unavailable for this voice",
            "Not found",
            ICON_WARNING,
            None,
        )
    ]


def test_rule069_remove_without_selection_focuses_first_item_only(impl):
    panel = make_panel(impl, two_voices())
    panel.on_remove_voice(None)
    assert ("set_focused_item", 0) in panel.voices_list.fx_calls
    assert STATE.boxes == []


@pytest.mark.parametrize("key", [AMY, AMY + "+RT"])
def test_rule069_remove_refuses_active_voice(impl, tmp_path, key):
    panel = make_panel(impl, two_voices())
    panel.voices_list.selected = installed_voice(key, location=tmp_path)
    panel.on_remove_voice(None)
    assert STATE.boxes == [
        support.Box(
            "You cannot remove the currently active voice!", "Error", ICON_ERROR, None
        )
    ]
    assert tmp_path.exists()


def test_rule069_remove_allows_same_voice_when_other_synth_active(impl, tmp_path):
    panel = make_panel(impl, two_voices(), synth=("oneCore", AMY))
    panel.voices_list.selected = installed_voice(AMY, location=tmp_path)
    STATE.box_results = [NO]
    panel.on_remove_voice(None)
    assert STATE.boxes[0].caption == "Remove voice?"


@pytest.mark.parametrize("answer", [NO, support.CANCEL])
def test_rule069_remove_declined_keeps_files_and_list(impl, tmp_path, answer):
    panel = make_panel(impl, two_voices())
    panel.voices_list.selected = installed_voice(LESSAC, location=tmp_path)
    STATE.box_results = [answer]
    panel.on_remove_voice(None)
    assert STATE.boxes == [
        support.Box(
            f"Do you want to remove this voice?\nVoice: {LESSAC}",
            "Remove voice?",
            YES_NO | ICON_WARNING,
            None,
        )
    ]
    assert tmp_path.exists()
    assert STATE.load_calls == []


def test_rule069_remove_confirmed_deletes_directory_and_refreshes_with_reload(
    impl, tmp_path
):
    voice_dir = tmp_path / LESSAC
    voice_dir.mkdir()
    (voice_dir / "model.onnx").write_bytes(b"x")
    panel = make_panel(impl, two_voices())
    panel.voices_list.selected = installed_voice(LESSAC, location=voice_dir)
    STATE.box_results = [YES]
    panel.on_remove_voice(None)
    assert not voice_dir.exists()
    assert STATE.boxes[1] == support.Box(
        "Voice removed successfully.", "Done", ICON_INFORMATION, None
    )
    assert len(STATE.boxes) == 2
    assert panel.voices_list.set_calls[-1][1] is True
    assert STATE.synth.calls == ["terminate", "__init__"]


def test_rule069_removal_keeps_saved_settings_and_has_no_containment_check(
    impl, tmp_path
):
    settings = tmp_path / "settings.json"
    settings.write_text("{}")
    outside = tmp_path / "not_under_voices_dir" / LESSAC
    outside.mkdir(parents=True)
    panel = make_panel(impl, two_voices())
    panel.voices_list.selected = installed_voice(LESSAC, location=outside)
    STATE.box_results = [YES]
    panel.on_remove_voice(None)
    assert not outside.exists()
    assert settings.exists()


def test_rule069_removal_allowed_for_last_voice_when_other_synth_active(impl, tmp_path):
    panel = make_panel(impl, two_voices()[:1], synth=("oneCore", "x"))
    panel.voices_list.selected = installed_voice(AMY, location=tmp_path)
    STATE.box_results = [YES]
    panel.on_remove_voice(None)
    assert not tmp_path.exists()


def test_rule069_remove_failure_warns_without_refresh(impl, tmp_path):
    missing = tmp_path / "gone"
    panel = make_panel(impl, two_voices())
    panel.voices_list.selected = installed_voice(LESSAC, location=missing)
    STATE.box_results = [YES]
    panel.on_remove_voice(None)
    assert STATE.boxes[1] == support.Box(
        "Failed to remove voice.\nSee NVDA's log for more details.",
        "Failed",
        ICON_WARNING,
        None,
    )
    assert len(STATE.boxes) == 2
    assert STATE.load_calls == []
    assert STATE.synth.calls == []
    assert [r[1] for r in support.LOG.at("exception")] == [
        "Failed to remove voice directory"
    ]


IMPORT_LABEL = "Import voices from &Sonata"


def test_rule_none_import_with_nothing_importable_just_refreshes(impl):
    panel = make_panel(impl, two_voices())
    click(panel, IMPORT_LABEL)
    assert STATE.boxes == []
    assert STATE.copy_calls == 0
    assert panel.voices_list.set_calls[-1][1] is False
    assert STATE.synth.calls == []


def test_rule_none_import_declined_copies_nothing(impl):
    STATE.importable = ["en_US-a-low", "en_US-b-low"]
    panel = make_panel(impl, two_voices())
    STATE.box_results = [NO]
    click(panel, IMPORT_LABEL)
    assert STATE.boxes == [
        support.Box(
            "Copy the following voices from the Sonata Neural Voices add-on?\n"
            "en_US-a-low\nen_US-b-low\n\n"
            "The originals are left in place, so Sonata keeps working. This "
            "needs as much free disk space as the voices take up.",
            "Import voices from Sonata?",
            YES_NO | ICON_QUESTION,
            None,
        )
    ]
    assert STATE.copy_calls == 0
    assert STATE.load_calls == []


def test_rule_none_import_success_reports_and_refreshes_with_reload(impl):
    STATE.importable = ["en_US-a-low"]
    STATE.copy_result = ["en_US-a-low", "en_US-b-low"]
    panel = make_panel(impl, two_voices())
    STATE.box_results = [YES]
    click(panel, IMPORT_LABEL)
    assert STATE.copy_calls == 1
    assert STATE.boxes[1] == support.Box(
        "The following voices were imported:\nen_US-a-low\nen_US-b-low",
        "Voices imported",
        ICON_INFORMATION,
        None,
    )
    assert panel.voices_list.set_calls[-1][1] is True
    assert STATE.synth.calls == ["terminate", "__init__"]


@pytest.mark.parametrize(
    "error, detail", [(OSError("disk full"), "disk full"), (OSError(), "OSError")]
)
def test_rule_none_import_os_error_reports_then_still_refreshes(impl, error, detail):
    STATE.importable = ["en_US-a-low"]
    STATE.copy_result = error
    panel = make_panel(impl, two_voices())
    STATE.box_results = [YES]
    click(panel, IMPORT_LABEL)
    assert STATE.boxes[1] == support.Box(
        f"Failed to import voices.\n\n{detail}\n\nSee NVDA's log for more details.",
        "Import failed",
        ICON_ERROR,
        "MAIN_FRAME",
    )
    assert panel.voices_list.set_calls[-1][1] is True
    assert STATE.synth.calls == ["terminate", "__init__"]
    assert len(support.LOG.at("exception")) == 1


def test_rule_none_import_non_os_error_propagates_without_refresh(impl):
    STATE.importable = ["en_US-a-low"]
    STATE.copy_result = RuntimeError("boom")
    panel = make_panel(impl, two_voices())
    STATE.box_results = [YES]
    with pytest.raises(RuntimeError):
        click(panel, IMPORT_LABEL)
    assert STATE.load_calls == []


LOCAL_LABEL = "&Install from local file"


def test_rule_none_local_install_opens_file_dialog_and_runs_modal(impl):
    impl.install_voice_from_local_file()
    (dialog,) = STATE.file_dialogs
    assert dialog.fx_kwargs == {
        "parent": "MAIN_FRAME",
        "message": "Choose voice archive file ",
        "defaultDir": "/home/fake",
        "wildcard": "Tar archives (*.tar.gz, *.tgz)|*.tar.gz;*.tgz|All files|*.*",
        "style": support.FD_OPEN,
    }
    assert [d for d, _ in STATE.modal_calls] == [dialog]


def finish(res, path="  /tmp/v.tar.gz  ", on_installed=None, impl=None):
    impl.install_voice_from_local_file(on_installed)
    dialog, callback = STATE.modal_calls[-1]
    dialog.fx_path = path
    callback(res)


def test_rule_none_local_install_cancel_does_nothing(impl):
    finish(ID_CANCEL, impl=impl)
    assert STATE.install_calls == [] and STATE.boxes == []


def test_rule_none_local_install_blank_path_does_nothing(impl):
    finish(ID_OK, path="   ", impl=impl)
    assert STATE.install_calls == [] and STATE.boxes == []


def test_rule_none_local_install_success_reports_and_calls_back_with_key(impl):
    keys = []
    finish(ID_OK, on_installed=keys.append, impl=impl)
    assert STATE.install_calls[0][:2] == ("/tmp/v.tar.gz", VOICES_DIR)
    assert STATE.boxes == [
        support.Box(
            f"Voice {LESSAC} has been installed successfully.",
            "Voice installed successfully",
            ICON_INFORMATION,
            "MAIN_FRAME",
        )
    ]
    assert keys == [LESSAC]


def test_rule_none_local_install_success_without_callback(impl):
    finish(ID_OK, impl=impl)
    assert len(STATE.boxes) == 1


@pytest.mark.parametrize(
    "error, detail",
    [(ValueError("bad archive"), "bad archive"), (RuntimeError(), "RuntimeError")],
)
def test_rule_none_local_install_failure_reports_detail_or_type_name(
    impl, error, detail
):
    def fail(filepath, voices_dir, **kw):
        raise error

    STATE.install_behavior = fail
    keys = []
    finish(ID_OK, on_installed=keys.append, impl=impl)
    assert STATE.boxes == [
        support.Box(
            f"Failed to install voice from archive.\n\n{detail}\n\nSee NVDA's log for more details.",
            "Voice installation failed",
            ICON_ERROR,
            "MAIN_FRAME",
        )
    ]
    assert keys == []
    assert [r[1] for r in support.LOG.at("error")] == [
        "Failed to install voice from archive"
    ]


def test_rule_none_panel_local_install_button_refreshes_with_reload(impl):
    panel = make_panel(impl, two_voices())
    click(panel, LOCAL_LABEL)
    STATE.file_dialogs[-1].fx_path = "/tmp/v.tar.gz"
    STATE.modal_calls[-1][1](ID_OK)
    assert panel.voices_list.set_calls[-1][1] is True
    assert STATE.synth.calls == ["terminate", "__init__"]
