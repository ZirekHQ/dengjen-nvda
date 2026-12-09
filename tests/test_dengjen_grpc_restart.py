"""
Tests for the helper restart: when dengjen-tts-grpc.exe exits mid-session the
backend relaunches it once, replays every loaded voice onto the new helper and
retries the utterance (#400). The real helper is covered by tests_contract/.
"""

import asyncio
import types
from concurrent.futures import Future

import pytest
from dengjen_neural_voices.adapters import dengjen_grpc
from dengjen_neural_voices.ports.tts_backend import SynthesisError

backend = dengjen_grpc.DengjenGrpcBackend()


class _Process:
    def __init__(self, exited):
        self.exited = exited

    def poll(self):
        return 1 if self.exited else None


class _Service:
    def __init__(self, returned_key=None):
        self.loads = []
        self.options = []
        self.returned_key = returned_key

    async def LoadVoice(self, request):
        self.loads.append(request.path)
        key = self.returned_key or request.path.upper()
        return types.SimpleNamespace(voice_key=key)

    async def SetSynthesisOptions(self, request):
        self.options.append(request)


def _resolved(value):
    f = Future()
    f.set_result(value)
    return f


def _drain(agen):
    async def run():
        return [chunk async for chunk in agen]

    return asyncio.run(run())


def _speak_script(monkeypatch, *outcomes):
    """Each outcome is an exception to raise or a list of chunks to yield."""
    calls = []

    async def fake_speak(**kwargs):
        calls.append(kwargs)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        for chunk in outcome:
            yield types.SimpleNamespace(audio_bytes=chunk)

    monkeypatch.setattr(dengjen_grpc, "speak", fake_speak)
    return calls


def _synthesize():
    return backend.synthesize("v", "hi", None, None, None, None, False)


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    dengjen_grpc.LOADED_VOICES.clear()
    monkeypatch.setattr(dengjen_grpc, "GRPC_SERVER_PROCESS", _Process(exited=True))
    yield
    dengjen_grpc.LOADED_VOICES.clear()


@pytest.fixture
def relaunch(monkeypatch):
    service = _Service()
    restarts = []

    async def fake_ensure_engine():
        restarts.append(None)
        monkeypatch.setattr(dengjen_grpc, "DENGJEN_GRPC_SERVICE", service)

    monkeypatch.setattr(dengjen_grpc, "_ensure_engine", fake_ensure_engine)
    return service, restarts


def test_load_voice_remembers_the_config_path(monkeypatch):
    info = types.SimpleNamespace(
        voice_key="v",
        supports_streaming_output=False,
        audio=types.SimpleNamespace(sample_rate=22050),
        speakers={},
        synthesis_options=types.SimpleNamespace(
            speaker=0, length_scale=1.0, noise_scale=0.6, noise_w=0.8, parameters={}
        ),
    )
    monkeypatch.setattr(dengjen_grpc, "load_voice", lambda path: _resolved(info))
    backend.load_voice("/voices/v.json")
    assert dengjen_grpc.LOADED_VOICES == {
        "v": {"path": "/voices/v.json", "options": {}}
    }


def test_set_synth_options_remembers_only_the_values_that_were_set(monkeypatch):
    dengjen_grpc._remember_voice("v", "/voices/v.json")
    monkeypatch.setattr(
        dengjen_grpc, "set_synth_options", lambda *a, **k: _resolved(None)
    )
    backend.set_synth_options("v", speaker=2, length_scale=None)
    backend.set_synth_options("v", noise_w=0.5)
    assert dengjen_grpc.LOADED_VOICES["v"]["options"] == {"speaker": 2, "noise_w": 0.5}


def test_set_synth_options_ignores_a_voice_that_was_never_loaded(monkeypatch):
    monkeypatch.setattr(
        dengjen_grpc, "set_synth_options", lambda *a, **k: _resolved(None)
    )
    backend.set_synth_options("ghost", speaker=1)
    assert dengjen_grpc.LOADED_VOICES == {}


def test_a_dead_helper_is_restarted_voices_replayed_and_the_utterance_retried(
    monkeypatch, relaunch
):
    service, restarts = relaunch
    dengjen_grpc._remember_voice("/A", "/a")
    dengjen_grpc._remember_options("/A", {"speaker": "s3"})
    dengjen_grpc._remember_voice("/B", "/b")
    calls = _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"), [b"x", b"y"])

    assert _drain(_synthesize()) == [b"x", b"y"]
    assert len(restarts) == 1
    assert service.loads == ["/a", "/b"]
    assert [r.voice_key for r in service.options] == ["/A"]
    assert service.options[0].synthesis_options.speaker == "s3"
    assert len(calls) == 2


def test_a_live_helper_is_not_restarted(monkeypatch, relaunch):
    _, restarts = relaunch
    monkeypatch.setattr(dengjen_grpc, "GRPC_SERVER_PROCESS", _Process(exited=False))
    _speak_script(monkeypatch, RuntimeError("bad text"))
    with pytest.raises(SynthesisError, match="bad text"):
        _drain(_synthesize())
    assert restarts == []


def test_no_helper_process_is_not_restarted(monkeypatch, relaunch):
    _, restarts = relaunch
    monkeypatch.setattr(dengjen_grpc, "GRPC_SERVER_PROCESS", None)
    _speak_script(monkeypatch, RuntimeError("boom"))
    with pytest.raises(SynthesisError):
        _drain(_synthesize())
    assert restarts == []


def test_a_second_failure_after_the_restart_is_raised(monkeypatch, relaunch):
    _, restarts = relaunch
    calls = _speak_script(monkeypatch, RuntimeError("one"), RuntimeError("two"))
    with pytest.raises(SynthesisError, match="two"):
        _drain(_synthesize())
    assert len(restarts) == 1
    assert len(calls) == 2


def test_failure_after_audio_was_delivered_is_not_retried(monkeypatch, relaunch):
    _, restarts = relaunch

    async def partial(**kwargs):
        yield types.SimpleNamespace(audio_bytes=b"a")
        raise RuntimeError("died mid-stream")

    monkeypatch.setattr(dengjen_grpc, "speak", partial)
    chunks = []

    async def run():
        async for chunk in _synthesize():
            chunks.append(chunk)

    with pytest.raises(SynthesisError, match="died mid-stream"):
        asyncio.run(run())
    assert chunks == [b"a"]
    assert restarts == []


def test_a_voice_that_returns_under_another_key_fails_the_utterance(
    monkeypatch, relaunch
):
    service, _ = relaunch
    service.returned_key = "other"
    dengjen_grpc._remember_voice("/A", "/a")
    _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"))
    with pytest.raises(SynthesisError, match="came back as other"):
        _drain(_synthesize())


def test_a_relaunch_failure_surfaces_as_synthesis_error(monkeypatch):
    async def failing():
        raise RuntimeError("Failed to start the Dengjen GRPC server")

    monkeypatch.setattr(dengjen_grpc, "_ensure_engine", failing)
    _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"))
    with pytest.raises(SynthesisError, match="Failed to start"):
        _drain(_synthesize())


def test_an_unreadable_process_state_counts_as_running(monkeypatch):
    class Broken:
        def poll(self):
            raise OSError("gone")

    monkeypatch.setattr(dengjen_grpc, "GRPC_SERVER_PROCESS", Broken())
    assert dengjen_grpc._engine_exited() is False
