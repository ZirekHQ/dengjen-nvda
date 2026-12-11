"""
Tests for the helper restart: when dengjen-tts-grpc.exe exits mid-session the
backend relaunches it once, replays every loaded voice onto the new helper and
retries the utterance. The real helper is covered by tests_contract/.
"""

import asyncio
import types

import pytest
from dengjen_neural_voices.adapters import dengjen_grpc
from dengjen_neural_voices.ports.tts_backend import (
    EngineRestartError,
    SynthesisError,
    VoiceLoadError,
)

backend = dengjen_grpc.DengjenGrpcBackend()
pytestmark = pytest.mark.usefixtures("grpc_calls_inline")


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


def _stream():
    return backend.synthesize("v", "hi", None, None, None, None, False)


def _synthesize():
    return _drain(_stream())


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    dengjen_grpc._STATE.voices.clear()
    monkeypatch.setattr(dengjen_grpc._STATE, "closing", False)
    monkeypatch.setattr(dengjen_grpc._STATE, "relaunch", None)
    monkeypatch.setattr(dengjen_grpc, "GRPC_SERVER_PROCESS", _Process(exited=True))
    yield
    dengjen_grpc._STATE.voices.clear()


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

    async def fake_load(path):
        return info

    monkeypatch.setattr(dengjen_grpc, "load_voice", fake_load)
    backend.load_voice("/voices/v.json")
    assert dengjen_grpc._STATE.voices == {
        "v": dengjen_grpc._RememberedVoice("/voices/v.json")
    }


async def _set_nothing(*args, **kwargs):
    return None


def test_set_synth_options_remembers_only_the_values_that_were_set(monkeypatch):
    dengjen_grpc._remember_voice("v", "/voices/v.json")
    monkeypatch.setattr(dengjen_grpc, "set_synth_options", _set_nothing)
    backend.set_synth_options("v", speaker=2, length_scale=None)
    backend.set_synth_options("v", noise_w=0.5)
    assert dengjen_grpc._STATE.voices["v"].options == {"speaker": 2, "noise_w": 0.5}


def test_set_synth_options_ignores_a_voice_that_was_never_loaded(monkeypatch):
    monkeypatch.setattr(dengjen_grpc, "set_synth_options", _set_nothing)
    backend.set_synth_options("ghost", speaker=1)
    assert dengjen_grpc._STATE.voices == {}


def test_a_dead_helper_is_restarted_voices_replayed_and_the_utterance_retried(
    monkeypatch, relaunch
):
    service, restarts = relaunch
    dengjen_grpc._remember_voice("/A", "/a")
    dengjen_grpc._remember_options("/A", {"speaker": "s3"})
    dengjen_grpc._remember_voice("/B", "/b")
    calls = _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"), [b"x", b"y"])

    assert _synthesize() == [b"x", b"y"]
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
        _synthesize()
    assert restarts == []


def test_no_helper_process_is_not_restarted(monkeypatch, relaunch):
    _, restarts = relaunch
    monkeypatch.setattr(dengjen_grpc, "GRPC_SERVER_PROCESS", None)
    _speak_script(monkeypatch, RuntimeError("boom"))
    with pytest.raises(SynthesisError):
        _synthesize()
    assert restarts == []


def test_a_second_failure_after_the_restart_is_raised(monkeypatch, relaunch):
    _, restarts = relaunch
    calls = _speak_script(monkeypatch, RuntimeError("one"), RuntimeError("two"))
    with pytest.raises(SynthesisError, match="two"):
        _synthesize()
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
        async for chunk in _stream():
            chunks.append(chunk)

    session = run()
    with pytest.raises(SynthesisError, match="died mid-stream"):
        asyncio.run(session)
    assert chunks == [b"a"]
    assert restarts == []


