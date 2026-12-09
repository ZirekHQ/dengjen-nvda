"""RULE-049: engine dying mid-session.

The reviewer marked the legacy statement of RULE-049 WRONG, so it is not the target.
Group 1 (legacy_only) documents what legacy does today. Group 2 (target_only) pins the
approved new behaviour and is expected to FAIL against legacy.
"""

import pytest
from support import Synth, SynthesisError, listening, run_synthesize

ESPEAK = "Failed to initialize eSpeak-ng"

legacy_only = pytest.mark.legacy_only
target_only = pytest.mark.target_only


# ---------------------------------------------------------------- group 1: legacy


@legacy_only
def test_rule049_legacy_dead_engine_raises_synthesis_error_and_nothing_restarts(
    ready, world
):
    world.popen.instances[0].die(1)
    world.script.synth = [Synth([], RuntimeError("Connection refused"))]
    with pytest.raises(SynthesisError, match="^Connection refused$"):
        run_synthesize(ready)
    assert len(world.popen.instances) == 1
    assert len(world.channels) == 1
    assert (
        len([c for c in world.script.calls if c[0].startswith("SynthesizeUtterance")])
        == 1
    )


@legacy_only
def test_rule049_legacy_every_later_utterance_keeps_failing(ready, world):
    world.popen.instances[0].die(1)
    world.script.synth = [Synth([], RuntimeError("Connection refused"))]
    for _ in range(3):
        with pytest.raises(SynthesisError):
            run_synthesize(ready)
    assert len(world.popen.instances) == 1


@legacy_only
def test_rule049_legacy_chunks_before_the_failure_are_delivered_first(ready, world):
    world.popen.instances[0].die(1)
    world.script.synth = [Synth([b"a", b"b"], RuntimeError("cut off"))]
    received = []

    async def consume():
        async for chunk in ready.synthesize("v", "t", None, None, None, None, False):
            received.append(chunk)

    import asyncio

    with pytest.raises(SynthesisError, match="cut off"):
        asyncio.run(consume())
    assert received == [b"a", b"b"]


@legacy_only
def test_rule049_legacy_espeak_failure_gets_the_data_directory_hint(ready, world):
    import os

    world.script.synth = [Synth([], RuntimeError(f"engine: {ESPEAK}"))]
    data_dir = os.path.join(world.app_dir, "synthDrivers", "espeak-ng-data")
    with pytest.raises(SynthesisError) as caught:
        run_synthesize(ready)
    assert str(caught.value) == (
        f"engine: {ESPEAK} NVDA's eSpeak data at {data_dir} may not match "
        "the engine's eSpeak library; update NVDA and this add-on together."
    )


@legacy_only
def test_rule049_legacy_failure_with_a_live_engine_also_just_raises(ready, world):
    world.script.synth = [Synth([], RuntimeError("deadline exceeded"))]
    with pytest.raises(SynthesisError, match="deadline exceeded"):
        run_synthesize(ready)
    assert len(world.popen.instances) == 1


# ----------------------------------------------------------------- group 2: target


def synth_attempts(world):
    return len(
        [c for c in world.script.calls if c[0].startswith("SynthesizeUtterance")]
    )


@target_only
def test_rule049_target_exited_engine_is_restarted_once_and_utterance_retried(
    ready, world
):
    world.popen.instances[0].die(1)
    world.popen.scripts = [listening(50300)]
    world.script.synth = [
        Synth([], RuntimeError("Connection refused")),
        Synth([b"pcm1", b"pcm2"]),
    ]
    assert run_synthesize(ready) == [b"pcm1", b"pcm2"]
    assert len(world.popen.instances) == 2
    assert world.channels[-1].target == "127.0.0.1:50300"
    assert synth_attempts(world) == 2


@target_only
def test_rule049_target_failure_with_live_engine_does_not_restart(ready, world):
    assert world.popen.instances[0].poll() is None
    world.script.synth = [Synth([], RuntimeError("deadline exceeded"))]
    with pytest.raises(SynthesisError, match="deadline exceeded"):
        run_synthesize(ready)
    assert len(world.popen.instances) == 1
    assert synth_attempts(world) == 1


@target_only
def test_rule049_target_second_failure_raises_synthesis_error_after_a_single_restart(
    ready, world
):
    world.popen.instances[0].die(1)
    world.script.synth = [
        Synth([], RuntimeError("first")),
        Synth([], RuntimeError("second")),
    ]
    with pytest.raises(SynthesisError, match="second"):
        run_synthesize(ready)
    assert len(world.popen.instances) == 2
    assert synth_attempts(world) == 2


@target_only
def test_rule049_target_second_failure_after_restart_never_triggers_a_third_launch(
    ready, world
):
    world.popen.instances[0].die(1)
    world.script.synth = [
        Synth([], RuntimeError("first")),
        Synth([], RuntimeError("second")),
    ]
    with pytest.raises(SynthesisError):
        run_synthesize(ready)
    world.popen.instances[1].die(1)
    assert len(world.popen.instances) == 2
    assert synth_attempts(world) == 2


@target_only
def test_rule049_target_restart_budget_is_per_utterance(ready, world):
    world.popen.instances[0].die(1)
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"ok1"])]
    assert run_synthesize(ready) == [b"ok1"]
    world.popen.instances[1].die(1)
    world.script.synth = [Synth([], RuntimeError("down again")), Synth([b"ok2"])]
    assert run_synthesize(ready) == [b"ok2"]
    assert len(world.popen.instances) == 3


@target_only
def test_rule049_target_no_restart_once_shutdown_has_begun(vm, ready, world):
    world.popen.instances[0].die(1)
    vm._STATE.closing = True
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"late"])]
    with pytest.raises(SynthesisError, match="shutting down"):
        run_synthesize(ready)
    assert len(world.popen.instances) == 1
    assert synth_attempts(world) == 1


@target_only
def test_rule049_target_explicit_initialize_after_shutdown_launches_again(
    vm, ready, world
):
    vm.terminate()
    world.popen.scripts = [listening(50301)]
    vm.initialize().result(timeout=5)
    assert len(world.popen.instances) == 2
