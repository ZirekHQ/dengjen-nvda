"""Audio effect switches and the sentence pause slider for the NVDA synth driver."""

from collections.abc import Callable

from ...domain.phrase_cache import phrase_cache
from .speech_sequencer import TaskEffects

MAX_SENTENCE_PAUSE_MS = 500


class AudioSettings:
    """Holds one driver's audio effect switches and sentence pause slider.

    A change to night mode, normalization, spatial audio or the sentence pause
    clears the phrase cache. A change to structural reading keeps it.
    """

    def __init__(self):
        self.night_mode = False
        self.normalize_audio = False
        self.spatial_audio = False
        self.structural_reading = False
        self.sentence_pause = 0

    def set_night_mode(self, value):
        self.night_mode = bool(value)
        phrase_cache.clear()

    def set_normalize_audio(self, value):
        self.normalize_audio = bool(value)
        phrase_cache.clear()

    def set_spatial_audio(self, value):
        self.spatial_audio = bool(value)
        phrase_cache.clear()

    def disable_spatial_audio(self):
        """Turn spatial audio off and keep the phrase cache."""
        self.spatial_audio = False

    def set_structural_reading(self, value):
        self.structural_reading = bool(value)

    def set_sentence_pause(self, value, apply: Callable[[], None]):
        """Store the slider value clamped to a whole percent from 0 to 100.

        `apply` runs before the phrase cache is cleared, and an error from it
        leaves the cache untouched. The stored value stays when `apply` raises.
        """
        self.sentence_pause = max(0, min(100, int(value)))
        apply()
        phrase_cache.clear()

    def sentence_silence_ms(self, percent_to_param: Callable[[float, int, int], float]):
        """Return the pause after each sentence in milliseconds, or None at 0."""
        if self.sentence_pause == 0:
            return None
        return int(percent_to_param(self.sentence_pause, 0, MAX_SENTENCE_PAUSE_MS))

    def task_effects(self, focus_pan: Callable[[], float]) -> TaskEffects:
        """Return the effects for new speech tasks; `focus_pan` runs only with spatial audio on."""
        return TaskEffects(
            normalize=self.normalize_audio,
            spatial_audio=self.spatial_audio,
            night_mode=self.night_mode,
            structural_reading=self.structural_reading,
            pan=focus_pan() if self.spatial_audio else 0.0,
        )