def test_a_voice_that_returns_under_another_key_fails_the_utterance(
    monkeypatch, relaunch
):
    service, _ = relaunch
    service.returned_key = "other"
    dengjen_grpc._remember_voice("v", "/a")
    _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"))
    with pytest.raises(SynthesisError, match="came back as other"):
        _synthesize()


def test_a_relaunch_failure_surfaces_as_synthesis_error(monkeypatch):
    async def failing():
        raise RuntimeError("Failed to start the Dengjen GRPC server")

    monkeypatch.setattr(dengjen_grpc, "_ensure_engine", failing)
    _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"))
    with pytest.raises(SynthesisError, match="Failed to start"):
        _synthesize()


def test_a_relaunch_failure_is_an_engine_restart_error(monkeypatch):
    async def failing():
        raise RuntimeError("Failed to start the Dengjen GRPC server")

    monkeypatch.setattr(dengjen_grpc, "_ensure_engine", failing)
    _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"))
    with pytest.raises(EngineRestartError):
        _synthesize()


def test_a_voice_that_fails_to_replay_on_a_live_engine_is_not_an_engine_restart_error(
    monkeypatch, relaunch
):
    service, _ = relaunch
    service.returned_key = "other"
    dengjen_grpc._remember_voice("v", "/a")
    _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"))
    with pytest.raises(SynthesisError, match="came back as other") as raised:
        _synthesize()
    assert not isinstance(raised.value, EngineRestartError)


def test_an_ordinary_synthesis_failure_is_not_an_engine_restart_error(
    monkeypatch, relaunch
):
    monkeypatch.setattr(dengjen_grpc, "GRPC_SERVER_PROCESS", _Process(exited=False))
    _speak_script(monkeypatch, RuntimeError("bad text"))
    with pytest.raises(SynthesisError) as raised:
        _synthesize()
    assert not isinstance(raised.value, EngineRestartError)


def test_an_unreadable_process_state_counts_as_running(monkeypatch):
    class Broken:
        def poll(self):
            raise OSError("gone")

    monkeypatch.setattr(dengjen_grpc, "GRPC_SERVER_PROCESS", Broken())
    assert dengjen_grpc._engine_exited() is False


class _FlakyService(_Service):
    def __init__(self, broken_paths):
        super().__init__()
        self.broken_paths = broken_paths

    async def LoadVoice(self, request):
        if request.path in self.broken_paths:
            raise RuntimeError(f"missing {request.path}")
        self.returned_key = request.path.lstrip("/")
        return await super().LoadVoice(request)


def _relaunch_with(monkeypatch, service):
    async def fake_ensure_engine():
        monkeypatch.setattr(dengjen_grpc, "DENGJEN_GRPC_SERVICE", service)

    monkeypatch.setattr(dengjen_grpc, "_ensure_engine", fake_ensure_engine)


def test_a_deleted_inactive_voice_does_not_block_the_active_voice(monkeypatch):
    service = _FlakyService({"/gone"})
    _relaunch_with(monkeypatch, service)
    dengjen_grpc._remember_voice("old", "/gone")
    dengjen_grpc._remember_voice("v", "/v")
    _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"), [b"ok"])

    assert _synthesize() == [b"ok"]
    assert service.loads == ["/v"]
    voices = dengjen_grpc._STATE.voices
    assert (voices["old"].loaded, voices["v"].loaded) == (False, True)


def test_the_spoken_voice_failing_to_restore_fails_the_utterance_but_replays_the_rest(
    monkeypatch,
):
    service = _FlakyService({"/v"})
    _relaunch_with(monkeypatch, service)
    dengjen_grpc._remember_voice("v", "/v")
    dengjen_grpc._remember_voice("other", "/other")
    _speak_script(monkeypatch, RuntimeError("UNAVAILABLE"))

    with pytest.raises(SynthesisError, match="missing /v"):
        _synthesize()
    assert service.loads == ["/other"]
    voices = dengjen_grpc._STATE.voices
    assert (voices["v"].loaded, voices["other"].loaded) == (False, True)


