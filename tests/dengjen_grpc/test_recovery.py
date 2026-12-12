"""Helper recovery around option reads, failed replays and shutdown."""

import asyncio
import types

import pytest

from tests.dengjen_grpc.support import (
    HANG,
    BackendUnavailableError,
    EngineRestartError,
    Synth,
    SynthesisError,
    SynthOptions,
    VoiceLoadError,
    listening,
    run_synthesize,
)


def voice_info(key="fake-voice"):
    return types.SimpleNamespace(
        voice_key=key,
        supports_streaming_output=False,
        audio=types.SimpleNamespace(sample_rate=22050),
        speakers={},
        synthesis_options=types.SimpleNamespace(
            speaker=None, length_scale=1.0, noise_scale=0.5, noise_w=0.25, parameters={}
        ),
    )


def settings(speaker="s1"):
    return types.SimpleNamespace(
        speaker=speaker, length_scale=1.0, noise_scale=0.5, noise_w=0.25, parameters={}
    )


def outcomes(*values):
    queue = list(values)

    def answer(_request):
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return answer


def names(world):
    return [name for name, _ in world.script.calls]


def loaded_paths(world):
    return [r.kw["path"] for n, r in world.script.calls if n == "LoadVoice"]


def crash(world, port=50400):
    world.popen.instances[-1].die(1)
    world.popen.scripts = [listening(port)]


def load_voices(backend, world, keys):
    world.script.unary["LoadVoice"] = lambda request: voice_info(
        keys[request.kw["path"]]
    )
    for path in keys:
        backend.load_voice(path)


# ---- option reads before synthesis share the restart


def test_option_read_on_an_exited_helper_restarts_it_and_replays_the_voice(
    ready, world
):
    world.script.unary["LoadVoice"] = voice_info()
    ready.load_voice("/fake/a.json")
    crash(world)
    world.script.unary["GetSynthesisOptions"] = outcomes(
        RuntimeError("Connection refused"), settings("s2")
    )
    assert ready.get_synth_options("fake-voice").speaker == "s2"
    assert len(world.popen.instances) == 2
    assert names(world)[1:] == [
        "GetSynthesisOptions",
        "LoadVoice",
        "GetSynthesisOptions",
    ]


def test_option_write_on_an_exited_helper_restarts_it_and_remembers_the_value(
    ready, world
):
    world.script.unary["LoadVoice"] = voice_info()
    ready.load_voice("/fake/a.json")
    crash(world)
    world.script.unary["SetSynthesisOptions"] = outcomes(
        RuntimeError("Connection refused"), object()
    )
    ready.set_synth_options("fake-voice", speaker="s3")
    assert len(world.popen.instances) == 2
    crash(world, 50401)
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"pcm"])]
    run_synthesize(ready)
    replay = [r for n, r in world.script.calls if n == "SetSynthesisOptions"][-1]
    assert replay.kw["synthesis_options"].kw["speaker"] == "s3"


def test_option_read_on_a_live_helper_fails_without_a_restart(ready, world):
    world.script.unary["GetSynthesisOptions"] = RuntimeError("unknown voice")
    with pytest.raises(VoiceLoadError, match="unknown voice"):
        ready.get_synth_options("fake-voice")
    assert len(world.popen.instances) == 1


def test_option_read_failing_after_the_restart_is_raised(ready, world):
    crash(world)
    world.script.unary["GetSynthesisOptions"] = RuntimeError("still down")
    with pytest.raises(VoiceLoadError, match="still down"):
        ready.get_synth_options("fake-voice")
    assert len(world.popen.instances) == 2
    assert names(world).count("GetSynthesisOptions") == 2


def test_option_read_when_no_helper_can_start_raises_the_restart_error(ready, world):
    crash(world)
    world.popen.error = OSError("spawn failed")
    world.script.unary["GetSynthesisOptions"] = RuntimeError("Connection refused")
    with pytest.raises(EngineRestartError, match="Failed to start"):
        ready.get_synth_options("fake-voice")


