# Copyright (c) 2026 Musharraf Omer, Ali Ustek, and contributors
# This file is covered by the GNU General Public License.

"""Loudness ceiling for audio_processing.py: negative samples stop at the same limit."""

import array
import os

import pytest

from tests.conftest import SYNTH_PKG_DIR, load_module_from_path

audio_proc = load_module_from_path(
    "dengjen_neural_voices.domain._audio_ceiling_under_test",
    os.path.join(SYNTH_PKG_DIR, "domain", "audio_processing.py"),
    package="dengjen_neural_voices.domain",
)
AudioStreamProcessor = audio_proc.AudioStreamProcessor

CEILING = 31128


def pcm(*samples):
    return array.array("h", samples).tobytes()


def quiet_spike(value):
    """One sample among zeros, so the first gain is exactly 1."""
    return pcm(value, *[0] * 19999)


def boosted_spike(value):
    """For 6554 <= abs(value) <= 32767 the first gain is exactly 4."""
    return pcm(value, *[0] * 399)


@pytest.mark.parametrize("sample", [-31129, -32768])
def test_negative_sample_stops_at_ceiling_at_gain_one(sample):
    out = AudioStreamProcessor(normalize=True).process_chunk(quiet_spike(sample))
    assert out == quiet_spike(-CEILING)


@pytest.mark.parametrize("sample", [-7783, -8192, -32000, -32768])
def test_negative_sample_stops_at_ceiling_at_gain_four(sample):
    out = AudioStreamProcessor(normalize=True).process_chunk(boosted_spike(sample))
    assert out == boosted_spike(-CEILING)


@pytest.mark.parametrize("sample", [-31127, -CEILING])
def test_negative_sample_within_ceiling_is_unchanged(sample):
    out = AudioStreamProcessor(normalize=True).process_chunk(quiet_spike(sample))
    assert out == quiet_spike(sample)


def test_negative_sample_stops_at_ceiling_at_smoothed_gain():
    processor = AudioStreamProcessor(normalize=True)
    out = [processor.process_chunk(pcm(1000)), processor.process_chunk(pcm(-16384))]
    assert out == [pcm(4000), pcm(-CEILING)]


def test_ceiling_applies_before_night_mode():
    processor = AudioStreamProcessor(normalize=True, night_mode=True)
    out = [processor.process_chunk(pcm(1000)), processor.process_chunk(pcm(-16384))]
    assert out == [pcm(880), pcm(-6320)]


def test_ceiling_applies_before_spatial_audio():
    processor = AudioStreamProcessor(normalize=True, spatial_audio=True)
    out = [processor.process_chunk(pcm(1000)), processor.process_chunk(pcm(-16384))]
    assert out == [pcm(2828, 2828), pcm(-22010, -22010)]
