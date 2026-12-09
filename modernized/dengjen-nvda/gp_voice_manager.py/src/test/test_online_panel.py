"""OnlinePiperVoicesPanel and play_remote_mp3: RULE-064, RULE-NONE-voice-manager."""

import pytest
import support
from support import ICON_ERROR, STATE, FakeFuture, Lang, click, online_voice

EN = Lang("en_US", "en", "English", "English (United States)")
DE = Lang("de_DE", "de", "German", "German (Germany)")
AR = Lang("ar_JO", "ar", "Arabic", "Arabic (Jordan)")


def voices():
    return [
        online_voice("en_US-b-low", EN, name="b"),
        online_voice("de_DE-x-low", DE, name="x"),
        online_voice("en_US-a-high", EN, name="a"),
        online_voice("ar_JO-y-low", AR, name="y"),
    ]


@pytest.fixture
def panel(impl, parent):
    online = impl.OnlinePiperVoicesPanel(parent)
    parent.panels.append(online)
    return online


def loaded(panel):
    panel.set_voices(voices())
    return panel


def test_rule_none_online_panel_starts_with_controls_disabled(panel):
    assert panel.buttons_panel.fx_enabled is False
    assert panel.speaker_choice.fx_enabled is False
    assert panel.language_choice.fx_items == []


def test_rule_none_populate_list_shows_snak_dialog_fetching_cached_list(panel):
    panel.populate_list()
    (dialog,) = STATE.snak_dialogs
    kw = dialog.kwargs
    assert (kw["executor"], kw["parent"]) == ("POOL", panel)
    assert kw["message"] == "Retrieving voices list. Please wait..."
    assert kw["dismiss_callback"]() is True
    assert kw["func"]() == ["VOICES"]
    assert STATE.available_calls == [False]


def test_rule_none_populate_list_before_first_list_is_not_guarded(panel):
    panel.populate_list()
    panel.populate_list()
    assert len(STATE.snak_dialogs) == 2


def test_rule_none_populate_list_guarded_after_list_arrives_until_forced(panel):
    loaded(panel)
    panel.populate_list()
    assert STATE.snak_dialogs == []
    panel.populate_list(force_online=True)
    STATE.snak_dialogs[0].kwargs["func"]()
    assert STATE.available_calls == [True]


def test_rule_none_invalidate_cache_allows_repopulation(panel):
    loaded(panel)
    panel.invalidate_cache()
    panel.populate_list()
    assert len(STATE.snak_dialogs) == 1


def test_rule_none_refresh_button_forces_online_fetch(panel):
    click(panel, "&Refresh voices list")
    STATE.snak_dialogs[0].kwargs["func"]()
    assert STATE.available_calls == [True]


def test_rule_none_retrieval_failure_shows_error_and_keeps_list(panel):
    panel.populate_list()
    STATE.snak_dialogs[0].kwargs["done_callback"](
        FakeFuture(exc=RuntimeError("net down"))
    )
    assert STATE.boxes == [
        support.Box(
            "Could not retrieve voice list.\nPlease check your connection and try again.",
            "Error",
            ICON_ERROR,
            "MAIN_FRAME",
        )
    ]
    assert panel.language_choice.fx_items == []
    assert [r[1] for r in support.LOG.at("exception")] == [
        "Failed to retreive voices list"
    ]


def test_rule_none_retrieval_success_sets_voices(panel):
    panel.populate_list()
    STATE.snak_dialogs[0].kwargs["done_callback"](FakeFuture(result=voices()))
    assert panel.language_choice.fx_items == [
        "Arabic (Jordan)",
        "English (United States)",
        "German (Germany)",
    ]
    assert STATE.boxes == []


def test_rule064_set_voices_orders_languages_and_voices(panel):
    loaded(panel)
    assert panel.languages == [AR, EN, DE]
    assert [v.key for v in panel.lang_to_voices[EN]] == ["en_US-a-high", "en_US-b-low"]


def test_rule064_family_selected_before_list_arrives_applies_on_set_voices(panel):
    panel.select_language_family("en")
    assert panel.language_choice.GetSelection() == -1
    loaded(panel)
    assert panel.language_choice.GetSelection() == 1
    assert [v.key for v in panel.voices_list.set_calls[-1][0]] == [
        "en_US-a-high",
        "en_US-b-low",
    ]
    assert panel.voices_list.set_calls[-1][1] is False


