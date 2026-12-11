"""DengjenGrpcBackend error mapping, message construction and the eSpeak hint helper.

These pin adapter behaviour that no single RULE id names; they back RULE-048/049/050 flows.
"""

import types

import pytest

from tests.dengjen_grpc.support import (
    BackendUnavailableError,
    LoadedVoice,
    Synth,
    SynthesisError,
    SynthOptions,
    VoiceLoadError,
    run_synthesize,
)

HINT = (
    " NVDA's eSpeak data at {data_dir} may not match "
    "the engine's eSpeak library; update NVDA and this add-on together."
)


def settings(speaker="s1", length=1.0, noise=0.5, noise_w=0.25, parameters=None):
    return types.SimpleNamespace(
        speaker=speaker,
        length_scale=length,
        noise_scale=noise,
        noise_w=noise_w,
        parameters=parameters or {},
    )


# ---- _with_espeak_hint


def test_with_espeak_hint_leaves_other_messages_alone(vm):
    assert vm._with_espeak_hint("connection refused") == "connection refused"


def test_with_espeak_hint_appends_data_dir_hint(vm, world):
    import os

    message = "boom: Failed to initialize eSpeak-ng (code 3)"
    data_dir = os.path.join(world.app_dir, "synthDrivers", "espeak-ng-data")
    assert vm._with_espeak_hint(message) == message + HINT.format(data_dir=data_dir)


def test_with_espeak_hint_is_case_sensitive(vm):
    assert (
        vm._with_espeak_hint("failed to initialize espeak-ng")
        == "failed to initialize espeak-ng"
    )


# ---- lifecycle mapping


def test_initialize_failure_maps_to_backend_unavailable_with_cause(backend, world):
    world.vcruntime_missing = True
    with pytest.raises(
        BackendUnavailableError, match="Failed to start the Dengjen GRPC server"
    ) as caught:
        backend.initialize()
    assert isinstance(caught.value.__cause__, RuntimeError)


# ---- load_voice


def voice_info():
    return types.SimpleNamespace(
        voice_key="fake-voice-key",
        supports_streaming_output=True,
        audio=types.SimpleNamespace(sample_rate=22050),
        speakers={0: "alpha", 1: "beta"},
        synthesis_options=settings(parameters={"k": 0.5}),
    )


def test_load_voice_sends_config_path_and_builds_loaded_voice(ready, world):
    world.script.unary["LoadVoice"] = voice_info()
    result = ready.load_voice("/fake/voices/a.onnx.json")
    ((_name, request),) = [c for c in world.script.calls if c[0] == "LoadVoice"]
    assert type(request).__name__ == "VoiceConfigLocation"
    assert request.kw == {"path": "/fake/voices/a.onnx.json"}
    assert result == LoadedVoice(
        backend_voice_id="fake-voice-key",
        supports_streaming_output=True,
        sample_rate=22050,
        speakers={0: "alpha", 1: "beta"},
        defaults=SynthOptions("s1", 1.0, 0.5, 0.25, {"k": 0.5}),
    )


def test_load_voice_copies_speakers_and_parameters_into_plain_dicts(ready, world):
    world.script.unary["LoadVoice"] = voice_info()
    result = ready.load_voice("/fake/a.json")
    assert type(result.speakers) is dict
    assert type(result.defaults.parameters) is dict


def test_load_voice_failure_maps_to_voice_load_error(ready, world):
    world.script.unary["LoadVoice"] = RuntimeError("bad model")
    with pytest.raises(VoiceLoadError, match="bad model") as caught:
        ready.load_voice("/fake/a.json")
    assert isinstance(caught.value.__cause__, RuntimeError)


def test_load_voice_before_initialize_maps_to_voice_load_error(backend):
    with pytest.raises(VoiceLoadError):
        backend.load_voice("/fake/a.json")


# ---- get_synth_options


def test_get_synth_options_sends_voice_ref_and_builds_synth_options(ready, world):
    world.script.unary["GetSynthesisOptions"] = settings(
        speaker=None, length=1.5, parameters={"a": 1.0}
    )
    result = ready.get_synth_options("fake-voice-key")
    ((_, request),) = [c for c in world.script.calls if c[0] == "GetSynthesisOptions"]
    assert type(request).__name__ == "VoiceRef"
    assert request.kw == {"voice_key": "fake-voice-key"}
    assert result == SynthOptions(None, 1.5, 0.5, 0.25, {"a": 1.0})


