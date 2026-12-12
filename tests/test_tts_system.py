"""
Tests for the core TTS system logic in domain/tts_system.py.

All NVDA internals are stubbed by conftest.py. No gRPC/NVDA dependency: every
voice here is constructed against a FakeTTSBackend.
"""

import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from dengjen_neural_voices.const import (
    DEFAULT_PITCH,
    DEFAULT_RATE,
    DEFAULT_VOLUME,
    FALLBACK_SPEAKER_NAME,
    IGNORED_PUNCS,
)
from dengjen_neural_voices.domain.tts_system import (
    DengjenTextToSpeechSystem,
    DengjenVoice,
    Scales,
    SilenceProvider,
    SpeechOptions,
    VoiceNotFoundError,
)
from dengjen_neural_voices.ports.tts_backend import (
    LoadedVoice,
    SynthOptions,
    VoiceLoadError,
)

from tests.fake_tts_backend import FakeTTSBackend


def _make_voice(
    backend,
    key="en-test-medium",
    name="Test",
    language="en",
    sample_rate=22050,
    is_multi_speaker=False,
    speakers=None,
):
    """Create a fully loaded DengjenVoice against the given fake backend."""
    v = DengjenVoice(
        key=key,
        name=name,
        language=language,
        description="A test voice",
        location=Path("/tmp/fake-voice"),
        backend=backend,
        properties={"quality": "medium"},
    )
    v.remote_id = "fake-remote-id"
    v.supports_streaming_output = False
    v.sample_rate = sample_rate
    v.default_scales = Scales(length_scale=1.0, noise_scale=0.667, noise_w=0.8)
    v.is_multi_speaker = is_multi_speaker
    v.speakers = speakers or {}
    v.speaker_names = list((speakers or {}).values())
    v.default_speaker = None
    backend._synth_options_by_voice_id.setdefault(
        v.remote_id,
        SynthOptions(
            speaker="default", length_scale=1.0, noise_scale=0.667, noise_w=0.8
        ),
    )
    return v


@pytest.fixture
def backend():
    return FakeTTSBackend()


@pytest.fixture
def single_voice(backend):
    return _make_voice(backend)


@pytest.fixture
def multi_voice(backend):
    return _make_voice(
        backend,
        key="en-multi-medium",
        name="Multi",
        is_multi_speaker=True,
        speakers={"0": "Alice", "1": "Bob"},
    )


@pytest.fixture
def voice_list(backend, single_voice):
    return [
        single_voice,
        _make_voice(
            backend,
            key="en-test+RT-medium",
            name="Test",
            language="en",
            sample_rate=16000,
        ),
        _make_voice(backend, key="fr-durand-medium", name="Durand", language="fr"),
    ]


@pytest.fixture
def tts(voice_list):
    opts = SpeechOptions.__new__(SpeechOptions)
    opts.voice = voice_list[0]
    opts.rate = None
    opts.volume = None
    opts.pitch = None
    opts.sentence_silence_ms = None
    system = DengjenTextToSpeechSystem.__new__(DengjenTextToSpeechSystem)
    system.voices = voice_list
    system.speech_options = opts
    return system


