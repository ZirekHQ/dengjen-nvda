from pathlib import Path

import pytest
from support import (
    TIMEOUT,
    collect,
    make_dir,
    options,
    port,
    read_sidecar,
    sidecar,
    tts,
)

PROSODY = ("length_scale", "noise_scale", "noise_w")
LIVE = {
    "length_scale": 1.5,
    "noise_scale": 0.5,
    "noise_w": 0.9,
    "parameters": {"noise_scale_w": 0.4},
}


def test_rule034_voice_from_three_part_folder_name_writes_sidecar(tmp_path, backend):
    folder = make_dir(tmp_path, "en_us-amy-LOW")

    voice = tts.DengjenVoice.from_path(str(folder), backend)

    assert voice.key == "en_us-amy-LOW"
    assert voice.name == "amy"
    assert voice.language == "en_US"
    assert voice.description == ""
    assert voice.location == folder
    assert isinstance(voice.location, Path)
    assert voice.backend is backend
    assert voice.model_type == "piper"
    assert voice.properties == {"quality": "low"}
    assert voice.remote_id is None
    assert read_sidecar(folder) == sidecar(language="en_us")
    assert backend.load_calls == []


def test_rule033_rule034_fast_folder_name_drops_rt_from_the_name(tmp_path, backend):
    folder = make_dir(tmp_path, "en_US-amy+RT-medium")

    voice = tts.DengjenVoice.from_path(folder, backend)

    assert voice.name == "amy"
    assert voice.properties == {"quality": "medium"}
    assert (voice.is_fast, voice.variant) == (True, "fast")


def test_rule034_sidecar_wins_over_folder_name(tmp_path, backend):
    data = sidecar(name="Custom", language="EN-gb", description="A voice")
    folder = make_dir(tmp_path, "fr_FR-amy-High", data)

    voice = tts.DengjenVoice.from_path(folder, backend)

    assert (voice.name, voice.language, voice.description) == (
        "Custom",
        "en_GB",
        "A voice",
    )
    assert voice.properties == {"quality": "high"}
    assert read_sidecar(folder) == data


@pytest.mark.parametrize(
    "key, model_type",
    [
        ("en_US-amy-low", "melotts"),
        ("en_US-amy-low", "kokoro"),
        ("plainname", "piper"),
        ("a-b-c-d", "piper"),
    ],
)
def test_rule034_no_quality_property_without_a_piper_three_part_key(
    key, model_type, tmp_path, backend
):
    folder = make_dir(tmp_path, key, sidecar(model_type=model_type))

    voice = tts.DengjenVoice.from_path(folder, backend)

    assert voice.model_type == model_type
    assert voice.properties == {}


@pytest.mark.parametrize(
    "raw, normalised",
    [("en", "en"), ("PT-br", "pt_BR"), ("x-klingon", None)],
)
def test_rule034_language_is_normalised(raw, normalised, tmp_path, backend):
    folder = make_dir(tmp_path, "custom", sidecar(language=raw))

    assert tts.DengjenVoice.from_path(folder, backend).language == normalised


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "[]",
        {"model_type": "piper", "name": 3, "language": "de_DE"},
        {"name": "x"},
    ],
)
def test_rule034_bad_sidecar_falls_back_to_folder_name(bad, tmp_path, backend):
    folder = make_dir(tmp_path, "en_US-amy-low", bad)

    voice = tts.DengjenVoice.from_path(folder, backend)

    assert (voice.name, voice.language) == ("amy", "en_US")
    assert read_sidecar(folder) == sidecar()


@pytest.mark.parametrize("name", ["plainname", "a-b", "a-b-c-d"])
def test_rule034_folder_with_no_identity_raises_value_error(name, tmp_path, backend):
    folder = make_dir(tmp_path, name)

    with pytest.raises(ValueError):
        tts.DengjenVoice.from_path(folder, backend)
    assert not (folder / "voice.json").exists()


def test_rule034_constructor_defaults(tmp_path, backend):
    first = tts.DengjenVoice("k", "n", "en", "d", tmp_path, backend)
    second = tts.DengjenVoice("k", "n", "en", "d", tmp_path, backend)

    assert first.model_type == "piper"
    assert first.properties == {}
    assert first.properties is not second.properties
    assert first.remote_id is None
    assert first.supports_streaming_output is False


@pytest.mark.parametrize(
    "key, model_type, is_fast, variant",
    [
        ("en_US-amy-low", "piper", False, "standard"),
        ("en_US-amy+RT-low", "piper", True, "fast"),
        ("oddname+RT", "piper", True, "fast"),
        ("en_US-amy+rt-low", "piper", False, "standard"),
        ("en_US-amy+RT-low", "melotts", False, "standard"),
        ("en_US-amy+RT-low", "kokoro", False, "standard"),
    ],
)
def test_rule033_fast_variant_detection(key, model_type, is_fast, variant, make_voice):
    voice = make_voice(key=key, model_type=model_type)

    assert (voice.is_fast, voice.variant) == (is_fast, variant)