def test_get_synth_options_failure_maps_to_voice_load_error(ready, world):
    world.script.unary["GetSynthesisOptions"] = RuntimeError("unknown voice")
    with pytest.raises(VoiceLoadError, match="unknown voice"):
        ready.get_synth_options("x")


# ---- set_synth_options


def test_set_synth_options_builds_nested_request_with_none_defaults(ready, world):
    world.script.unary["SetSynthesisOptions"] = object()
    assert ready.set_synth_options("fake-voice-key", length_scale=1.2) is None
    ((_, request),) = [c for c in world.script.calls if c[0] == "SetSynthesisOptions"]
    assert type(request).__name__ == "VoiceSynthesisSettings"
    assert request.kw["voice_key"] == "fake-voice-key"
    inner = request.kw["synthesis_options"]
    assert type(inner).__name__ == "SynthesisSettings"
    assert inner.kw == {
        "speaker": None,
        "length_scale": 1.2,
        "noise_scale": None,
        "noise_w": None,
        "parameters": None,
    }


def test_set_synth_options_passes_all_fields(ready, world):
    world.script.unary["SetSynthesisOptions"] = object()
    ready.set_synth_options(
        "v",
        speaker="beta",
        length_scale=1.0,
        noise_scale=0.3,
        noise_w=0.4,
        parameters={"p": 1},
    )
    ((_, request),) = [c for c in world.script.calls if c[0] == "SetSynthesisOptions"]
    assert request.kw["synthesis_options"].kw == {
        "speaker": "beta",
        "length_scale": 1.0,
        "noise_scale": 0.3,
        "noise_w": 0.4,
        "parameters": {"p": 1},
    }


def test_set_synth_options_failure_maps_to_voice_load_error(ready, world):
    world.script.unary["SetSynthesisOptions"] = RuntimeError("rejected")
    with pytest.raises(VoiceLoadError, match="rejected"):
        ready.set_synth_options("v", speaker="beta")


# ---- synthesize / speak


def synth_requests(world):
    return [
        (n, r) for n, r in world.script.calls if n.startswith("SynthesizeUtterance")
    ]


def test_synthesize_yields_audio_bytes_in_order(ready, world):
    world.script.synth = [Synth([b"one", b"two", b"three"])]
    assert run_synthesize(ready) == [b"one", b"two", b"three"]


def test_synthesize_without_prosody_values_sends_no_prosody(ready, world):
    run_synthesize(ready)
    ((name, request),) = synth_requests(world)
    assert name == "SynthesizeUtterance"
    assert type(request).__name__ == "SynthesisRequest"
    assert request.kw == {"voice_key": "fake-voice", "text": "hello", "prosody": None}


@pytest.mark.parametrize(
    "field",
    ["rate", "volume", "pitch", "sentence_silence_ms"],
)
def test_synthesize_sends_prosody_when_any_single_value_is_set(ready, world, field):
    run_synthesize(ready, **{field: 0})
    ((_, request),) = synth_requests(world)
    prosody = request.kw["prosody"]
    assert type(prosody).__name__ == "ProsodyControls"
    expected = {
        "rate": None,
        "volume": None,
        "pitch": None,
        "appended_silence_ms": None,
    }
    expected["appended_silence_ms" if field == "sentence_silence_ms" else field] = 0
    assert prosody.kw == expected


def test_synthesize_prosody_carries_all_values(ready, world):
    run_synthesize(ready, rate=1.5, volume=80, pitch=0.9, sentence_silence_ms=250)
    ((_, request),) = synth_requests(world)
    assert request.kw["prosody"].kw == {
        "rate": 1.5,
        "volume": 80,
        "pitch": 0.9,
        "appended_silence_ms": 250,
    }


def test_synthesize_streaming_selects_realtime_method(ready, world):
    run_synthesize(ready, streaming=True)
    assert [n for n, _ in synth_requests(world)] == ["SynthesizeUtteranceRealtime"]


def test_synthesize_non_streaming_selects_plain_method(ready, world):
    run_synthesize(ready, streaming=False)
    assert [n for n, _ in synth_requests(world)] == ["SynthesizeUtterance"]


def test_synthesize_error_maps_to_synthesis_error_with_cause(ready, world):
    world.script.synth = [Synth([], RuntimeError("stream broke"))]
    with pytest.raises(SynthesisError, match="^stream broke$") as caught:
        run_synthesize(ready)
    assert isinstance(caught.value.__cause__, RuntimeError)