def test_cancelling_the_utterance_does_not_stop_the_voice_replay(monkeypatch):
    service = _Service()
    dengjen_grpc._remember_voice("A", "/a")
    dengjen_grpc._remember_voice("B", "/b")
    dengjen_grpc._remember_voice("C", "/c")

    async def run():
        monkeypatch.setattr(dengjen_grpc, "DENGJEN_GRPC_SERVICE", service)

        async def fake_ensure_engine():
            await asyncio.sleep(0)

        monkeypatch.setattr(dengjen_grpc, "_ensure_engine", fake_ensure_engine)
        task = asyncio.ensure_future(
            dengjen_grpc._restart_engine(
                RuntimeError("x"), "A", dengjen_grpc._STATE.generation
            )
        )
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.05)

    asyncio.run(run())
    assert service.loads == ["/a", "/b", "/c"]


def _voice_info(key):
    return types.SimpleNamespace(
        voice_key=key,
        supports_streaming_output=False,
        audio=types.SimpleNamespace(sample_rate=22050),
        speakers={},
        synthesis_options=types.SimpleNamespace(
            speaker=0, length_scale=1.0, noise_scale=0.6, noise_w=0.8, parameters={}
        ),
    )


def _load_script(monkeypatch, *outcomes):
    """Each outcome is an exception to fail with or a voice key to return."""
    calls = []

    async def fake_load(path):
        calls.append(path)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return _voice_info(outcome)

    monkeypatch.setattr(dengjen_grpc, "load_voice", fake_load)
    return calls


@pytest.fixture
def restart_recorder(monkeypatch):
    restarts = []

    async def fake_recover(voice_id, generation):
        restarts.append(voice_id)

    monkeypatch.setattr(dengjen_grpc, "_recover", fake_recover)
    return restarts


def test_rule049_load_voice_on_a_dead_helper_restarts_it_and_loads_the_voice(
    monkeypatch, restart_recorder
):
    calls = _load_script(monkeypatch, RuntimeError("UNAVAILABLE"), "v")

    assert backend.load_voice("/voices/v.json").backend_voice_id == "v"
    assert len(restart_recorder) == 1
    assert calls == ["/voices/v.json", "/voices/v.json"]
    assert dengjen_grpc._STATE.voices == {
        "v": dengjen_grpc._RememberedVoice("/voices/v.json")
    }


def test_rule049_load_voice_on_a_live_helper_is_not_restarted(
    monkeypatch, restart_recorder
):
    monkeypatch.setattr(dengjen_grpc, "GRPC_SERVER_PROCESS", _Process(exited=False))
    _load_script(monkeypatch, RuntimeError("bad config"))

    with pytest.raises(VoiceLoadError, match="bad config"):
        backend.load_voice("/voices/v.json")
    assert restart_recorder == []


def test_rule049_load_voice_failing_after_the_restart_is_raised(
    monkeypatch, restart_recorder
):
    calls = _load_script(monkeypatch, RuntimeError("one"), RuntimeError("two"))

    with pytest.raises(VoiceLoadError, match="two"):
        backend.load_voice("/voices/v.json")
    assert len(restart_recorder) == 1
    assert len(calls) == 2
    assert dengjen_grpc._STATE.voices == {}


class _RecordingFuture:
    def __init__(self):
        self.timeouts = []

    def result(self, timeout=None):
        self.timeouts.append(timeout)
        return _voice_info("v")


def test_rule049_the_restart_wait_grows_with_the_voices_to_replay(monkeypatch):
    future = _RecordingFuture()
    monkeypatch.setattr(dengjen_grpc, "_call_restarting_once", lambda *_: future)
    dengjen_grpc._remember_voice("a", "/a")
    dengjen_grpc._remember_voice("b", "/b")

    backend.load_voice("/voices/v.json")
    backend.load_voice("/voices/v.json")
    first, second = future.timeouts
    assert second - first == dengjen_grpc.CALL_TIMEOUT