class TestDengjenVoiceFromPath:
    def test_parses_standard_key(self, backend):
        v = DengjenVoice.from_path("/tmp/en-john-medium", backend)
        assert v.key == "en-john-medium"
        assert v.name == "john"
        assert v.language == "en"
        assert v.properties["quality"] == "medium"

    def test_parses_rt_key(self, backend):
        v = DengjenVoice.from_path("/tmp/en-john+RT-medium", backend)
        assert v.name == "john"

    def test_invalid_path_raises(self, backend):
        with pytest.raises(ValueError):
            DengjenVoice.from_path("/tmp/notavalidkey", backend)

    def test_is_fast_property(self, single_voice, backend):
        assert not single_voice.is_fast
        fast = _make_voice(backend, key="en-test+RT-medium")
        assert fast.is_fast

    def test_variant_property(self, single_voice, backend):
        assert single_voice.variant == "standard"
        fast = _make_voice(backend, key="en-test+RT-medium")
        assert fast.variant == "fast"

    def test_standard_variant_key(self, single_voice):
        assert single_voice.standard_variant_key == "en-test-medium"

    def test_fast_variant_key(self, single_voice):
        assert single_voice.fast_variant_key == "en-test+RT-medium"

    def test_parses_standard_key_sets_piper_model_type(self, backend):
        v = DengjenVoice.from_path("/tmp/en-john-medium", backend)
        assert v.model_type == "piper"

    def test_from_path_reads_sidecar_for_non_piper_directory_name(
        self, backend, tmp_path
    ):
        voice_dir = tmp_path / "kokoro-multilingual"
        voice_dir.mkdir()
        (voice_dir / "voice.json").write_text(
            '{"model_type": "kokoro", "name": "Kokoro Multilingual", '
            '"language": "en", "description": "54 presets"}',
            encoding="utf-8",
        )

        v = DengjenVoice.from_path(voice_dir, backend)

        assert v.model_type == "kokoro"
        assert v.name == "Kokoro Multilingual"
        assert v.language == "en"


class TestDengjenVoiceLoadIgnoresTheSidecar:
    def test_picks_the_engine_config_even_when_the_sidecar_sorts_first(
        self, backend, tmp_path
    ):
        voice_dir = tmp_path / "en-john-medium"
        voice_dir.mkdir()
        # Write the sidecar FIRST, matching the real install order (both
        # PiperVoiceDownloader._install and install_voice_from_tar_archive
        # write voice.json before the payload) -- this is also the FAT/
        # exFAT filesystem-ordering failure mode this test guards against.
        (voice_dir / "voice.json").write_text(
            '{"model_type": "piper", "name": "john", "language": "en"}',
            encoding="utf-8",
        )
        (voice_dir / "en-john-medium.onnx.json").write_text(
            '{"some": "engine config"}', encoding="utf-8"
        )

        v = DengjenVoice.from_path(voice_dir, backend)
        v.load()

        assert v.config_path.name == "en-john-medium.onnx.json"


class TestDengjenVoiceFastVariantGating:
    def test_piper_voice_reports_is_fast_from_key(self, backend):
        v = DengjenVoice.from_path("/tmp/en-john+RT-medium", backend)
        assert v.is_fast is True

    def test_non_piper_voice_is_never_fast(self, backend, tmp_path):
        voice_dir = tmp_path / "kokoro-multilingual"
        voice_dir.mkdir()
        (voice_dir / "voice.json").write_text(
            '{"model_type": "kokoro", "name": "Kokoro", "language": "en"}',
            encoding="utf-8",
        )
        v = DengjenVoice.from_path(voice_dir, backend)
        assert v.is_fast is False


class TestDengjenVoiceProsodyControlGating:
    def test_piper_voice_reads_noise_scale_from_backend(self, backend):
        v = _make_voice(backend)
        assert v.noise_scale == pytest.approx(0.667)

    def test_kokoro_voice_noise_scale_is_a_harmless_no_op(self, backend, tmp_path):
        voice_dir = tmp_path / "kokoro-multilingual"
        voice_dir.mkdir()
        (voice_dir / "voice.json").write_text(
            '{"model_type": "kokoro", "name": "Kokoro", "language": "en"}',
            encoding="utf-8",
        )
        v = DengjenVoice.from_path(voice_dir, backend)
        v.remote_id = "fake-remote-id"

        assert v.noise_scale is None
        assert backend.get_synth_options_calls == []

        v.noise_scale = 0.9  # must not raise, must not reach the backend

        assert backend.set_synth_options_calls == []


