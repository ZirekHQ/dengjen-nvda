# Copyright (c) 2026 Musharraf Omer, Ali Ustek, and contributors
# This file is covered by the GNU General Public License.

"""Effects for a stream of 16-bit mono speech: loudness, night mode and stereo panning."""

import array
import math

_INT16_MAX = 32767
_SAMPLE_WIDTH = 2

_TARGET_RMS = 0.20
_SILENCE_RMS = 0.01
_MAX_GAIN = 4.0
# Tuned as two weights, not derived as 1 - x.
_KEPT_GAIN_WEIGHT = 0.85
_TARGET_GAIN_WEIGHT = 0.15
_PEAK_LIMIT = int(0.95 * _INT16_MAX)

_NIGHT_MODE_GAIN = 0.55
_NIGHT_MODE_HIGHFREQ_DAMP = 0.40


def _split_whole_samples(data: bytes) -> tuple[bytes, bytes]:
    """Split data into its whole samples and the leftover byte."""
    end = len(data) - len(data) % _SAMPLE_WIDTH
    return data[:end], data[end:]


def _next_gain(gain: float | None, samples: array.array) -> float:
    """Return the gain for this chunk. A gain of None means no chunk has set it."""
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / _INT16_MAX
    if rms < _SILENCE_RMS:
        return 1.0 if gain is None else gain
    target = min(_TARGET_RMS / rms, _MAX_GAIN)
    if gain is None:
        return target
    return _KEPT_GAIN_WEIGHT * gain + _TARGET_GAIN_WEIGHT * target


def _attenuated(samples: array.array, gain: float) -> array.array:
    return array.array("h", (int(s * gain) for s in samples))


def _amplified(samples: array.array, gain: float) -> array.array:
    return array.array(
        "h",
        (max(-_PEAK_LIMIT, min(_PEAK_LIMIT, int(s * gain))) for s in samples),
    )


def _softened(samples: array.array, previous: int) -> tuple[array.array, int]:
    """Low-pass and attenuate; also return the filter state for the next chunk."""
    softened = array.array("h")
    for sample in samples:
        previous = int(
            _NIGHT_MODE_HIGHFREQ_DAMP * sample
            + (1.0 - _NIGHT_MODE_HIGHFREQ_DAMP) * previous
        )
        softened.append(int(previous * _NIGHT_MODE_GAIN))
    return softened, previous


def _constant_power_gains(pan: float) -> tuple[float, float]:
    """Return (left, right) gains for a pan from -1 (left) to 1 (right)."""
    angle = (pan + 1.0) / 2.0 * (math.pi / 2.0)
    return math.cos(angle), math.sin(angle)


def _panned(samples: array.array, gains: tuple[float, float]) -> array.array:
    return array.array("h", (int(s * gain) for s in samples for gain in gains))


class LoudnessMemory:
    """The normalize gain, kept across the speech of one voice.

    A gain of None means no chunk has set it. `for_voice` clears the gain when
    the voice differs from the last voice passed to it, and returns a view bound to
    a run of consecutive `for_voice` calls with the same voice. A write through a
    view from an earlier run is dropped, even when that voice is current again.
    """

    def __init__(self):
        self.gain: float | None = None
        self._voice_key = None
        self._generation = 0

    def for_voice(self, voice_key) -> "_VoiceLoudness":
        if voice_key != self._voice_key:
            self._voice_key = voice_key
            self._generation += 1
            self.gain = None
        return _VoiceLoudness(self, self._generation)


class _VoiceLoudness:
    def __init__(self, memory: LoudnessMemory, generation: int):
        self._memory = memory
        self._generation = generation

    @property
    def gain(self) -> float | None:
        return self._memory.gain

    def for_voice(self, voice_key) -> "_VoiceLoudness":
        return self._memory.for_voice(voice_key)

    @gain.setter
    def gain(self, value: float | None):
        if self._memory._generation == self._generation:
            self._memory.gain = value


class AudioStreamProcessor:
    """Applies the enabled effects to a stream of chunks, keeping state between them.

    `volume` is a percentage applied last, after every other effect. Output is interleaved stereo with spatial_audio, otherwise mono.
    `loudness` holds the normaliser gain; share one between processors to keep the gain across them.
    """

    def __init__(
        self,
        normalize: bool = False,
        night_mode: bool = False,
        spatial_audio: bool = False,
        pan: float = 0.0,
        volume: float | None = None,
        loudness: LoudnessMemory | None = None,
    ):
        self.volume = 100 if volume is None else volume
        self.loudness = LoudnessMemory() if loudness is None else loudness
        self.normalize = normalize
        self.night_mode = night_mode
        self.spatial_audio = spatial_audio
        # This argument order clamps a NaN pan to 1.0.
        self.pan = max(-1.0, min(1.0, pan))

        self._stereo_gains = _constant_power_gains(self.pan)
        self._remainder = b""
        self._night_mode_prev = 0

    def process_chunk(self, chunk: bytes) -> bytes:
        """Return the processed whole samples, holding back a trailing odd byte."""
        data, self._remainder = _split_whole_samples(self._remainder + chunk)
        if not data:
            return b""

        samples = array.array("h", data)
        if self.normalize:
            gain = _next_gain(self.loudness.gain, samples)
            self.loudness.gain = gain
            samples = _amplified(samples, gain)
        if self.night_mode:
            samples, self._night_mode_prev = _softened(samples, self._night_mode_prev)
        if self.spatial_audio:
            samples = _panned(samples, self._stereo_gains)
        if self.volume != 100:
            samples = _attenuated(samples, min(self.volume, 100) / 100)
        return samples.tobytes()

    def flush(self) -> bytes:
        """Discard a held odd byte. Gain and filter state stay."""
        self._remainder = b""
        return b""