@pytest.mark.parametrize(
    "key, standard, fast",
    [
        ("en_US-amy-low", "en_US-amy-low", "en_US-amy+RT-low"),
        ("en_US-amy+RT-low", "en_US-amy-low", "en_US-amy+RT-low"),
        ("en_US+RT-amy-low", "en_US-amy-low", "en_US-amy+RT-low"),
        ("plain", "plain", "plain"),
        ("a+RT", "a+RT", "a+RT"),
        ("a-b+RT", "a-b+RT", "a-b+RT"),
        ("a-b-c-d", "a-b-c-d", "a-b-c-d"),
    ],
)
def test_rule033_variant_keys(key, standard, fast, make_voice):
    voice = make_voice(key=key, model_type="melotts")

    assert tts.DengjenTextToSpeechSystem.get_voice_variants(key) == (standard, fast)
    assert voice.standard_variant_key == standard
    assert voice.fast_variant_key == fast


def test_rule036_speaker_of_single_speaker_voice_is_default_and_read_only(
    make_voice, backend
):
    voice = make_voice()

    assert voice.speaker == "default"
    voice.speaker = "anyone"

    assert voice.speaker == "default"
    assert backend.set_calls == []
    assert backend.get_calls == []
    assert voice.is_loaded is True


def test_rule036_voice_speaker_passes_through_to_backend_unchecked(
    make_voice, make_backend
):
    backend = make_backend(speakers={0: "alice"}, defaults=options(speaker="alice"))
    voice = make_voice(voice_backend=backend)

    assert voice.speaker == "alice"
    voice.speaker = "nobody"

    assert backend.set_calls == [("id-en_US-amy-low", {"speaker": "nobody"})]
    assert voice.speaker == "nobody"


@pytest.mark.parametrize(
    "model_type, parameters, expected",
    [
        ("piper", LIVE["parameters"], (1.5, 0.5, 0.9)),
        ("melotts", LIVE["parameters"], (1.5, 0.5, 0.4)),
        ("melotts", {}, (1.5, 0.5, None)),
    ],
)
def test_prosody_values_come_from_the_backend(
    model_type, parameters, expected, make_voice, backend
):
    voice = make_voice(model_type=model_type)
    voice.load()
    backend.live[voice.remote_id] = options(**{**LIVE, "parameters": parameters})

    assert tuple(getattr(voice, name) for name in PROSODY) == expected
    assert backend.get_calls == [voice.remote_id] * 3


@pytest.mark.parametrize(
    "model_type, name, kwargs",
    [
        ("piper", "length_scale", {"length_scale": 0.2}),
        ("piper", "noise_scale", {"noise_scale": 0.2}),
        ("piper", "noise_w", {"noise_w": 0.2}),
        ("melotts", "length_scale", {"length_scale": 0.2}),
        ("melotts", "noise_scale", {"noise_scale": 0.2}),
        ("melotts", "noise_w", {"parameters": {"noise_scale_w": 0.2}}),
    ],
)
def test_prosody_write_uses_the_model_engine_key(
    model_type, name, kwargs, make_voice, backend
):
    voice = make_voice(model_type=model_type)
    voice.load()

    setattr(voice, name, 0.2)

    assert backend.set_calls == [(voice.remote_id, kwargs)]


@pytest.mark.parametrize("name", PROSODY)
def test_prosody_is_none_and_ignored_for_untunable_models(name, make_voice, backend):
    voice = make_voice(model_type="kokoro")

    assert getattr(voice, name) is None
    setattr(voice, name, 0.2)

    assert (backend.get_calls, backend.set_calls, backend.load_calls) == ([], [], [])


@pytest.mark.intended_change
def test_rule035_prosody_access_loads_the_voice_first(make_voice, backend):
    voice = make_voice()

    assert voice.length_scale == 1.0
    voice.noise_scale = 0.2

    assert len(backend.load_calls) == 1
    assert backend.get_calls == [voice.remote_id]
    assert backend.set_calls == [(voice.remote_id, {"noise_scale": 0.2})]


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "   \t\n",
        ",",
        "()",
        "{}[]",
        "`\"'",
        "  ()  ",
        "," * 9,
        " " * 9,
    ],
)
def test_rule017_short_ignored_punctuation_is_silent(text, make_voice, backend):
    voice = make_voice()
    voice.load()

    assert collect(voice.synthesize(text, 50, 100, 50, 0)) == []
    assert backend.synth_calls == []