class TestSpeakerBypassesTheProsodyControlGate:
    def test_speaker_reaches_the_backend_for_a_non_prosody_model_type(self, backend):
        v = _make_voice(
            backend,
            key="kokoro-multilingual",
            name="Kokoro",
            is_multi_speaker=True,
            speakers={"0": "af_heart", "1": "am_adam"},
        )
        v.model_type = "kokoro"

        assert v.speaker == "default"
        assert backend.get_synth_options_calls == [v.remote_id]

        v.speaker = "af_heart"

        assert backend.set_synth_options_calls == [
            (v.remote_id, {"speaker": "af_heart"})
        ]
        # noise_scale must still be gated off for this model_type
        assert v.noise_scale is None


class TestSilenceProvider:
    def test_generates_correct_byte_length(self):
        provider = SilenceProvider(time_ms=100, sample_rate=22050)
        audio = provider.generate_audio()
        expected_samples = int((100 / 1000.0) * 22050)
        assert len(audio) == expected_samples * 2

    def test_generates_silence_bytes(self):
        provider = SilenceProvider(time_ms=50, sample_rate=16000)
        audio = provider.generate_audio()
        assert all(b == 0 for b in audio)

    def test_zero_duration_returns_empty_bytes(self):
        provider = SilenceProvider(time_ms=0, sample_rate=22050)
        assert provider.generate_audio() == b""


class TestTTSDefaults:
    def test_rate_default(self, tts):
        assert tts.rate == DEFAULT_RATE

    def test_volume_default(self, tts):
        assert tts.volume == DEFAULT_VOLUME

    def test_pitch_default(self, tts):
        assert tts.pitch == DEFAULT_PITCH

    def test_voice_key_matches(self, tts, voice_list):
        assert tts.voice == voice_list[0].key

    def test_language_matches_voice(self, tts):
        assert tts.language == "en"


class TestTTSVoiceSwitching:
    def test_set_valid_voice(self, tts, voice_list):
        tts.voice = voice_list[1].key
        assert tts.voice == voice_list[1].key

    def test_set_invalid_voice_raises(self, tts):
        with pytest.raises(VoiceNotFoundError):
            tts.voice = "xx-nonexistent-low"

    def test_set_language_exact_match(self, tts, voice_list):
        tts.language = "fr"
        assert tts.voice == voice_list[2].key

    def test_set_language_no_match_raises(self, tts):
        with pytest.raises(VoiceNotFoundError):
            tts.language = "ja"

    def test_set_language_returns_to_en_voice(self, tts, voice_list):
        """Setting language to 'fr' then back to 'en' should restore an English voice."""
        tts.language = "fr"
        assert tts.language == "fr"
        tts.language = "en"
        assert tts.language == "en"

    def test_set_bare_language_matches_dialect_voice(self, backend):
        """A bare language code (e.g. 'en' from a LangChangeCommand) must match an
        installed dialect voice (e.g. 'en_US') rather than raising VoiceNotFoundError.

        Regression test for issue #63: the prefix match compared against a
        hyphen-joined code ('en-') while voice.language is underscore-joined
        ('en_US'), so the match always failed for dialect voices.
        """
        dialect_voice = _make_voice(
            backend, key="en_US-alex-medium", name="Alex", language="en_US"
        )
        opts = SpeechOptions.__new__(SpeechOptions)
        opts.voice = dialect_voice
        opts.rate = opts.volume = opts.pitch = opts.sentence_silence_ms = None
        system = DengjenTextToSpeechSystem.__new__(DengjenTextToSpeechSystem)
        system.voices = [dialect_voice]
        system.speech_options = opts

        system.language = "en"

        assert system.voice == dialect_voice.key

    @pytest.mark.parametrize("requested", ["en-US", "en_US", "EN-us", "en_us"])
    def test_set_language_normalizes_dash_and_case(self, backend, requested):
        """normalizeLanguage converts dashes to underscores and fixes casing
        before the driver ever compares languages, so a dash- or
        differently-cased request must resolve to the same dialect voice as
        the canonical 'en_US' form."""
        dialect_voice = _make_voice(
            backend, key="en_US-alex-medium", name="Alex", language="en_US"
        )
        opts = SpeechOptions.__new__(SpeechOptions)
        opts.voice = dialect_voice
        opts.rate = opts.volume = opts.pitch = opts.sentence_silence_ms = None
        system = DengjenTextToSpeechSystem.__new__(DengjenTextToSpeechSystem)
        system.voices = [dialect_voice]
        system.speech_options = opts

        system.language = requested

        assert system.voice == dialect_voice.key
        assert system.language == "en_US"


