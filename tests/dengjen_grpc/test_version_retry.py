"""RULE-048 (one retry for an unready engine)."""

import pytest

from tests.dengjen_grpc.support import HANG, BackendUnavailableError, listening


def test_rule048_healthy_first_check_returns_version_without_retry(ready, world):
    assert ready.check_version() == "1.2.3"
    assert len(world.popen.instances) == 1


def test_rule048_first_failure_kills_engine_relaunches_and_checks_again(
    ready, vm, world
):
    world.script.version = [RuntimeError("no answer"), "9.9.9"]
    world.popen.scripts = [listening(50200)]
    assert ready.check_version() == "9.9.9"
    first, second = world.popen.instances
    assert first.killed is True
    assert second.killed is False
    assert vm.DENGJEN_GRPC_SERVER_PORT == 50200
    assert world.channels[0].closed is True
    assert world.channels[1].target == "127.0.0.1:50200"
    assert world.log.has("warning", "retrying once with a fresh subprocess")


def test_rule048_second_failure_raises_backend_unavailable_with_one_relaunch_only(
    ready, world
):
    world.script.version = [RuntimeError("first"), RuntimeError("second")]
    with pytest.raises(BackendUnavailableError, match="second") as caught:
        ready.check_version()
    assert isinstance(caught.value.__cause__, RuntimeError)
    assert len(world.popen.instances) == 2
    checks = [c for c in world.script.calls if c[0] == "GetDengjenVersion"]
    assert len(checks) == 2


def test_rule048_relaunch_failure_raises_backend_unavailable(ready, world):
    world.script.version = [RuntimeError("first")]
    world.popen.error = OSError("spawn failed")
    with pytest.raises(
        BackendUnavailableError, match="Failed to start the Dengjen GRPC server"
    ):
        ready.check_version()


def test_rule048_check_timeout_counts_as_failure(ready, vm, world, monkeypatch):
    monkeypatch.setattr(vm, "SERVER_CHECK_TIMEOUT", 0.1)
    world.script.version = [HANG, "2.0.0"]
    assert ready.check_version() == "2.0.0"
    assert world.popen.instances[0].killed is True


def test_rule048_failed_check_clears_cached_state(ready, vm, world):
    world.script.version = [RuntimeError("down"), RuntimeError("down")]
    world.popen.error = OSError("no relaunch")
    with pytest.raises(BackendUnavailableError):
        ready.check_version()
    assert vm.GRPC_SERVER_PROCESS is None
    assert vm.DENGJEN_GRPC_SERVER_PORT is None
    assert vm.CHANNEL is None
    assert vm.CHANNEL_PORT is None
    assert vm.DENGJEN_GRPC_SERVICE is None
    assert vm.SERVER_LOG_HANDLE is None
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")
    assert not hasattr(world.globalVars, "GRPC_SERVER_PROCESS")


def test_rule048_failed_initial_launch_is_not_retried(backend, world):
    world.popen.error = OSError("spawn failed")
    with pytest.raises(
        BackendUnavailableError, match="Failed to start the Dengjen GRPC server"
    ) as caught:
        backend.initialize()
    assert isinstance(caught.value.__cause__, RuntimeError)
    assert world.popen.instances == []
    assert world.channels == []


def test_rule048_vcruntime_missing_initialize_raises_backend_unavailable(
    backend, world
):
    world.vcruntime_missing = True
    with pytest.raises(BackendUnavailableError):
        backend.initialize()
    assert world.popen.instances == []
