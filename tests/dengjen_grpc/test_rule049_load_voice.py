"""RULE-049: a voice switch after the engine exited restarts it once, like speech does.

The dead engine is relaunched, the remembered voices are replayed, and the new voice
loads. Overlapping restarts join one relaunch.
"""

import asyncio
import concurrent.futures

import pytest

from tests.dengjen_grpc.support import (
    HANG,
    Synth,
    VoiceLoadError,
    listening,
    run_synthesize,
)
from tests.dengjen_grpc.test_rule049_voices import voice_info

KEYS = {"/fake/a.json": "a", "/fake/b.json": "b"}


def load_paths(world):
    return [r.kw["path"] for n, r in world.script.calls if n == "LoadVoice"]


def engine_that_dies(world):
    """LoadVoice answers while the first engine lives, then fails like a closed channel."""

    def answer(request):
        if world.popen.instances[-1].poll() is not None:
            return RuntimeError("Connection refused")
        return voice_info(KEYS[request.kw["path"]])

    world.script.unary["LoadVoice"] = answer


def kill_engine(world, port=50500):
    world.popen.instances[-1].die(1)
    world.popen.scripts = [listening(port)]


def test_rule049_load_voice_on_a_dead_engine_restarts_it_and_loads_the_voice(
    ready, world
):
    engine_that_dies(world)
    ready.load_voice("/fake/a.json")
    kill_engine(world)
    loaded = ready.load_voice("/fake/b.json")
    assert loaded.backend_voice_id == "b"
    assert len(world.popen.instances) == 2
    assert world.channels[-1].target == "127.0.0.1:50500"
    assert load_paths(world) == [
        "/fake/a.json",
        "/fake/b.json",
        "/fake/a.json",
        "/fake/b.json",
    ]


def test_rule049_the_voice_loaded_after_the_restart_is_replayed_next_time(ready, world):
    engine_that_dies(world)
    kill_engine(world)
    ready.load_voice("/fake/b.json")
    kill_engine(world, port=50501)
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"pcm"])]
    assert run_synthesize(ready, backend_voice_id="b") == [b"pcm"]
    assert load_paths(world)[-1] == "/fake/b.json"


def test_rule049_load_voice_on_a_live_engine_is_not_restarted(ready, world):
    world.script.unary["LoadVoice"] = RuntimeError("corrupt model")
    with pytest.raises(VoiceLoadError, match="corrupt model"):
        ready.load_voice("/fake/a.json")
    assert len(world.popen.instances) == 1
    assert len(load_paths(world)) == 1


def test_rule049_load_voice_failing_after_the_restart_raises_voice_load_error(
    ready, world
):
    world.script.unary["LoadVoice"] = RuntimeError("still broken")
    kill_engine(world)
    with pytest.raises(VoiceLoadError, match="still broken"):
        ready.load_voice("/fake/a.json")
    assert len(world.popen.instances) == 2
    assert len(load_paths(world)) == 2


def test_rule049_load_voice_never_restarts_twice(ready, world):
    kill_engine(world)

    def die_on_launch(request):
        world.popen.instances[-1].die(1)
        return RuntimeError("down again")

    world.script.unary["LoadVoice"] = die_on_launch
    with pytest.raises(VoiceLoadError):
        ready.load_voice("/fake/a.json")
    assert len(world.popen.instances) == 2


def test_rule049_load_voice_during_shutdown_raises_voice_load_error(vm, ready, world):
    world.script.unary["LoadVoice"] = RuntimeError("Connection refused")
    kill_engine(world)
    vm._STATE.closing = True
    with pytest.raises(VoiceLoadError, match="shutting down"):
        ready.load_voice("/fake/a.json")
    assert len(world.popen.instances) == 1


def test_rule049_the_restart_wait_grows_with_the_voices_to_replay(
    vm, ready, world, monkeypatch
):
    engine_that_dies(world)
    ready.load_voice("/fake/a.json")
    ready.load_voice("/fake/b.json")
    kill_engine(world)
    waits = []

    class Recorded(concurrent.futures.Future):
        def result(self, timeout=None):
            waits.append(timeout)
            raise RuntimeError("restart not run")

    monkeypatch.setattr(vm, "_call_restarting_once", lambda *_: Recorded())
    for _ in range(2):
        with pytest.raises(VoiceLoadError):
            ready.load_voice("/fake/a.json")
        vm._remember_voice("c", "/fake/c.json")
    reap_and_launch = vm.PROCESS_EXIT_TIMEOUT + vm.STARTUP_TIMEOUT
    reload_try_and_retry = 3 * vm.CALL_TIMEOUT
    assert waits[0] >= reap_and_launch + 2 * vm.CALL_TIMEOUT + reload_try_and_retry
    assert waits[1] - waits[0] == vm.CALL_TIMEOUT