class TestTTSParameters:
    def test_set_rate(self, tts):
        tts.rate = 75
        assert tts.rate == 75

    def test_set_volume(self, tts):
        tts.volume = 80
        assert tts.volume == 80

    def test_set_pitch(self, tts):
        tts.pitch = 60
        assert tts.pitch == 60


class TestSynthesisContext:
    def test_context_restores_rate(self, tts):
        tts.rate = 30
        with tts.create_synthesis_context():
            tts.rate = 99
        assert tts.rate == 30

    def test_context_restores_volume(self, tts):
        tts.volume = 50
        with tts.create_synthesis_context():
            tts.volume = 10
        assert tts.volume == 50

    def test_context_restores_voice(self, tts, voice_list):
        original = tts.voice
        with tts.create_synthesis_context():
            tts.voice = voice_list[1].key
        assert tts.voice == original


class TestProviders:
    def test_create_speech_provider_stores_text(self, tts):
        provider = tts.create_speech_provider("Hello world")
        assert provider.text == "Hello world"

    def test_create_break_provider_stores_time(self, tts):
        provider = tts.create_break_provider(500)
        assert provider.time_ms == 500
        assert provider.sample_rate == tts.speech_options.voice.sample_rate


class TestGetVoiceVariants:
    def test_standard_and_rt_keys(self):
        std, rt = DengjenTextToSpeechSystem.get_voice_variants("en-john-medium")
        assert std == "en-john-medium"
        assert rt == "en-john+RT-medium"

    def test_rt_key_is_normalized(self):
        std, rt = DengjenTextToSpeechSystem.get_voice_variants("en-john+RT-medium")
        assert std == "en-john-medium"
        assert rt == "en-john+RT-medium"


class TestGetVoiceVariantsOnNonPiperKeys:
    def test_returns_the_key_unchanged_for_a_non_three_part_key(self):
        result = DengjenTextToSpeechSystem.get_voice_variants("kokoro-multilingual")
        assert result == ("kokoro-multilingual", "kokoro-multilingual")


class TestSpeakerSingleVoice:
    def test_speaker_returns_fallback_for_single_speaker(self, tts):
        assert tts.speaker == FALLBACK_SPEAKER_NAME

    def test_set_speaker_on_non_multispeaker_is_noop(self, tts):

        tts.speaker = FALLBACK_SPEAKER_NAME


class TestSynthOptionAccessors:
    @pytest.mark.parametrize(
        "name, expected",
        [("noise_scale", 0.667), ("length_scale", 1.0), ("noise_w", 0.8)],
    )
    def test_getter_reads_option_from_backend(self, multi_voice, name, expected):
        assert getattr(multi_voice, name) == expected

    @pytest.mark.parametrize("name", ["noise_scale", "length_scale", "noise_w"])
    def test_setter_forwards_option_to_backend(self, multi_voice, backend, name):
        backend.set_synth_options_calls.clear()
        setattr(multi_voice, name, 1.5)
        assert backend.set_synth_options_calls == [(multi_voice.remote_id, {name: 1.5})]

    def test_speaker_getter_reads_from_backend_for_multi_speaker(self, multi_voice):
        assert multi_voice.speaker == "default"

    def test_speaker_setter_forwards_to_backend_for_multi_speaker(
        self, multi_voice, backend
    ):
        backend.set_synth_options_calls.clear()
        multi_voice.speaker = "Bob"
        assert backend.set_synth_options_calls == [
            (multi_voice.remote_id, {"speaker": "Bob"})
        ]

    def test_accessor_propagates_a_backend_error(self, multi_voice, backend):
        from dengjen_neural_voices.ports.tts_backend import VoiceLoadError

        def _boom(voice_id):
            raise VoiceLoadError("timed out")

        backend.get_synth_options = _boom
        with pytest.raises(VoiceLoadError):
            _ = multi_voice.noise_scale


