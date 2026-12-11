"""RULE-049: the engine dies mid-session; the adapter restarts it once per utterance."""

import pytest

from tests.dengjen_grpc.support import Synth, SynthesisError, listening, run_synthesize


def synth_attempts(world):
    return len(
        [c for c in world.script.calls if c[0].startswith("SynthesizeUtterance")]
    )


def test_rule049_exited_engine_is_restarted_once_and_utterance_retried(ready, world):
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


def test_rule049_failure_with_live_engine_does_not_restart(ready, world):
    assert world.popen.instances[0].poll() is None
    world.script.synth = [Synth([], RuntimeError("deadline exceeded"))]
    with pytest.raises(SynthesisError, match="deadline exceeded"):
        run_synthesize(ready)
    assert len(world.popen.instances) == 1
    assert synth_attempts(world) == 1


def test_rule049_second_failure_raises_synthesis_error_after_a_single_restart(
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


def test_rule049_second_failure_after_restart_never_triggers_a_third_launch(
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


def test_rule049_restart_budget_is_per_utterance(ready, world):
    world.popen.instances[0].die(1)
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"ok1"])]
    assert run_synthesize(ready) == [b"ok1"]
    world.popen.instances[1].die(1)
    world.script.synth = [Synth([], RuntimeError("down again")), Synth([b"ok2"])]
    assert run_synthesize(ready) == [b"ok2"]
    assert len(world.popen.instances) == 3


def test_rule049_no_restart_once_shutdown_has_begun(vm, ready, world):
    world.popen.instances[0].die(1)
    vm._STATE.closing = True
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"late"])]
    with pytest.raises(SynthesisError, match="shutting down"):
        run_synthesize(ready)
    assert len(world.popen.instances) == 1
    assert synth_attempts(world) == 1


def test_rule049_explicit_initialize_after_shutdown_launches_again(vm, ready, world):
    vm.terminate()
    world.popen.scripts = [listening(50301)]
    vm.initialize().result(timeout=5)
    assert len(world.popen.instances) == 2
