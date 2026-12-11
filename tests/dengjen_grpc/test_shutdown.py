"""RULE-050 (engine shutdown)."""

import pytest

from tests.dengjen_grpc.support import BackendUnavailableError


def test_rule050_terminate_is_registered_to_run_at_exit(vm, world):
    assert vm.terminate in world.atexit_registered


def test_rule050_shutdown_closes_channel_then_loop_then_engine_and_clears_state(
    ready, vm, world
):
    process = world.popen.instances[0]
    handle = process.kwargs["stdout"]
    world.events.clear()
    vm.terminate()
    assert world.events == ["channel.close", "aio.terminate", "process.terminate"]
    assert world.channels[0].closed is True
    assert process.wait_calls == [3]
    assert vm.CHANNEL is None
    assert vm.CHANNEL_PORT is None
    assert vm.DENGJEN_GRPC_SERVICE is None
    assert vm.GRPC_SERVER_PROCESS is None
    assert vm.DENGJEN_GRPC_SERVER_PORT is None
    assert vm.SERVER_LOG_HANDLE is None
    assert handle.closed is True
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")
    assert not hasattr(world.globalVars, "GRPC_SERVER_PROCESS")
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_AUTH_TOKEN")


def test_rule050_channel_error_does_not_skip_the_kill(ready, vm, world):
    world.channel_close_error = RuntimeError("close failed")
    vm.terminate()
    assert world.popen.instances[0].terminated is True
    assert world.aio_terminate_calls == 1


def test_rule050_loop_termination_error_does_not_skip_the_kill(ready, vm, world):
    world.aio_terminate_error = RuntimeError("loop stuck")
    vm.terminate()
    assert world.popen.instances[0].terminated is True
    assert vm.GRPC_SERVER_PROCESS is None


def test_rule050_slow_exit_is_logged_and_state_still_cleared(ready, vm, world):
    world.popen.instances[0].hang_on_wait = True
    vm.terminate()
    assert world.log.messages("warning") == [
        "Dengjen GRPC helper did not exit during shutdown"
    ]
    assert vm.GRPC_SERVER_PROCESS is None
    assert not hasattr(world.globalVars, "GRPC_SERVER_PROCESS")


def test_rule050_already_exited_engine_is_not_terminated_again(ready, vm, world):
    process = world.popen.instances[0]
    process.die(1)
    vm.terminate()
    assert process.terminated is False
    assert process.wait_calls == []
    assert vm.GRPC_SERVER_PROCESS is None


def test_rule050_terminate_failure_propagates_after_state_is_cleared(ready, vm, world):
    world.popen.instances[0].terminate_error = PermissionError("denied")
    with pytest.raises(PermissionError):
        vm.terminate()
    assert vm.GRPC_SERVER_PROCESS is None
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")
    assert vm.SERVER_LOG_HANDLE is None


def test_rule050_backend_shutdown_wraps_failure_as_backend_unavailable(ready, world):
    world.popen.instances[0].terminate_error = PermissionError("denied")
    with pytest.raises(BackendUnavailableError, match="denied"):
        ready.shutdown()


def test_rule050_shutdown_without_any_engine_is_harmless(backend, vm, world):
    backend.shutdown()
    assert world.aio_terminate_calls == 1
    assert vm.GRPC_SERVER_PROCESS is None


def test_rule050_close_channel_without_channel_resets_derived_state(vm):
    vm.CHANNEL_PORT = 1
    vm.DENGJEN_GRPC_SERVICE = object()
    vm.close_channel()
    assert vm.CHANNEL_PORT is None
    assert vm.DENGJEN_GRPC_SERVICE is None


def test_rule050_close_channel_with_dead_loop_discards_without_closing(
    ready, vm, world
):
    channel = world.channels[0]
    world.aio.ENGINE.event_loop = None
    vm.close_channel()
    assert channel.closed is False
    assert vm.CHANNEL is None
    assert world.log.has("debug", "Discarding the GRPC channel: its event loop is gone")


def test_rule050_close_channel_runs_on_the_owning_loop(ready, vm, world):
    channel = world.channels[0]
    vm.close_channel()
    assert channel.closed is True