class TestConstants:
    def test_ignored_puncs_is_frozenset(self):
        assert isinstance(IGNORED_PUNCS, frozenset)

    def test_default_values_are_in_range(self):
        assert 0 <= DEFAULT_RATE <= 100
        assert 0 <= DEFAULT_VOLUME <= 100
        assert 0 <= DEFAULT_PITCH <= 100

    def test_fallback_speaker_name_is_string(self):
        assert isinstance(FALLBACK_SPEAKER_NAME, str)
        assert FALLBACK_SPEAKER_NAME


class TestLoadAllVoicesFromNvdaConfigDir:
    def test_merges_piper_and_kokoro_directories(self, backend, tmp_path, monkeypatch):
        piper_dir = tmp_path / "piper"
        kokoro_dir = tmp_path / "kokoro"
        piper_dir.mkdir()
        kokoro_dir.mkdir()
        (piper_dir / "en-john-medium").mkdir()
        (kokoro_dir / "kokoro-multilingual").mkdir()
        (kokoro_dir / "kokoro-multilingual" / "voice.json").write_text(
            '{"model_type": "kokoro", "name": "Kokoro", "language": "en"}',
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "dengjen_neural_voices.domain.tts_system.DENGJEN_VOICES_DIR",
            str(piper_dir),
        )
        monkeypatch.setattr(
            "dengjen_neural_voices.domain.tts_system.DENGJEN_KOKORO_VOICES_DIR",
            str(kokoro_dir),
        )
        monkeypatch.setattr(
            "dengjen_neural_voices.domain.tts_system.migrate_voices_directory",
            lambda: None,
        )

        voices = DengjenTextToSpeechSystem.load_all_voices_from_nvda_config_dir(backend)

        assert sorted(v.key for v in voices) == [
            "en-john-medium",
            "kokoro-multilingual",
        ]


class TestModelTypeScales:
    def _melotts_voice(self, backend):
        voice = _make_voice(backend)
        voice.model_type = "melotts"
        backend._synth_options_by_voice_id[voice.remote_id] = SynthOptions(
            speaker=None,
            length_scale=1.0,
            noise_scale=0.667,
            noise_w=0.8,
            parameters={"noise_scale_w": 0.55},
        )
        return voice

    def test_melotts_noise_w_reads_the_engine_parameter(self, backend):
        assert self._melotts_voice(backend).noise_w == 0.55

    def test_melotts_noise_w_writes_the_engine_parameter(self, backend):
        voice = self._melotts_voice(backend)
        voice.noise_w = 0.4
        assert backend.set_synth_options_calls[-1] == (
            "fake-remote-id",
            {"parameters": {"noise_scale_w": 0.4}},
        )

    def test_melotts_load_takes_the_default_noise_w_from_the_parameter(
        self, backend, tmp_path
    ):
        config = tmp_path / "config.json"
        config.write_text("{}")
        backend.voices_by_config_path[str(config)] = LoadedVoice(
            backend_voice_id="melo",
            supports_streaming_output=False,
            sample_rate=44100,
            speakers={},
            defaults=SynthOptions(
                speaker=None,
                length_scale=1.0,
                noise_scale=0.667,
                noise_w=0.8,
                parameters={"noise_scale_w": 0.55},
            ),
        )
        voice = DengjenVoice(
            key="melotts-x",
            name="x",
            language="en",
            description="",
            location=tmp_path,
            backend=backend,
            model_type="melotts",
        )
        voice.load()
        assert voice.default_scales == Scales(
            length_scale=1.0, noise_scale=0.667, noise_w=0.55
        )

    def test_kokoro_load_falls_back_to_engine_defaults(self, backend, tmp_path):
        config = tmp_path / "config.json"
        config.write_text("{}")
        backend.voices_by_config_path[str(config)] = LoadedVoice(
            backend_voice_id="kokoro",
            supports_streaming_output=False,
            sample_rate=44100,
            speakers={},
            defaults=SynthOptions(
                speaker=None,
                length_scale=1.0,
                noise_scale=0.667,
                noise_w=0.8,
            ),
        )
        voice = DengjenVoice(
            key="kokoro-x",
            name="x",
            language="en",
            description="",
            location=tmp_path,
            backend=backend,
            model_type="kokoro",
        )
        voice.load()
        assert voice.default_scales == Scales(
            length_scale=1.0, noise_scale=0.667, noise_w=0.8
        )

    def test_kokoro_has_no_sliders_and_never_calls_the_backend(self, backend):
        voice = _make_voice(backend)
        voice.model_type = "kokoro"
        assert voice.noise_scale is None
        voice.noise_scale = 0.3
        assert backend.set_synth_options_calls == []