def test_rule049_overlapping_restarts_share_one_relaunch(monkeypatch):
    service = _Service()
    starts = []

    async def fake_ensure_engine():
        starts.append(None)
        await asyncio.sleep(0)
        monkeypatch.setattr(dengjen_grpc, "DENGJEN_GRPC_SERVICE", service)

    monkeypatch.setattr(dengjen_grpc, "_ensure_engine", fake_ensure_engine)
    dengjen_grpc._remember_voice("/A", "/a")

    async def run():
        generation = dengjen_grpc._STATE.generation
        return await asyncio.gather(
            dengjen_grpc._recover("/A", generation),
            dengjen_grpc._recover(None, generation),
        )

    assert asyncio.run(run()) == [None, None]
    assert len(starts) == 1
    assert service.loads == ["/a"]


def test_rule049_a_cancelled_voice_switch_does_not_cancel_the_shared_relaunch(
    monkeypatch,
):
    service = _Service()

    async def fake_ensure_engine():
        await asyncio.sleep(0)
        monkeypatch.setattr(dengjen_grpc, "DENGJEN_GRPC_SERVICE", service)

    monkeypatch.setattr(dengjen_grpc, "_ensure_engine", fake_ensure_engine)
    monkeypatch.setattr(dengjen_grpc._STATE, "relaunch", None)
    dengjen_grpc._remember_voice("/A", "/a")

    async def run():
        generation = dengjen_grpc._STATE.generation
        voice_switch = asyncio.ensure_future(dengjen_grpc._recover(None, generation))
        speech = asyncio.ensure_future(dengjen_grpc._recover("/A", generation))
        await asyncio.sleep(0)
        voice_switch.cancel()
        return await speech

    assert asyncio.run(run()) is None
    assert service.loads == ["/a"]


def test_rule049_terminate_tears_down_when_the_relaunch_loop_closed(monkeypatch):
    torn_down = []
    gone = asyncio.new_event_loop()
    monkeypatch.setattr(dengjen_grpc._STATE, "relaunch", gone.create_future())
    gone.close()
    monkeypatch.setattr(
        dengjen_grpc, "close_channel", lambda: torn_down.append("channel")
    )
    monkeypatch.setattr(dengjen_grpc.aio, "terminate", lambda: torn_down.append("loop"))

    dengjen_grpc.terminate()

    assert torn_down == ["channel", "loop"]
    assert dengjen_grpc._STATE.relaunch is None


def test_rule049_terminate_cancels_a_running_relaunch(monkeypatch):
    started = []

    async def fake_ensure_engine():
        started.append(None)
        await asyncio.Event().wait()

    monkeypatch.setattr(dengjen_grpc, "_ensure_engine", fake_ensure_engine)
    monkeypatch.setattr(dengjen_grpc._STATE, "relaunch", None)
    monkeypatch.setattr(dengjen_grpc, "close_channel", lambda: None)
    monkeypatch.setattr(dengjen_grpc.aio, "terminate", lambda: None)

    async def run():
        task = dengjen_grpc._relaunch_task(dengjen_grpc._STATE.generation)
        await asyncio.sleep(0)
        dengjen_grpc.terminate()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return task.cancelled()

    assert asyncio.run(run()) is True
    assert started == [None]
    assert dengjen_grpc._STATE.relaunch is None


def test_rule049_load_voice_whose_restart_fails_raises_voice_load_error(monkeypatch):
    async def failing_recover(voice_id, generation):
        raise RuntimeError("Failed to start the Dengjen GRPC server")

    monkeypatch.setattr(dengjen_grpc, "_recover", failing_recover)
    calls = _load_script(monkeypatch, RuntimeError("UNAVAILABLE"))

    with pytest.raises(VoiceLoadError, match="Failed to start"):
        backend.load_voice("/voices/v.json")
    assert len(calls) == 1