def test_rule064_family_selected_after_list_applies_immediately(panel):
    loaded(panel)
    panel.select_language_family("de")
    assert panel.language_choice.GetSelection() == 2
    assert [v.key for v in panel.voices_list.objects] == ["de_DE-x-low"]


def test_rule064_wanted_family_applies_once(panel):
    panel.select_language_family("en")
    loaded(panel)
    assert len(panel.voices_list.set_calls) == 1
    panel.set_voices(voices())
    assert len(panel.voices_list.set_calls) == 1


def test_rule064_unknown_family_selects_nothing_and_stays_wanted(panel):
    panel.select_language_family("fr")
    loaded(panel)
    assert panel.language_choice.GetSelection() == -1
    assert panel.voices_list.set_calls == []
    fr = Lang("fr_FR", "fr", "French", "French (France)")
    panel.set_voices(voices() + [online_voice("fr_FR-z-low", fr)])
    assert panel.language_choice.GetSelection() == 2


def test_rule064_showing_language_enables_list_and_buttons_and_focuses_first(panel):
    loaded(panel)
    panel.speaker_choice.SetItems(["old"])
    panel.speaker_choice.Enable(True)
    panel.on_language_selection_change(support.Event(2))
    assert [v.key for v in panel.voices_list.objects] == ["de_DE-x-low"]
    calls = panel.voices_list.fx_calls
    assert ("EnsureVisible", 0) in calls and ("Select", 0) in calls
    assert (
        "SetItemState",
        0,
        support.LIST_STATE_FOCUSED,
        support.LIST_STATE_FOCUSED,
    ) in calls
    assert panel.voices_list.fx_enabled is True
    assert panel.buttons_panel.fx_enabled is True
    assert (
        panel.speaker_choice.fx_items == [] and panel.speaker_choice.fx_enabled is False
    )


def test_rule064_voice_selected_standard_voice_button_states(panel):
    panel.voices_list.selected = online_voice("k", EN, has_rt=True)
    panel.on_voice_selected(None)
    assert panel.download_std_btn.fx_enabled is True
    assert panel.download_rt_btn.fx_enabled is True
    assert panel.speaker_choice.fx_enabled is False


def test_rule064_voice_selected_installed_variants_disable_downloads(panel):
    panel.voices_list.selected = online_voice(
        "k", EN, has_rt=True, std_installed=True, fast_installed=True
    )
    panel.on_voice_selected(None)
    assert panel.download_std_btn.fx_enabled is False
    assert panel.download_rt_btn.fx_enabled is False


def test_rule064_voice_selected_voice_without_rt_disables_rt_download(panel):
    panel.voices_list.selected = online_voice("k", EN)
    panel.on_voice_selected(None)
    assert panel.download_rt_btn.fx_enabled is False


def test_rule064_voice_selected_multi_speaker_fills_speaker_choice(panel):
    panel.voices_list.selected = online_voice(
        "k", EN, num_speakers=2, speakers={"alice": 0, "bob": 1}
    )
    panel.on_voice_selected(None)
    assert panel.speaker_choice.fx_enabled is True
    assert panel.speaker_choice.fx_items == ["alice", "bob"]
    assert panel.speaker_choice.GetSelection() == 0


def test_rule064_voice_selected_with_no_selection_only_clears_speakers(panel):
    panel.speaker_choice.SetItems(["alice"])
    panel.on_voice_selected(None)
    assert panel.speaker_choice.fx_items == []
    assert panel.download_std_btn.fx_enabled is True


def select(panel, voice):
    panel.voices_list.selected = voice


def test_rule_none_preview_starts_playback_and_toggles_label(panel, impl):
    voice = online_voice("en_US-a-high", EN)
    select(panel, voice)
    STATE.thread_future = FakeFuture()
    click(panel, "&Preview")
    assert STATE.threaded == [
        (impl.play_remote_mp3, ("https://example.invalid/en_US-a-high_0.mp3",))
    ]
    assert panel.preview_btn.GetLabel() == "&Stop preview"
    assert voice.preview_requests == [0]


def test_rule_none_preview_multi_speaker_uses_selected_speaker(panel):
    voice = online_voice("k", EN, num_speakers=3, speakers={"a": 0, "b": 1, "c": 2})
    select(panel, voice)
    panel.speaker_choice.SetSelection(2)
    STATE.thread_future = FakeFuture()
    panel.on_preview(None)
    assert voice.preview_requests == [2]