def test_option_write_when_no_helper_can_start_raises_the_restart_error(ready, world):
    crash(world)
    world.popen.error = OSError("spawn failed")
    world.script.unary["SetSynthesisOptions"] = RuntimeError("Connection refused")
    with pytest.raises(EngineRestartError, match="Failed to start"):
        ready.set_synth_options("fake-voice", speaker="s1")


def test_option_read_returns_the_mapped_options_after_a_restart(ready, world):
    crash(world)
    world.script.unary["GetSynthesisOptions"] = outcomes(
        RuntimeError("down"), settings(None)
    )
    assert ready.get_synth_options("fake-voice") == SynthOptions(None, 1.0, 0.5, 0.25)


# ---- a voice whose replay fails or times out stays loadable


def test_a_voice_whose_replay_failed_is_loaded_again_before_the_next_utterance(
    ready, world
):
    load_voices(ready, world, {"/fake/a.json": "a", "/fake/b.json": "b"})
    crash(world)
    world.script.unary["LoadVoice"] = lambda request: (
        RuntimeError("busy")
        if request.kw["path"] == "/fake/a.json"
        else voice_info("b")
    )
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"pcm"])]
    assert run_synthesize(ready, backend_voice_id="b") == [b"pcm"]
    world.script.unary["LoadVoice"] = voice_info("a")
    world.script.calls.clear()
    assert run_synthesize(ready, backend_voice_id="a") == [b"pcm"]
    assert names(world) == ["LoadVoice", "SynthesizeUtterance"]
    assert len(world.popen.instances) == 2


def test_a_reloaded_voice_gets_its_options_back(ready, world):
    load_voices(ready, world, {"/fake/a.json": "a"})
    world.script.unary["SetSynthesisOptions"] = object()
    ready.set_synth_options("a", length_scale=1.5)
    crash(world)
    world.script.unary["LoadVoice"] = RuntimeError("busy")
    with pytest.raises(VoiceLoadError, match="busy"):
        ready.get_synth_options("a")
    world.script.unary["LoadVoice"] = voice_info("a")
    world.script.unary["GetSynthesisOptions"] = settings()
    world.script.calls.clear()
    ready.get_synth_options("a")
    assert names(world) == ["LoadVoice", "SetSynthesisOptions", "GetSynthesisOptions"]


def test_a_loaded_voice_is_not_loaded_again(ready, world):
    load_voices(ready, world, {"/fake/a.json": "a"})
    world.script.calls.clear()
    run_synthesize(ready, backend_voice_id="a")
    assert names(world) == ["SynthesizeUtterance"]


def test_a_voice_that_still_fails_to_reload_fails_the_utterance(ready, world):
    load_voices(ready, world, {"/fake/a.json": "a"})
    crash(world)
    world.script.unary["LoadVoice"] = RuntimeError("model file missing")
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"pcm"])]
    with pytest.raises(SynthesisError, match="model file missing"):
        run_synthesize(ready, backend_voice_id="a")
    with pytest.raises(SynthesisError, match="model file missing"):
        run_synthesize(ready, backend_voice_id="a")
    assert len(world.popen.instances) == 2


def test_a_replay_that_never_answers_ends_recovery_and_the_others_replay(
    ready, world, vm, monkeypatch
):
    monkeypatch.setattr(vm, "CALL_TIMEOUT", 0.05)
    load_voices(ready, world, {"/fake/a.json": "a", "/fake/b.json": "b"})
    crash(world)
    world.script.unary["LoadVoice"] = lambda request: (
        HANG if request.kw["path"] == "/fake/a.json" else voice_info("b")
    )
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"pcm"])]
    assert run_synthesize(ready, backend_voice_id="b") == [b"pcm"]
    assert loaded_paths(world)[2:] == ["/fake/a.json", "/fake/b.json"]
    world.script.unary["LoadVoice"] = voice_info("a")
    assert run_synthesize(ready, backend_voice_id="a") == [b"pcm"]
    assert loaded_paths(world)[-1] == "/fake/a.json"