@pytest.mark.parametrize(
    "text",
    [
        "," * 10,
        " " * 10,
        "    ,     ",
        ".",
        "...",
        "!",
        "?",
        ";",
        ":",
        "-",
        "<>",
        "a",
        "(a)",
        ", ,",
        "( )",
    ],
)
def test_rule017_other_text_is_synthesised_unchanged(text, make_voice, backend):
    voice = make_voice()
    voice.load()

    chunks = collect(voice.synthesize(text, None, None, None, None))

    assert chunks == [b"\x01\x02", b"\x03\x04"]
    assert backend.synth_calls == [
        (voice.remote_id, text, None, None, None, None, False)
    ]


@pytest.mark.parametrize("streaming", [True, False])
def test_synthesize_forwards_arguments_and_streaming_support(
    streaming, make_voice, make_backend
):
    backend = make_backend(streaming=streaming)
    voice = make_voice(voice_backend=backend)
    voice.load()

    collect(voice.synthesize("hello", 60, 80, 40, 200))

    assert backend.synth_calls == [
        ("id-en_US-amy-low", "hello", 60, 80, 40, 200, streaming)
    ]


def test_synthesize_does_nothing_until_iterated(make_voice, backend):
    voice = make_voice()
    voice.load()

    voice.synthesize("hello", 1, 2, 3, 4)

    assert backend.synth_calls == []


def test_synthesize_propagates_backend_errors(make_voice, backend, monkeypatch):
    async def broken(*args, **kwargs):
        raise port.SynthesisError("no audio")
        yield b""

    voice = make_voice()
    voice.load()
    monkeypatch.setattr(backend, "synthesize", broken)

    with pytest.raises(port.SynthesisError):
        collect(voice.synthesize("hello", 1, 2, 3, 4))


def test_rule035_synthesize_does_not_load_the_voice(make_voice, backend):
    voice = make_voice()

    collect(voice.synthesize("hello", 1, 2, 3, 4))

    assert backend.synth_calls == [(None, "hello", 1, 2, 3, 4, False)]
    assert backend.load_calls == []


def test_rule035_speech_options_starts_loading_without_waiting(make_voice, backend):
    backend.gate.clear()
    voice = make_voice()

    speech = tts.SpeechOptions(voice)

    assert speech.voice is voice
    assert backend.entered.wait(TIMEOUT)
    assert voice.is_loaded is False
    assert (speech.rate, speech.volume, speech.pitch) == (None, None, None)
    assert speech.sentence_silence_ms is None


def test_rule035_set_voice_starts_loading_the_new_voice(make_voice, make_backend):
    other_backend = make_backend()
    speech = tts.SpeechOptions(make_voice())
    other_backend.gate.clear()
    other = make_voice(key="de_DE-bo-low", voice_backend=other_backend)

    speech.set_voice(other)

    assert speech.voice is other
    assert other_backend.entered.wait(TIMEOUT)
    assert other.is_loaded is False


def test_rule035_set_voice_does_not_raise_a_load_failure(make_voice, make_backend):
    backend = make_backend(load_errors=[port.VoiceLoadError("boom")])
    voice = make_voice(voice_backend=backend)

    speech = tts.SpeechOptions(voice)

    assert speech.voice is voice


def test_speech_options_copy_is_independent_and_shares_the_voice(make_voice):
    speech = tts.SpeechOptions(make_voice(), 10, 20, 30, 40)

    duplicate = speech.copy()
    duplicate.rate = 99

    assert duplicate is not speech
    assert duplicate.voice is speech.voice
    assert (speech.rate, speech.volume, speech.pitch) == (10, 20, 30)
    assert (duplicate.volume, duplicate.pitch) == (20, 30)
    assert duplicate.sentence_silence_ms == 40


def test_speech_options_speak_text_uses_its_own_values(make_voice, backend):
    voice = make_voice()
    voice.load()
    speech = tts.SpeechOptions(
        voice, rate=10, volume=20, pitch=30, sentence_silence_ms=40
    )

    chunks = collect(speech.speak_text("hello"))

    assert chunks == backend.chunks
    assert backend.synth_calls == [(voice.remote_id, "hello", 10, 20, 30, 40, False)]


def test_rule036_speech_options_speaker_delegates_to_voice(make_voice, make_backend):
    backend = make_backend(speakers={0: "alice"}, defaults=options(speaker="alice"))
    speech = tts.SpeechOptions(make_voice(voice_backend=backend))

    assert speech.speaker == "alice"
    speech.speaker = "bob"

    assert backend.set_calls == [("id-en_US-amy-low", {"speaker": "bob"})]
    assert speech.voice.speaker == "bob"