class _GatedBackend(FakeTTSBackend):
    def __init__(self):
        super().__init__()
        self.release = threading.Event()

    def load_voice(self, config_path):
        assert self.release.wait(timeout=5), "load was never released"
        return super().load_voice(config_path)


def _unloaded_voice(backend, tmp_path):
    voice_dir = tmp_path / "en-test-medium"
    voice_dir.mkdir()
    (voice_dir / "config.json").write_text("{}", encoding="utf-8")
    return DengjenVoice.from_path(voice_dir, backend)


class TestDengjenVoiceBeginLoad:
    def test_returns_before_the_backend_finishes(self, tmp_path):
        backend = _GatedBackend()
        voice = _unloaded_voice(backend, tmp_path)

        future = voice.begin_load()

        assert not future.done()
        assert not voice.is_loaded
        backend.release.set()
        future.result(timeout=5)
        assert voice.is_loaded

    def test_concurrent_callers_share_one_backend_call(self, tmp_path):
        backend = _GatedBackend()
        voice = _unloaded_voice(backend, tmp_path)
        futures = []
        threads = [
            threading.Thread(target=lambda: futures.append(voice.begin_load()))
            for _ in range(8)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        backend.release.set()
        futures[0].result(timeout=5)

        assert len(backend.load_voice_calls) == 1
        assert all(f is futures[0] for f in futures)

    def test_a_failed_load_is_not_cached(self, tmp_path):
        backend = _GatedBackend()
        backend.release.set()
        backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        voice = _unloaded_voice(backend, tmp_path)
        failed = voice.begin_load()
        with pytest.raises(VoiceLoadError):
            failed.result(timeout=5)

        backend.raise_on_load_voice(None)
        retry = voice.begin_load()
        retry.result(timeout=5)

        assert retry is not failed
        assert voice.is_loaded

    def test_a_worker_that_cannot_start_fails_the_load_and_allows_a_retry(
        self, tmp_path, monkeypatch
    ):
        backend = _GatedBackend()
        backend.release.set()
        voice = _unloaded_voice(backend, tmp_path)
        real_start = threading.Thread.start

        def refuse(thread):
            raise RuntimeError("can't start new thread")

        monkeypatch.setattr(threading.Thread, "start", refuse)
        with pytest.raises(RuntimeError, match="can't start new thread"):
            voice.begin_load()
        monkeypatch.setattr(threading.Thread, "start", real_start)

        voice.begin_load().result(timeout=5)
        assert voice.is_loaded

    def test_reading_a_prosody_value_waits_for_the_load(self, tmp_path):
        backend = _GatedBackend()
        backend.release.set()
        voice = _unloaded_voice(backend, tmp_path)

        voice.noise_scale = 0.3

        assert voice.is_loaded
        assert backend.set_synth_options_calls[-1][0] == voice.remote_id

    def test_a_failed_load_leaves_no_config_path_behind(self, tmp_path):
        backend = _GatedBackend()
        backend.release.set()
        backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        voice = _unloaded_voice(backend, tmp_path)
        load = voice.begin_load()
        with pytest.raises(VoiceLoadError):
            load.result(timeout=5)

        assert "config_path" not in vars(voice)

    def test_a_base_exception_in_the_worker_still_completes_the_future(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(threading, "excepthook", lambda args: None)
        backend = _GatedBackend()
        backend.release.set()
        backend.raise_on_load_voice(SystemExit("shim exit"))
        voice = _unloaded_voice(backend, tmp_path)

        future = voice.begin_load()

        with pytest.raises(SystemExit):
            future.result(timeout=5)
        for worker in threading.enumerate():
            if worker.name == "dengjen-voice-load":
                worker.join(timeout=5)

    def test_a_loaded_voice_returns_a_completed_future(self, backend):
        voice = _make_voice(backend)
        assert voice.begin_load().done()

    def test_load_blocks_and_populates_the_voice(self, backend, tmp_path):
        voice = _unloaded_voice(backend, tmp_path)
        voice.load()
        assert voice.sample_rate == 22050
        assert voice.remote_id == "fake-remote-id"

    def test_reading_a_load_dependent_attribute_loads_once(self, backend, tmp_path):
        voice = _unloaded_voice(backend, tmp_path)
        assert voice.sample_rate == 22050
        assert voice.is_multi_speaker is False
        assert len(backend.load_voice_calls) == 1

    def test_unknown_attributes_still_raise(self, backend, tmp_path):
        voice = _unloaded_voice(backend, tmp_path)
        with pytest.raises(AttributeError):
            _ = voice.nonexistent
        assert backend.load_voice_calls == []


class TestSpeechOptionsDoesNotBlock:
    def test_constructing_options_does_not_wait_for_the_load(self, tmp_path):
        backend = _GatedBackend()
        voice = _unloaded_voice(backend, tmp_path)

        options = SpeechOptions(voice=voice)

        assert options.voice is voice
        assert not voice.is_loaded
        backend.release.set()
        voice.begin_load().result(timeout=5)
        assert len(backend.load_voice_calls) == 1

    def test_a_failing_voice_does_not_raise_from_set_voice(self, tmp_path):
        backend = _GatedBackend()
        backend.release.set()
        backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        voice = _unloaded_voice(backend, tmp_path)

        options = SpeechOptions(voice=voice)

        assert options.voice is voice


class TestEngineVolume:
    def test_the_engine_always_renders_at_full_volume(self):
        voice = MagicMock()
        options = SpeechOptions.__new__(SpeechOptions)
        options.voice = voice
        options.rate, options.volume, options.pitch = 60, 30, 70
        options.sentence_silence_ms = 200

        options.speak_text("hello")

        voice.synthesize.assert_called_once_with("hello", 60, None, 70, 200)


class TestVoiceForLanguage:
    @pytest.fixture
    def tts(self, backend):
        voices = [
            _make_voice(backend, key="en_US-john-medium", language="en_US"),
            _make_voice(backend, key="fr_FR-durand-medium", language="fr_FR"),
            _make_voice(backend, key="fr_CA-lea-medium", language="fr_CA"),
        ]
        return DengjenTextToSpeechSystem(voices)

    def test_an_exact_language_match_wins(self, tts):
        assert tts.voice_for_language("fr_CA").key == "fr_CA-lea-medium"

    def test_the_first_same_family_voice_is_the_fallback(self, tts):
        assert tts.voice_for_language("fr_BE").key == "fr_FR-durand-medium"

    def test_the_given_current_voice_is_kept_when_it_already_matches(self, tts):
        current = tts.voices[2]
        assert tts.voice_for_language("fr_CA", current=current) is current

    def test_does_not_change_the_speech_options(self, tts):
        before = tts.speech_options.voice
        tts.voice_for_language("fr_FR")
        assert tts.speech_options.voice is before

    def test_unknown_language_raises(self, tts):
        with pytest.raises(VoiceNotFoundError):
            tts.voice_for_language("zz_ZZ")