def test_two_uses_of_an_unloaded_voice_share_one_reload(ready, world):
    load_voices(ready, world, {"/fake/a.json": "a"})
    crash(world)
    world.script.unary["LoadVoice"] = RuntimeError("busy")
    world.script.synth = [Synth([], RuntimeError("down"))]
    with pytest.raises(SynthesisError, match="busy"):
        run_synthesize(ready, backend_voice_id="a")

    async def scenario():
        gate = asyncio.Event()

        async def slow_load():
            await gate.wait()
            return voice_info("a")

        world.script.unary["LoadVoice"] = lambda _request: slow_load()
        world.script.synth = [Synth([b"one"]), Synth([b"two"])]
        world.script.calls.clear()

        async def collect():
            stream = ready.synthesize("a", "t", None, None, None, None, False)
            return [chunk async for chunk in stream]

        both = asyncio.gather(collect(), collect())
        while "LoadVoice" not in names(world):
            await asyncio.sleep(0)
        for _ in range(5):
            await asyncio.sleep(0)
        gate.set()
        return await both

    assert asyncio.run(scenario()) == [[b"one"], [b"two"]]
    assert names(world).count("LoadVoice") == 1


# ---- failures in one helper generation share one relaunch


def test_a_late_failure_from_the_old_helper_reuses_the_finished_relaunch(ready, world):
    async def scenario():
        gate = asyncio.Event()
        crash(world)
        world.script.synth = [
            Synth([], RuntimeError("down"), gate=gate),
            Synth([], RuntimeError("down")),
            Synth([b"first"]),
            Synth([b"late"]),
        ]

        async def collect(voice):
            stream = ready.synthesize(voice, "t", None, None, None, None, False)
            return [chunk async for chunk in stream]

        late = asyncio.create_task(collect("late"))
        while "SynthesizeUtterance" not in names(world):
            await asyncio.sleep(0)
        first = await collect("first")
        gate.set()
        return first, await late

    assert asyncio.run(scenario()) == ([b"first"], [b"late"])
    assert len(world.popen.instances) == 2


# ---- shutdown during a spawn


def test_shutdown_while_the_helper_spawns_stops_it_and_saves_nothing(
    backend, vm, world
):
    world.popen.on_spawn = lambda _process: vm.terminate()
    with pytest.raises(BackendUnavailableError):
        backend.initialize()
    process = world.popen.instances[0]
    assert process.poll() is not None
    assert vm.GRPC_SERVER_PROCESS is None
    for name in ("DENGJEN_GRPC_SERVER_PORT", "GRPC_SERVER_PROCESS"):
        assert not hasattr(world.globalVars, name)
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_AUTH_TOKEN")


def test_shutdown_during_the_handshake_stops_the_helper_and_saves_nothing(
    backend, vm, world, monkeypatch
):
    wait = vm._wait_for_listening_port

    def terminate_then_wait(process, log_path, *args, **kwargs):
        vm.terminate()
        return wait(process, log_path, *args, **kwargs)

    monkeypatch.setattr(vm, "_wait_for_listening_port", terminate_then_wait)
    with pytest.raises(BackendUnavailableError):
        backend.initialize()
    assert world.popen.instances[0].poll() is not None
    assert vm.GRPC_SERVER_PROCESS is None
    assert vm.DENGJEN_GRPC_SERVER_PORT is None
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")
    assert not hasattr(world.globalVars, "GRPC_SERVER_PROCESS")


def test_a_handshake_from_before_a_shutdown_and_reload_is_not_adopted(
    backend, vm, world, monkeypatch
):
    wait = vm._wait_for_listening_port

    def terminate_reopen_then_wait(process, log_path, *args, **kwargs):
        vm.terminate()
        vm._reopen()
        return wait(process, log_path, *args, **kwargs)

    monkeypatch.setattr(vm, "_wait_for_listening_port", terminate_reopen_then_wait)
    with pytest.raises(BackendUnavailableError):
        backend.initialize()
    assert world.popen.instances[0].poll() is not None
    assert vm._STATE.generation == 0
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")
    assert not hasattr(world.globalVars, "GRPC_SERVER_PROCESS")
