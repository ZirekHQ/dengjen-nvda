"""Speech rate and model scale sliders for the NVDA synth driver.

The rate above normal speed goes to the voice model's `length_scale` down to
`RATE_LENGTH_SCALE_FLOOR`. Sonic's `tts.rate` takes the rest.
"""

import asyncio
import threading
import typing
from collections.abc import Callable
from dataclasses import dataclass
from weakref import WeakKeyDictionary

from logHandler import log

from ..._config import DengjenConfig
from ...domain.model_profiles import profile_for
from ...domain.phrase_cache import phrase_cache
from ...ports.tts_backend import BackendError

RATE_LENGTH_SCALE_FLOOR = 0.75
MAX_MODEL_RATE_SPEEDUP = 1.0 / RATE_LENGTH_SCALE_FLOOR
DEFAULT_SLIDER = 50
_MIN_SCALE = 0.1
_NORMAL_RATE_SLIDER_MAX_STEP = 40


class VoiceScaleState:
    """Per-voice synchronization state shared by persistent pushes and task overrides."""

    __slots__ = (
        "active_override",
        "async_locks",
        "io_lock",
        "meta_lock",
        "persistent_length_scale",
        "version",
    )

    def __init__(self):
        self.io_lock = threading.Lock()
        self.meta_lock = threading.Lock()
        self.async_locks: WeakKeyDictionary = WeakKeyDictionary()
        self.active_override = False
        self.version = 0
        self.persistent_length_scale = None


_FALLBACK_SCALE_STATES: dict[int, VoiceScaleState] = {}
_FALLBACK_SCALE_STATES_LOCK = threading.Lock()


def rate_to_speed(engine_rate):
    """Convert an engine rate step (0-100) to its Sonic speed multiplier."""
    return 0.5 + 0.05 * engine_rate


def speed_to_rate(speed):
    """Convert a Sonic speed multiplier back to an integer engine rate step."""
    return round((speed - 0.5) / 0.05)


def _attached_scale_state(voice):
    state = getattr(voice, "_nvda_scale_state", None)
    return state if isinstance(state, VoiceScaleState) else None


def voice_scale_state(voice) -> VoiceScaleState:
    """Return the `VoiceScaleState` attached to `voice`."""
    state = _attached_scale_state(voice)
    if state is not None:
        return state
    with _FALLBACK_SCALE_STATES_LOCK:
        state = _attached_scale_state(voice) or _FALLBACK_SCALE_STATES.get(id(voice))
        if state is None:
            state = VoiceScaleState()
            try:
                voice._nvda_scale_state = state
            except (AttributeError, TypeError):
                _FALLBACK_SCALE_STATES[id(voice)] = state
        return state


def voice_lock(voice) -> asyncio.Lock:
    """Return the per-loop `asyncio.Lock` serializing temporary overrides on `voice`."""
    state = voice_scale_state(voice)
    loop = asyncio.get_running_loop()
    with state.meta_lock:
        lock = state.async_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            state.async_locks[loop] = lock
        return lock


@dataclass(frozen=True)
class _ScaleSpec:
    multiplier: int
    skip_if_unchanged: bool


SCALE_SETTINGS: typing.Final = {
    "noise_scale": _ScaleSpec(multiplier=3, skip_if_unchanged=False),
    "length_scale": _ScaleSpec(multiplier=2, skip_if_unchanged=False),
    "noise_w": _ScaleSpec(multiplier=3, skip_if_unchanged=True),
}


