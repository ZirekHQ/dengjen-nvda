"""Tests for AudioSettings
(addon/synthDrivers/dengjen_neural_voices/adapters/nvda/audio_settings.py)."""

from unittest.mock import MagicMock

import pytest
from dengjen_neural_voices.adapters.nvda import audio_settings
from dengjen_neural_voices.adapters.nvda.speech_sequencer import TaskEffects


@pytest.fixture
def clear(monkeypatch):
    spy = MagicMock()
    monkeypatch.setattr(audio_settings.phrase_cache, "clear", spy)
    return spy


def _percent_to_param(percent, min_val, max_val):
    return min_val + (max_val - min_val) * percent / 100


class TestSwitches:
    def test_every_setting_starts_off(self):
        settings = audio_settings.AudioSettings()

        assert (
            settings.night_mode,
            settings.normalize_audio,
            settings.spatial_audio,
            settings.structural_reading,
            settings.sentence_pause,
        ) == (False, False, False, False, 0)

    @pytest.mark.parametrize("name", ["night_mode", "normalize_audio", "spatial_audio"])
    def test_a_rendering_switch_stores_a_bool_and_clears_the_cache(self, clear, name):
        settings = audio_settings.AudioSettings()

        getattr(settings, f"set_{name}")(1)

        assert getattr(settings, name) is True
        clear.assert_called_once_with()

    def test_structural_reading_stores_a_bool_and_keeps_the_cache(self, clear):
        settings = audio_settings.AudioSettings()

        settings.set_structural_reading("yes")

        assert settings.structural_reading is True
        clear.assert_not_called()

    def test_disabling_spatial_audio_keeps_the_cache(self, clear):
        settings = audio_settings.AudioSettings()
        settings.spatial_audio = True

        settings.disable_spatial_audio()

        assert settings.spatial_audio is False
        clear.assert_not_called()


class TestSentencePause:
    @pytest.mark.parametrize(
        ("value", "stored"), [(150, 100), (-5, 0), ("30", 30), (12.9, 12)]
    )
    def test_the_slider_is_clamped_to_a_whole_percent_and_clears_the_cache(
        self, clear, value, stored
    ):
        settings = audio_settings.AudioSettings()

        settings.set_sentence_pause(value, lambda: None)

        assert settings.sentence_pause == stored
        clear.assert_called_once_with()

    def test_the_cache_is_cleared_after_the_pause_applies(self, clear):
        settings = audio_settings.AudioSettings()
        order = []
        clear.side_effect = lambda: order.append("clear")

        settings.set_sentence_pause(
            40, lambda: order.append(("apply", settings.sentence_pause))
        )

        assert order == [("apply", 40), "clear"]

    def test_a_failed_apply_keeps_the_cache(self, clear):
        settings = audio_settings.AudioSettings()

        def fail():
            raise RuntimeError("no speech options")

        with pytest.raises(RuntimeError):
            settings.set_sentence_pause(40, fail)

        clear.assert_not_called()

    def test_no_pause_is_added_at_zero(self):
        settings = audio_settings.AudioSettings()
        percent_to_param = MagicMock()

        assert settings.sentence_silence_ms(percent_to_param) is None
        percent_to_param.assert_not_called()

    @pytest.mark.parametrize(("pause", "ms"), [(1, 5), (40, 200), (100, 500)])
    def test_the_slider_maps_onto_the_maximum_pause(self, pause, ms):
        settings = audio_settings.AudioSettings()
        settings.sentence_pause = pause

        assert settings.sentence_silence_ms(_percent_to_param) == ms

    def test_the_pause_is_a_whole_number_of_milliseconds(self):
        settings = audio_settings.AudioSettings()
        settings.sentence_pause = 1

        silence = settings.sentence_silence_ms(lambda *_: 7.9)

        assert (silence, type(silence)) == (7, int)


class TestTaskEffects:
    def test_the_switches_reach_their_own_effects_with_no_pan(self):
        settings = audio_settings.AudioSettings()
        settings.night_mode = True
        settings.structural_reading = True
        focus_pan = MagicMock()

        effects = settings.task_effects(focus_pan)

        assert effects == TaskEffects(
            normalize=False,
            spatial_audio=False,
            night_mode=True,
            structural_reading=True,
            pan=0.0,
        )
        focus_pan.assert_not_called()

    def test_spatial_audio_takes_the_focus_pan(self):
        settings = audio_settings.AudioSettings()
        settings.spatial_audio = True
        settings.normalize_audio = True

        effects = settings.task_effects(lambda: -0.4)

        assert (effects.spatial_audio, effects.normalize, effects.pan) == (
            True,
            True,
            -0.4,
        )