def test_rule_none_preview_without_selection_does_nothing(panel):
    panel.on_preview(None)
    assert STATE.threaded == []
    assert panel.preview_btn.GetLabel() == "&Preview"


def test_rule_none_preview_while_active_purges_sound(panel):
    select(panel, online_voice("k", EN))
    STATE.thread_future = FakeFuture()
    panel.on_preview(None)
    panel.on_preview(None)
    assert STATE.sound_calls == [(None, support.SND_PURGE)]
    assert len(STATE.threaded) == 1
    assert panel.preview_btn.GetLabel() == "&Stop preview"


def test_rule_none_preview_finish_restores_label_and_allows_new_preview(panel):
    select(panel, online_voice("k", EN))
    future = STATE.thread_future = FakeFuture()
    panel.on_preview(None)
    future.complete()
    assert panel.preview_btn.GetLabel() == "&Preview"
    assert STATE.boxes == []
    panel.on_preview(None)
    assert len(STATE.threaded) == 2


def test_rule_none_preview_failure_shows_error(panel):
    select(panel, online_voice("k", EN))
    future = STATE.thread_future = FakeFuture(exc=OSError("offline"))
    panel.on_preview(None)
    future.complete()
    assert panel.preview_btn.GetLabel() == "&Preview"
    assert STATE.boxes == [
        support.Box(
            "Could not play voice preview.\nCheck your connection and try again.",
            "Preview failed",
            ICON_ERROR,
            "MAIN_FRAME",
        )
    ]
    assert [r[1] for r in support.LOG.at("exception")] == ["Voice preview failed"]


def test_rule_none_preview_not_scheduled_resets_label(panel):
    select(panel, online_voice("k", EN))
    STATE.thread_future = None
    panel.on_preview(None)
    assert panel.preview_btn.GetLabel() == "&Preview"
    panel.on_preview(None)
    assert len(STATE.threaded) == 2


@pytest.mark.parametrize(
    "label, kind",
    [("&Download standard variant", "std"), ("Download &fast variant", "rt")],
)
def test_rule064_download_starts_matching_downloader(panel, label, kind):
    voice = online_voice("k", EN, has_rt=True)
    select(panel, voice)
    click(panel, label)
    (downloader,) = STATE.downloaders
    assert (downloader.kind, downloader.voice, downloader.downloaded) == (
        kind,
        voice,
        True,
    )


@pytest.mark.parametrize(
    "label", ["&Download standard variant", "Download &fast variant"]
)
def test_rule064_download_without_selection_does_nothing(panel, label):
    click(panel, label)
    assert STATE.downloaders == []


@pytest.mark.parametrize(
    "label", ["&Download standard variant", "Download &fast variant"]
)
def test_rule064_download_success_invalidates_caches_and_repopulates(
    panel, parent, label
):
    loaded(panel)
    select(panel, online_voice("k", EN, has_rt=True))
    click(panel, label)
    STATE.downloaders[0].success_callback()
    assert parent.invalidations == 1
    assert len(STATE.snak_dialogs) == 1
    assert ("SetFocus",) in panel.voices_list.fx_calls


def test_rule064_download_start_alone_does_not_invalidate_caches(panel, parent):
    select(panel, online_voice("k", EN))
    click(panel, "&Download standard variant")
    assert parent.invalidations == 0 and STATE.snak_dialogs == []


def test_rule_none_play_remote_mp3_decodes_mono_22050_and_plays_wav(impl):
    STATE.http_response = support.FakeHttpResponse(body=b"MP3DATA")
    impl.play_remote_mp3("https://example.invalid/a.mp3")
    assert STATE.http_calls == ["https://example.invalid/a.mp3"]
    assert STATE.decode_calls == [(b"MP3DATA", 1, 22050)]
    ((path, decoded, dir_existed),) = STATE.wav_calls
    assert path.endswith("speaker_0.wav") and decoded == "DECODED" and dir_existed
    assert STATE.sound_calls == [(path, support.SND_FILENAME | support.SND_PURGE)]
    import os

    assert not os.path.exists(os.path.dirname(path))


def test_rule_none_play_remote_mp3_http_error_propagates_before_decoding(impl):
    STATE.http_response = support.FakeHttpResponse(error=OSError("HTTP 404"))
    with pytest.raises(OSError, match="HTTP 404"):
        impl.play_remote_mp3("https://example.invalid/a.mp3")
    assert STATE.decode_calls == [] and STATE.sound_calls == []