class RateScale:
    """Rate, rate boost and model scale sliders of one synth driver.

    `tts` returns the driver's speech system, or None when it has none.
    `voice_id` returns the variant-independent id of the current voice.
    `percent_to_param` maps a 0-100 slider value onto a numeric range.
    """

    def __init__(
        self,
        tts: Callable[[], typing.Any],
        voice_id: Callable[[], str],
        percent_to_param: Callable[[float, float, float], float],
    ):
        self._tts = tts
        self._voice_id = voice_id
        self._percent_to_param = percent_to_param
        self.rate_boost = False
        self.raw_engine_rate = None
        self.pushed_length_scale = None
        self._factors = {}

    def _current_voice(self):
        return getattr(getattr(self._tts(), "speech_options", None), "voice", None)

    def set_rate_boost(self, enable):
        """Switch rate boost while keeping the slider position."""
        if enable == self.rate_boost:
            return
        rate = self.get_rate()
        self.rate_boost = enable
        self.set_rate(rate)

    def voice_supports_length_scale(self, voice=None):
        """Return True when `voice`'s model profile exposes `length_scale`."""
        if voice is None:
            voice = self._current_voice()
        if voice is None or voice.model_type is None:
            return False
        return "length_scale" in profile_for(voice.model_type).tunable

    def model_rate_speedup(self, voice=None):
        """Return the ideal model-side speed multiplier (1.0..1/floor) for the active rate."""
        if self.raw_engine_rate is None or not self.voice_supports_length_scale(voice):
            return 1.0
        target_speed = rate_to_speed(self.raw_engine_rate)
        if target_speed <= 1.0:
            return 1.0
        return min(target_speed, MAX_MODEL_RATE_SPEEDUP)

    def applied_model_rate_speedup(self, voice=None):
        """Return the actual model speedup applied to `voice` after rounding and clamping."""
        if voice is None:
            voice = self._current_voice()
        ideal_speedup = self.model_rate_speedup(voice)
        if ideal_speedup <= 1.0:
            return 1.0
        if voice is None or not voice.is_loaded:
            return ideal_speedup
        value = self.get_factor("length_scale")
        base_scale = self._unsplit_scale(voice, "length_scale", value)
        effective_scale = self.effective_scale(voice, "length_scale", value)
        if effective_scale <= 0 or base_scale <= effective_scale:
            return 1.0
        return base_scale / effective_scale

    def slider_to_raw_rate(self, value):
        """Convert an NVDA 0-100 rate value into a raw engine rate step."""
        if self.rate_boost:
            return value
        return int(self._percent_to_param(value, 0, _NORMAL_RATE_SLIDER_MAX_STEP))

    def _is_pushed_length_scale(self, voice, effective):
        pushed = self.pushed_length_scale
        return (
            pushed is not None
            and pushed[0] is voice
            and pushed[1] is voice.default_scales
            and pushed[2] == effective
        )

    def sync_length_scale(self):
        """Push effective `length_scale` only when it differs from the last pushed value."""
        voice = self._tts().speech_options.voice
        if not voice.is_loaded or not self.voice_supports_length_scale(voice):
            return
        value = self.get_factor("length_scale")
        effective = self.effective_scale(voice, "length_scale", value)
        if self._is_pushed_length_scale(voice, effective):
            return
        self.apply_factor("length_scale", value)

    def invalidate_pushed_length_scale(self):
        """Mark the cached backend `length_scale` dirty and clear the phrase cache."""
        self.pushed_length_scale = None
        phrase_cache.clear()

    def restore_raw_engine_rate(self, raw_rate, push_scale=True):
        """Restore the raw engine rate and resync Sonic rate and `length_scale`."""
        self.raw_engine_rate = raw_rate
        tts = self._tts()
        if tts is None:
            return
        if raw_rate is None:
            tts.speech_options.rate = None
            if push_scale:
                self.sync_length_scale()
            return
        self.apply_rate_split(push_scale=push_scale)

    def apply_rate_split(self, push_scale=True):
        """Split the raw engine rate between `voice.length_scale` and Sonic `tts.rate`."""
        tts = self._tts()
        if self.raw_engine_rate is None or tts is None:
            return
        speedup = self.applied_model_rate_speedup()
        if speedup <= 1.0:
            tts.rate = self.raw_engine_rate
        else:
            target_speed = rate_to_speed(self.raw_engine_rate)
            tts.rate = speed_to_rate(target_speed / speedup)
        if push_scale:
            self.sync_length_scale()

    def get_rate(self):
        """Return the user-facing NVDA rate percentage (0-100)."""
        raw = self.raw_engine_rate
        if raw is None:
            raw = self._tts().rate
        if self.rate_boost:
            return raw
        return int(min(_NORMAL_RATE_SLIDER_MAX_STEP, raw) * 2.5)

    def set_rate(self, value):
        """Store the raw engine rate for slider `value` and apply the model/Sonic split."""
        self.raw_engine_rate = self.slider_to_raw_rate(value)
        self.apply_rate_split()

    def set_inline_rate(self, value):
        """Apply an inline rate command's slider `value` without pushing `length_scale`."""
        self.raw_engine_rate = self.slider_to_raw_rate(value)
        self.apply_rate_split(push_scale=False)

    def get_factor(self, name):
        """Return the 0-100 slider value of scale setting `name`."""
        key = (self._voice_id(), name)
        if key not in self._factors:
            self._factors[key] = self._saved_factor(*key)
        return self._factors[key]

    @staticmethod
    def _saved_factor(voice_id, name):
        if voice_id not in DengjenConfig:
            return DEFAULT_SLIDER
        try:
            saved = int(DengjenConfig[voice_id].get(name, DEFAULT_SLIDER))
        except (TypeError, ValueError):
            return DEFAULT_SLIDER
        return saved if 0 <= saved <= 100 else DEFAULT_SLIDER

    def set_factor(self, name, value):
        """Save slider `value` of scale setting `name` for the current voice and push it to a loaded voice."""
        voice_id = self._voice_id()
        key = (voice_id, name)
        if SCALE_SETTINGS[name].skip_if_unchanged and self._factors.get(key) == value:
            return
        self._factors[key] = value
        DengjenConfig.setdefault(voice_id, {})[name] = value
        self.apply_factor(name, value)

    def apply_factor(self, name, value):
        """Push slider `value` of scale setting `name` to a loaded voice without saving it.

        A `length_scale` change also reapplies the rate split. The phrase cache is cleared.
        """
        if name == "length_scale":
            self.apply_rate_split(push_scale=False)
        voice = self._tts().speech_options.voice
        if voice.is_loaded:
            self._push_or_log(voice, name, value)
        phrase_cache.clear()

    def _push_or_log(self, voice, name, value):
        try:
            self._push_scale(voice, name, value)
        except BackendError:
            if name == "length_scale":
                self.pushed_length_scale = None
            log.exception(f"Could not apply {name}: the speech engine is unreachable")

    def _scaled(self, voice, name, value):
        """Map slider `value` from the minimum scale at 0 to the voice default at 50.

        Above 50 the map goes on to the default times the multiplier at 100.
        """
        default = getattr(voice.default_scales, name)
        if value == DEFAULT_SLIDER:
            return default
        if value < DEFAULT_SLIDER:
            return self._percent_to_param(value * 2, _MIN_SCALE, default)
        return self._percent_to_param(
            (value - DEFAULT_SLIDER) * 2,
            default,
            default * SCALE_SETTINGS[name].multiplier,
        )

    def _unsplit_scale(self, voice, name, value):
        if value == DEFAULT_SLIDER:
            return getattr(voice.default_scales, name)
        return max(_MIN_SCALE, round(self._scaled(voice, name, value), 2))

    def effective_scale(self, voice, name, value):
        """Return the scale to push to `voice` for slider `value`, rate split included."""
        speedup = self.model_rate_speedup(voice) if name == "length_scale" else 1.0
        if value == DEFAULT_SLIDER and speedup <= 1.0:
            return getattr(voice.default_scales, name)
        base = self._scaled(voice, name, value)
        if speedup > 1.0:
            base /= speedup
        return max(_MIN_SCALE, round(base, 2))

    def _push_scale(self, voice, name, value):
        effective = self.effective_scale(voice, name, value)
        if name != "length_scale":
            setattr(voice, name, effective)
            return
        state = voice_scale_state(voice)
        with state.io_lock:
            state.version += 1
            state.persistent_length_scale = effective
            if not state.active_override:
                setattr(voice, name, effective)
            self.pushed_length_scale = (voice, voice.default_scales, effective)

    def reapply(self):
        """Reapply the rate split and every scale slider, for a voice that just loaded."""
        self.apply_rate_split(push_scale=False)
        for name in SCALE_SETTINGS:
            self.apply_factor(name, self.get_factor(name))

    def task_length_scale(self, voice):
        """Return the current effective `length_scale` for `voice`, or None."""
        if not voice.is_loaded or not self.voice_supports_length_scale(voice):
            return None
        return self.effective_scale(
            voice, "length_scale", self.get_factor("length_scale")
        )
