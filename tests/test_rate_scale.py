"""
Tests for adapters/nvda/rate_scale.py: the rate, rate boost and model scale
sliders the synth driver delegates to. The driver-level behaviour is pinned in
test_synth_driver.py; these cover the edges a real driver does not reach.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import config
import pytest
from dengjen_neural_voices.adapters.nvda import rate_scale
from dengjen_neural_voices.domain.tts_system import Scales
from dengjen_neural_voices.ports.tts_backend import BackendError

SECTION = "dengjen_neural_voices"
VOICE_ID = "en_US-test-medium"
DEFAULTS = Scales(length_scale=1.0, noise_scale=0.667, noise_w=0.8)


def _percent_to_param(percent, min_val, max_val):
    return min_val + (max_val - min_val) * percent / 100


def _voice(model_type="piper", *, is_loaded=True):
    return SimpleNamespace(
        model_type=model_type,
        is_loaded=is_loaded,
        default_scales=DEFAULTS,
        length_scale=DEFAULTS.length_scale,
        noise_scale=DEFAULTS.noise_scale,
        noise_w=DEFAULTS.noise_w,
    )


def _tts(voice):
    return SimpleNamespace(rate=50, speech_options=SimpleNamespace(voice=voice, rate=7))


def _controller(tts):
    return rate_scale.RateScale(lambda: tts, lambda: VOICE_ID, _percent_to_param)


@pytest.fixture(autouse=True)
def _no_saved_settings():
    config.conf["speech"][SECTION].clear()


class _Unwritable:
    __slots__ = ()


class _UnreachableVoice:
    model_type = "piper"
    is_loaded = True
    default_scales = DEFAULTS
    noise_scale = DEFAULTS.noise_scale
    noise_w = DEFAULTS.noise_w

    @property
    def length_scale(self):
        return DEFAULTS.length_scale

    @length_scale.setter
    def length_scale(self, value):
        raise BackendError("engine gone")


class TestVoiceScaleState:
    def test_a_voice_that_refuses_new_attributes_still_gets_one_shared_state(self):
        voice = _Unwritable()

        first = rate_scale.voice_scale_state(voice)

        assert rate_scale.voice_scale_state(voice) is first

    def test_each_event_loop_gets_its_own_voice_lock(self):
        voice = _voice()

        async def locks():
            return rate_scale.voice_lock(voice), rate_scale.voice_lock(voice)

        first_a, first_b = asyncio.run(locks())
        second_a, _ = asyncio.run(locks())

        assert first_a is first_b
        assert second_a is not first_a


class TestRateSplit:
    def test_a_voice_without_a_model_type_takes_the_whole_rate_in_sonic(self):
        tts = _tts(_voice(model_type=None))
        controller = _controller(tts)

        controller.set_rate(100)

        assert tts.rate == 40
        assert tts.speech_options.voice.length_scale == DEFAULTS.length_scale

    def test_with_no_speech_system_a_restored_rate_is_only_stored(self):
        controller = _controller(None)

        controller.restore_raw_engine_rate(20)
        controller.apply_rate_split()

        assert controller.get_rate() == 50
        assert controller.voice_supports_length_scale() is False

    def test_restoring_no_rate_clears_the_task_rate_and_resyncs_length_scale(self):
        tts = _tts(_voice())
        controller = _controller(tts)

        controller.restore_raw_engine_rate(None)

        assert tts.speech_options.rate is None
        assert controller.pushed_length_scale == (
            tts.speech_options.voice,
            DEFAULTS,
            DEFAULTS.length_scale,
        )

    def test_an_unloaded_voice_is_split_with_the_ideal_model_speedup(self):
        tts = _tts(_voice(is_loaded=False))
        controller = _controller(tts)

        controller.set_rate(100)

        assert controller.applied_model_rate_speedup() == pytest.approx(
            rate_scale.MAX_MODEL_RATE_SPEEDUP
        )
        assert tts.rate == 28


class TestTaskLengthScale:
    @pytest.mark.parametrize(
        "voice",
        [_voice(is_loaded=False), _voice(model_type="kokoro")],
        ids=["unloaded", "untunable"],
    )
    def test_is_none_when_the_voice_cannot_take_it(self, voice):
        controller = _controller(_tts(voice))
        controller.set_rate(100)

        assert controller.task_length_scale(voice) is None

    def test_carries_the_rate_split_for_a_tunable_voice(self):
        voice = _voice()
        controller = _controller(_tts(voice))
        controller.set_rate(100)

        assert controller.task_length_scale(voice) == pytest.approx(0.75)


class TestSliderMapping:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("noise_scale", [0.1, 0.38, 0.67, 1.33, 2.0]),
            ("length_scale", [0.1, 0.55, 1.0, 1.5, 2.0]),
            ("noise_w", [0.1, 0.45, 0.8, 1.6, 2.4]),
        ],
    )
    def test_the_slider_runs_from_the_floor_through_the_default_to_the_maximum(
        self, name, expected
    ):
        voice = _voice()
        controller = _controller(_tts(voice))

        scales = [
            controller.effective_scale(voice, name, value)
            for value in (0, 25, 50, 75, 100)
        ]

        assert scales == pytest.approx(expected, abs=0.005)

    @pytest.mark.parametrize("name", ["noise_scale", "length_scale", "noise_w"])
    def test_the_slider_has_no_jump_at_the_default(self, name):
        voice = _voice()
        controller = _controller(_tts(voice))

        below, middle, above = (
            controller.effective_scale(voice, name, value) for value in (49, 50, 51)
        )

        assert below < middle < above
        assert above - below < 0.06

    @pytest.mark.parametrize("name", ["noise_scale", "length_scale", "noise_w"])
    def test_a_higher_slider_never_gives_a_lower_scale(self, name):
        voice = _voice()
        controller = _controller(_tts(voice))

        scales = [
            controller.effective_scale(voice, name, value) for value in range(101)
        ]

        assert scales == sorted(scales)


class TestPerVoiceFactors:
    @staticmethod
    def _switchable_controller():
        current = {"id": "voice_a"}
        controller = rate_scale.RateScale(
            lambda: _tts(_voice()), lambda: current["id"], _percent_to_param
        )
        return controller, current

    def test_a_value_set_on_one_voice_does_not_carry_to_the_next(self):
        controller, current = self._switchable_controller()
        controller.set_factor("noise_scale", 80)

        current["id"] = "voice_b"

        assert controller.get_factor("noise_scale") == 50

    def test_the_value_comes_back_when_the_voice_does(self):
        controller, current = self._switchable_controller()
        controller.set_factor("noise_w", 80)
        current["id"] = "voice_b"
        controller.set_factor("noise_w", 20)

        current["id"] = "voice_a"

        assert controller.get_factor("noise_w") == 80

    @pytest.mark.parametrize("name", ["noise_scale", "length_scale", "noise_w"])
    def test_a_value_is_saved_for_its_voice(self, name):
        controller, _current = self._switchable_controller()

        controller.set_factor(name, 80)

        assert config.conf["speech"][SECTION]["voice_a"][name] == 80

    def test_a_saved_value_is_read_back_by_a_new_controller(self):
        first, _current = self._switchable_controller()
        first.set_factor("length_scale", 30)

        second, _current = self._switchable_controller()

        assert second.get_factor("length_scale") == 30

    def test_each_voice_reads_its_own_saved_value(self):
        controller, current = self._switchable_controller()
        controller.set_factor("noise_scale", 80)
        current["id"] = "voice_b"
        controller.set_factor("noise_scale", 20)
        fresh, fresh_current = self._switchable_controller()

        fresh_current["id"] = "voice_b"

        assert fresh.get_factor("noise_scale") == 20

    def test_a_voice_with_no_saved_value_reads_fifty(self):
        controller, current = self._switchable_controller()
        controller.set_factor("noise_scale", 80)

        current["id"] = "voice_never_tuned"

        assert controller.get_factor("noise_scale") == 50

    def test_reapplying_a_voice_saves_nothing_for_it(self):
        controller, current = self._switchable_controller()
        current["id"] = "voice_never_tuned"

        controller.reapply()

        assert "voice_never_tuned" not in config.conf["speech"][SECTION]

    def test_syncing_the_length_scale_saves_nothing_for_an_untuned_voice(self):
        controller, current = self._switchable_controller()
        current["id"] = "voice_never_tuned"

        controller.sync_length_scale()

        assert "voice_never_tuned" not in config.conf["speech"][SECTION]

    @pytest.mark.parametrize(
        ("stored", "expected"), [("80", 80), (80, 80), ("junk", 50), ("150", 50)]
    )
    def test_a_saved_value_is_read_as_a_slider_position(self, stored, expected):
        config.conf["speech"][SECTION]["voice_a"] = {"noise_scale": stored}
        controller, _current = self._switchable_controller()

        assert controller.get_factor("noise_scale") == expected

    def test_the_new_voice_gets_its_own_value_when_it_loads(self):
        voice = _voice()
        current = {"id": "voice_a"}
        controller = rate_scale.RateScale(
            lambda: _tts(voice), lambda: current["id"], _percent_to_param
        )
        controller.set_factor("noise_scale", 100)
        current["id"] = "voice_b"

        controller.reapply()

        assert voice.noise_scale == pytest.approx(DEFAULTS.noise_scale)


class TestScaleFactors:
    def test_an_unchanged_noise_w_is_not_pushed_again(self):
        voice = _voice()
        controller = _controller(_tts(voice))
        controller.set_factor("noise_w", 75)
        assert voice.noise_w == pytest.approx(round(0.8 * 2, 2))
        voice.noise_w = "untouched"

        controller.set_factor("noise_w", 75)

        assert voice.noise_w == "untouched"

    def test_an_unchanged_noise_scale_is_pushed_again(self):
        voice = _voice()
        controller = _controller(_tts(voice))
        controller.set_factor("noise_scale", 75)
        voice.noise_scale = "stale"

        controller.set_factor("noise_scale", 75)

        assert voice.noise_scale == pytest.approx(round(0.667 * 2, 2))

    def test_an_unreachable_engine_forgets_the_pushed_length_scale_and_logs(
        self, monkeypatch
    ):
        log = MagicMock()
        monkeypatch.setattr(rate_scale, "log", log)
        controller = _controller(_tts(_UnreachableVoice()))
        controller.pushed_length_scale = ("stale",)

        controller.set_factor("length_scale", 70)

        assert controller.pushed_length_scale is None
        assert controller.get_factor("length_scale") == 70
        log.exception.assert_called_once()

    def test_a_slider_is_never_pushed_below_the_minimum_scale(self):
        voice = _voice()
        controller = _controller(_tts(voice))
        controller.set_rate(100)

        controller.set_factor("length_scale", 0)

        assert voice.length_scale == pytest.approx(0.1)