def hang_replays_of_a(world):
    answer = world.script.unary["LoadVoice"]
    world.script.unary["LoadVoice"] = lambda request: (
        HANG if request.kw["path"] == "/fake/a.json" else answer(request)
    )
    return answer


def recover_on_engine_loop(vm, world, voice_id):
    recovery = asyncio.run_coroutine_threadsafe(
        vm._recover(voice_id, vm._STATE.generation), world.engine_loop
    )
    return recovery.result(timeout=5)


def test_rule049_a_replay_that_never_answers_ends_the_relaunch_at_its_deadline(
    vm, ready, world, monkeypatch
):
    engine_that_dies(world)
    ready.load_voice("/fake/a.json")
    ready.load_voice("/fake/b.json")
    kill_engine(world)
    hang_replays_of_a(world)
    monkeypatch.setattr(vm, "CALL_TIMEOUT", 0.05)
    with pytest.raises(TimeoutError, match="Voice a did not reload"):
        recover_on_engine_loop(vm, world, "a")
    assert vm._STATE.relaunch.done()
    assert load_paths(world)[-1] == "/fake/b.json"


def test_rule049_a_voice_whose_replay_timed_out_is_replayed_on_the_next_restart(
    vm, ready, world, monkeypatch
):
    engine_that_dies(world)
    ready.load_voice("/fake/a.json")
    kill_engine(world)
    answer = hang_replays_of_a(world)
    monkeypatch.setattr(vm, "CALL_TIMEOUT", 0.05)
    with pytest.raises(TimeoutError, match="Voice a did not reload"):
        recover_on_engine_loop(vm, world, "a")
    assert list(vm._STATE.voices) == ["a"]
    world.script.unary["LoadVoice"] = answer
    kill_engine(world, port=50501)
    recover_on_engine_loop(vm, world, "a")
    assert load_paths(world)[-1] == "/fake/a.json"


def test_rule049_overlapping_restarts_share_one_relaunch(vm, ready, world):
    engine_that_dies(world)
    ready.load_voice("/fake/a.json")
    kill_engine(world)

    async def both():
        generation = vm._STATE.generation
        await asyncio.gather(
            vm._recover("a", generation), vm._recover(None, generation)
        )

    asyncio.run_coroutine_threadsafe(both(), world.engine_loop).result(timeout=10)
    assert len(world.popen.instances) == 2
    assert load_paths(world) == ["/fake/a.json", "/fake/a.json"]


def test_rule049_terminate_cancels_a_running_relaunch_when_the_loop_survives(
    vm, ready, world, monkeypatch
):
    async def stuck():
        await asyncio.Event().wait()

    def loop_survives():
        raise RuntimeError("loop did not stop")

    monkeypatch.setattr(vm, "_ensure_engine", stuck)
    monkeypatch.setattr(vm.aio, "terminate", loop_survives)

    async def start():
        return vm._relaunch_task(vm._STATE.generation)

    loop = world.engine_loop
    task = asyncio.run_coroutine_threadsafe(start(), loop).result(timeout=5)
    vm.terminate()
    asyncio.run_coroutine_threadsafe(asyncio.sleep(0.01), loop).result(timeout=5)
    assert task.cancelled()
    assert vm._STATE.relaunch is None


def test_rule049_terminate_stops_the_engine_when_the_relaunch_loop_closed(
    vm, ready, world
):
    gone = asyncio.new_event_loop()
    vm._STATE.relaunch = gone.create_future()
    gone.close()
    engine = world.popen.instances[-1]
    vm.terminate()
    assert engine.terminated
    assert vm._STATE.relaunch is None


def test_rule049_a_cancelled_caller_does_not_cancel_the_shared_relaunch(
    vm, ready, world
):
    engine_that_dies(world)
    ready.load_voice("/fake/a.json")
    kill_engine(world)

    async def cancel_one():
        generation = vm._STATE.generation
        first = asyncio.ensure_future(vm._recover("a", generation))
        second = asyncio.ensure_future(vm._recover(None, generation))
        await asyncio.sleep(0)
        first.cancel()
        await second

    asyncio.run_coroutine_threadsafe(cancel_one(), world.engine_loop).result(timeout=10)
    assert len(world.popen.instances) == 2
    assert load_paths(world) == ["/fake/a.json", "/fake/a.json"]
