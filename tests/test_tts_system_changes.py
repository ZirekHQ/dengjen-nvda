# Copyright (c) 2026 Musharraf Omer, Ali Ustek, and contributors
# This file is covered by the GNU General Public License.

"""Voice choice, pauses and listing fixes in domain/tts_system.py.

Covers pauses, language, speaker and import folders.
"""

from pathlib import Path

import pytest
from dengjen_neural_voices.domain.tts_system import (
    DengjenTextToSpeechSystem,
    DengjenVoice,
    Scales,
    SilenceProvider,
    SpeechOptions,
    VoiceNotFoundError,
)
from dengjen_neural_voices.ports.tts_backend import SynthOptions

from tests.fake_tts_backend import FakeTTSBackend

System = DengjenTextToSpeechSystem


@pytest.fixture
def backend():
    return FakeTTSBackend()


def make_voice(backend, key="v0", language="en_US", speakers=None):
    voice = DengjenVoice(
        key=key,
        name=key,
        language=language,
        description="",
        location=Path("/tmp/fake-voice"),
        backend=backend,
    )
    voice.remote_id = f"id-{key}"
    voice.sample_rate = 22050
    voice.default_scales = Scales(length_scale=1.0, noise_scale=0.667, noise_w=0.8)
    voice.is_multi_speaker = bool(speakers)
    voice.speakers = speakers or {}
    voice.speaker_names = list((speakers or {}).values())
    voice.default_speaker = None
    backend._synth_options_by_voice_id[voice.remote_id] = SynthOptions(
        speaker="default", length_scale=1.0, noise_scale=0.667, noise_w=0.8
    )
    return voice


@pytest.fixture
def system_for(backend):
    def build(*languages):
        voices = [
            make_voice(backend, key=f"v{index}", language=language)
            for index, language in enumerate(languages)
        ]
        return System(voices, SpeechOptions(voices[0]))

    return build


@pytest.mark.parametrize(
    ("languages", "requested"),
    [(("de_DE", "en"), "en-US"), (("de_DE", "en", "en_US"), "en_GB")],
)
def test_bare_language_voice_belongs_to_its_family(languages, requested, system_for):
    assert system_for(*languages).voice_for_language(requested).key == "v1"


@pytest.mark.parametrize("current_language", ["en_US", None])
def test_private_use_language_raises_voice_not_found(current_language, system_for):
    system = system_for(current_language, "de_DE", None)

    with pytest.raises(VoiceNotFoundError):
        system.voice_for_language("x-klingon")


@pytest.mark.parametrize("current_language", ["en_US", None])
def test_private_use_language_keeps_the_current_voice(current_language, system_for):
    system = system_for(current_language, "de_DE")

    with pytest.raises(VoiceNotFoundError):
        system.language = "x-klingon"

    assert system.voice == "v0"


@pytest.mark.parametrize("requested", ["en_US", "en_GB"])
def test_voice_without_language_does_not_break_matching(requested, system_for):
    system = system_for("de_DE", None, "en_US")

    assert system.voice_for_language(requested).key == "v2"


def test_voice_without_language_never_matches(system_for):
    system = system_for("de_DE", None)

    with pytest.raises(VoiceNotFoundError):
        system.voice_for_language("en_US")


@pytest.mark.parametrize(
    ("speakers", "expected"),
    [({5: "bob", 2: "alice"}, "alice"), ({7: "solo"}, "solo")],
)
def test_default_speaker_is_the_lowest_id(speakers, expected, backend):
    system = System([make_voice(backend, speakers=speakers)])

    system.speaker = "default"

    assert backend.set_synth_options_calls == [("id-v0", {"speaker": expected})]


@pytest.mark.parametrize(
    ("time_ms", "sample_rate", "channels", "length"),
    [
        (1000, 16000, 2, 64000),
        (10, 22050, 2, 880),
        (10, 22050, 1, 440),
        (1, 22050, 6, 264),
        (0, 22050, 2, 0),
    ],
)
def test_silence_length_counts_channels(time_ms, sample_rate, channels, length):
    provider = SilenceProvider(time_ms, sample_rate, channels=channels)

    assert provider.generate_audio() == b"\x00" * length


def test_break_provider_accepts_channels(backend):
    system = System([make_voice(backend)])

    assert system.create_break_provider(100, channels=2).generate_audio() == bytes(8820)
    assert system.create_break_provider(100, 2).generate_audio() == bytes(8820)


def test_directory_name_prefix_argument_is_gone(tmp_path, backend):
    with pytest.raises(TypeError):
        System.load_voices_from_directory(
            tmp_path, backend, directory_name_prefix="voice-"
        )


def test_directory_listing_skips_import_folder(tmp_path, backend):
    (tmp_path / "en_US-amy-low").mkdir()
    staging = tmp_path / "en_US-bob-low.importing"
    staging.mkdir()

    voices = System.load_voices_from_directory(tmp_path, backend)

    assert [v.key for v in voices] == ["en_US-amy-low"]
    assert list(staging.iterdir()) == []


def test_import_folder_with_bad_metadata_is_not_rewritten(tmp_path, backend):
    staging = tmp_path / "en_US-bob-low.importing"
    staging.mkdir()
    (staging / "voice.json").write_text("half-copied", encoding="utf-8")

    assert System.load_voices_from_directory(tmp_path, backend) == []
    assert (staging / "voice.json").read_text(encoding="utf-8") == "half-copied"
