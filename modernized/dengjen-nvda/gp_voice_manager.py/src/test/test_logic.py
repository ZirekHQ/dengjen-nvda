"""voice_manager_logic: RULE-064 (download list), RULE-069 (removal), RULE-NONE-voice-manager."""

import dataclasses
import types

import pytest
from support import Lang, online_voice


def test_rule_none_synth_name_constant(impl):
    assert impl.logic.DENGJEN_SYNTH_NAME == "dengjen_neural_voices"


def test_rule_none_display_name_is_name_and_variant(impl):
    voice = types.SimpleNamespace(name="amy", variant="fast")
    assert impl.logic.installed_voice_display_name(voice) == "amy (fast)"


@pytest.mark.parametrize(
    "raw, clean",
    [
        ("# Title\n**bold** text", " Title\nbold text"),
        ("a#b*c", "abc"),
        ("## ** ##", "  "),
        ("", ""),
        ("plain é text", "plain é text"),
    ],
)
def test_rule_none_sanitize_model_card_strips_hash_and_star(impl, raw, clean):
    assert impl.logic.sanitize_model_card(raw) == clean


@pytest.mark.parametrize(
    "key, voice_id",
    [
        ("en_US-lessac-medium+RT", "en_US-lessac-medium"),
        ("en_US-lessac-medium", "en_US-lessac-medium"),
        ("a+RTb+RT", "ab"),
        ("+RT", ""),
    ],
)
def test_rule069_voice_id_from_key_removes_every_rt_marker(impl, key, voice_id):
    assert impl.logic.voice_id_from_key(key) == voice_id


def test_rule069_active_voice_matches_standard_key(impl):
    assert impl.logic.is_active_voice(
        "dengjen_neural_voices", "en_US-lessac-medium", "en_US-lessac-medium"
    )


def test_rule069_active_voice_matches_rt_key_against_standard_voice(impl):
    assert impl.logic.is_active_voice(
        "dengjen_neural_voices", "en_US-lessac-medium", "en_US-lessac-medium+RT"
    )


@pytest.mark.parametrize(
    "synth_name, synth_voice",
    [
        ("oneCore", "en_US-lessac-medium"),
        ("Dengjen_Neural_Voices", "en_US-lessac-medium"),
        ("my_dengjen_synth", "en_US-lessac-medium"),
        ("dengjen_neural_voices", "en_US-amy-medium"),
        ("dengjen_neural_voices", "en_US-lessac-medium+RT"),
    ],
)
def test_rule069_active_voice_requires_exact_synth_name_and_voice(
    impl, synth_name, synth_voice
):
    assert not impl.logic.is_active_voice(
        synth_name, synth_voice, "en_US-lessac-medium"
    )


def test_rule069_inconsistency_active_exact_match_but_list_state_substring_match(impl):
    name = "my_dengjen_synth"
    assert impl.logic.is_active_voice(name, "v", "v") is False
    assert impl.logic.installed_list_state([1, 2], name).is_dengjen_synth is True


def _langs():
    return (
        Lang("en_US", "en", "English", "English (United States)"),
        Lang("de_DE", "de", "German", "German (Germany)"),
        Lang("ar_JO", "ar", "Arabic", "Arabic (Jordan)"),
    )


def test_rule064_group_by_language_sorts_languages_by_english_name_and_voices_by_key(
    impl,
):
    en, de, ar = _langs()
    v_b, v_a = online_voice("en_US-b-low", en), online_voice("en_US-a-high", en)
    v_de, v_ar = online_voice("de_DE-x-low", de), online_voice("ar_JO-y-low", ar)
    languages, grouped = impl.logic.group_voices_by_language([v_b, v_de, v_a, v_ar])
    assert languages == [ar, en, de]
    assert grouped[en] == [v_a, v_b]
    assert grouped[de] == [v_de]
    assert set(grouped) == {en, de, ar}


def test_rule064_group_by_language_of_nothing_is_empty(impl):
    assert impl.logic.group_voices_by_language([]) == ([], {})


def test_rule064_first_language_index_returns_first_matching_family(impl):
    en, de, ar = _langs()
    en_gb = Lang("en_GB", "en", "English", "English (United Kingdom)")
    assert impl.logic.first_language_index([ar, de, en, en_gb], "en") == 2
    assert impl.logic.first_language_index([ar, de, en], "ar") == 0


@pytest.mark.parametrize("family", ["xx", "", None])
def test_rule064_first_language_index_none_when_family_missing(impl, family):
    assert impl.logic.first_language_index(list(_langs()), family) is None
    assert impl.logic.first_language_index([], "en") is None


@pytest.mark.parametrize(
    "count, buttons, remove",
    [(0, False, False), (1, True, False), (2, True, True), (5, True, True)],
)
def test_rule069_installed_list_state_voice_count_thresholds(
    impl, count, buttons, remove
):
    state = impl.logic.installed_list_state(list(range(count)), "dengjen_neural_voices")
    assert (state.buttons_enabled, state.remove_enabled, state.is_dengjen_synth) == (
        buttons,
        remove,
        True,
    )


@pytest.mark.parametrize(
    "synth_name, expected",
    [
        ("dengjen_neural_voices", True),
        ("DENGJEN", True),
        ("my_dengjen_synth", True),
        ("oneCore", False),
        ("", False),
    ],
)
def test_rule069_installed_list_state_dengjen_substring_is_case_insensitive(
    impl, synth_name, expected
):
    assert impl.logic.installed_list_state([1], synth_name).is_dengjen_synth is expected


def test_rule069_installed_list_state_is_frozen(impl):
    state = impl.logic.installed_list_state([1], "x")
    with pytest.raises(dataclasses.FrozenInstanceError):
        state.buttons_enabled = False


def _state(impl, **kw):
    return impl.logic.download_button_state(
        online_voice("k", Lang("en_US", "en", "English", "d"), **kw)
    )


def test_rule064_download_state_plain_voice(impl):
    state = _state(impl)
    assert (
        state.std_enabled,
        state.rt_enabled,
        state.speaker_enabled,
        state.speakers,
    ) == (
        True,
        False,
        False,
        (),
    )


def test_rule064_download_state_installed_standard_disables_std(impl):
    assert _state(impl, std_installed=True).std_enabled is False


@pytest.mark.parametrize(
    "has_rt, fast_installed, rt_enabled",
    [
        (True, False, True),
        (True, True, False),
        (False, False, False),
        (False, True, False),
    ],
)
def test_rule064_download_state_rt_needs_variant_and_not_installed(
    impl, has_rt, fast_installed, rt_enabled
):
    assert (
        _state(impl, has_rt=has_rt, fast_installed=fast_installed).rt_enabled
        is rt_enabled
    )


def test_rule064_download_state_multi_speaker_lists_speaker_names(impl):
    state = _state(impl, num_speakers=2, speakers={"alice": 0, "bob": 1})
    assert state.speaker_enabled is True
    assert state.speakers == ("alice", "bob")


@pytest.mark.parametrize("num_speakers", [0, 1])
def test_rule064_download_state_single_speaker_hides_speakers_even_with_map(
    impl, num_speakers
):
    state = _state(impl, num_speakers=num_speakers, speakers={"alice": 0})
    assert (state.speaker_enabled, state.speakers) == (False, ())


def test_rule064_download_state_is_frozen(impl):
    with pytest.raises(dataclasses.FrozenInstanceError):
        _state(impl).std_enabled = False
