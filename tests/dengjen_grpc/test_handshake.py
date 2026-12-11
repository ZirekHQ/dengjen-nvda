"""RULE-044 (engine port handshake) and the pure helper _describe_exit_code."""

import inspect
import os

import pytest

from tests.dengjen_grpc.support import FakeProcess, listening


def log_file(world, content):
    path = world.tmp / "handshake.log"
    path.write_bytes(content)
    return str(path)


def alive():
    return FakeProcess({})


def exited(code):
    process = FakeProcess({})
    process.die(code)
    return process


# ---- _describe_exit_code


@pytest.mark.parametrize(
    ("code", "text"),
    [
        (1, "1"),
        (0, "0"),
        (-9, "-9"),
        (
            0xC000001D,
            "3221225501; the CPU lacks an instruction set the engine requires (STATUS_ILLEGAL_INSTRUCTION)",
        ),
        (
            -1073741795,
            "-1073741795; the CPU lacks an instruction set the engine requires (STATUS_ILLEGAL_INSTRUCTION)",
        ),
        (0xC0000005, "3221225477"),
    ],
)
def test_rule044_describe_exit_code(vm, code, text):
    assert vm._describe_exit_code(code) == text


# ---- _wait_for_listening_port


def test_rule044_complete_line_returns_port(vm, world):
    path = log_file(world, listening(51234))
    assert (
        vm._wait_for_listening_port(alive(), path, timeout=1, poll_interval=0.01)
        == 51234
    )


def test_rule044_crlf_line_is_accepted(vm, world):
    path = log_file(world, listening(777, "\r\n"))
    assert (
        vm._wait_for_listening_port(alive(), path, timeout=1, poll_interval=0.01) == 777
    )


def test_rule044_line_after_other_output_is_found(vm, world):
    path = log_file(world, b"starting up\nwarming\n" + listening(4242) + b"serving\n")
    assert (
        vm._wait_for_listening_port(alive(), path, timeout=1, poll_interval=0.01)
        == 4242
    )


def test_rule044_first_listening_line_wins(vm, world):
    path = log_file(world, listening(1111) + listening(2222))
    assert (
        vm._wait_for_listening_port(alive(), path, timeout=1, poll_interval=0.01)
        == 1111
    )


def test_rule044_partial_line_without_newline_is_ignored_until_timeout(vm, world):
    path = log_file(world, b"DENGJEN_GRPC_LISTENING port=501")
    process = alive()
    with pytest.raises(TimeoutError) as caught:
        vm._wait_for_listening_port(process, path, timeout=0.2, poll_interval=0.01)
    assert (
        str(caught.value)
        == "dengjen-tts-grpc.exe did not report its listening port within 0.2s"
    )


def test_rule044_line_completed_during_polling_is_picked_up(vm, world):
    path = log_file(world, b"DENGJEN_GRPC_LISTENING port=50")

    class CompletingProcess(FakeProcess):
        polls = 0

        def poll(self):
            CompletingProcess.polls += 1
            if CompletingProcess.polls == 3:
                with open(path, "wb") as handle:
                    handle.write(listening(5000))

    assert (
        vm._wait_for_listening_port(
            CompletingProcess({}), path, timeout=2, poll_interval=0.01
        )
        == 5000
    )


def test_rule044_complete_line_wins_over_an_exited_process(vm, world):
    path = log_file(world, listening(6000))
    assert (
        vm._wait_for_listening_port(exited(1), path, timeout=1, poll_interval=0.01)
        == 6000
    )


def test_rule044_early_exit_raises_runtime_error_with_exit_code(vm, world):
    path = log_file(world, b"")
    process = exited(3)
    with pytest.raises(RuntimeError) as caught:
        vm._wait_for_listening_port(process, path, timeout=1, poll_interval=0.01)
    assert str(caught.value) == (
        "dengjen-tts-grpc.exe exited before reporting its listening port (exit code: 3)"
    )


def test_rule044_early_exit_with_illegal_instruction_adds_cpu_hint(vm, world):
    path = log_file(world, b"")
    process = exited(0xC000001D)
    with pytest.raises(RuntimeError) as caught:
        vm._wait_for_listening_port(process, path, timeout=1, poll_interval=0.01)
    assert str(caught.value) == (
        "dengjen-tts-grpc.exe exited before reporting its listening port (exit code: "
        "3221225501; the CPU lacks an instruction set the engine requires "
        "(STATUS_ILLEGAL_INSTRUCTION))"
    )


def test_rule044_missing_log_file_is_treated_as_empty(vm, world):
    missing = str(world.tmp / "nope.log")
    dead, running = exited(1), alive()
    with pytest.raises(RuntimeError):
        vm._wait_for_listening_port(dead, missing, timeout=1, poll_interval=0.01)
    with pytest.raises(TimeoutError):
        vm._wait_for_listening_port(running, missing, timeout=0.1, poll_interval=0.01)


def test_rule044_timeouts_and_poll_interval_are_pinned(vm):
    assert vm.PORT_HANDSHAKE_TIMEOUT == 10
    assert (
        inspect.signature(vm._wait_for_listening_port)
        .parameters["poll_interval"]
        .default
        == 0.05
    )
    assert (vm.SERVER_CHECK_TIMEOUT, vm.STARTUP_TIMEOUT, vm.CALL_TIMEOUT) == (
        15,
        20,
        10,
    )
    assert (vm.CHANNEL_CLOSE_TIMEOUT, vm.PROCESS_EXIT_TIMEOUT) == (5, 3)


def test_rule044_default_timeout_comes_from_the_constant(vm, world, monkeypatch):
    monkeypatch.setattr(vm, "PORT_HANDSHAKE_TIMEOUT", 0.1)
    path = log_file(world, b"")
    process = alive()
    with pytest.raises(TimeoutError, match="within 0.1s"):
        vm._wait_for_listening_port(process, path, poll_interval=0.01)


# ---- start_grpc_server failure paths


def failing_start(vm, world, monkeypatch, script):
    monkeypatch.setattr(vm, "PORT_HANDSHAKE_TIMEOUT", 0.2)
    world.popen.scripts = [script]
    return vm.start_grpc_server()


def test_rule044_timeout_kills_process_and_clears_state(vm, world, monkeypatch):
    assert (
        failing_start(vm, world, monkeypatch, b"DENGJEN_GRPC_LISTENING port=12")
        is False
    )
    (process,) = world.popen.instances
    assert process.killed is True
    assert vm.GRPC_SERVER_PROCESS is None
    assert vm.DENGJEN_GRPC_SERVER_PORT is None
    assert vm.SERVER_LOG_HANDLE is None
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")
    assert not hasattr(world.globalVars, "GRPC_SERVER_PROCESS")
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_AUTH_TOKEN")
    assert vm.DENGJEN_GRPC_AUTH_TOKEN is None
    assert world.log.has(
        "exception", "Dengjen GRPC server did not report a listening port; killing it."
    )


def test_rule044_early_exit_kills_process_and_returns_false(vm, world, monkeypatch):
    real_call = world.popen.__call__

    def launch_then_die(*args, **kwargs):
        process = real_call(*args, **kwargs)
        process.die(0xC000001D)
        return process

    monkeypatch.setattr("subprocess.Popen", launch_then_die)
    world.popen.scripts = [b""]
    assert vm.start_grpc_server() is False
    assert world.popen.instances[0].killed is True
    assert vm.GRPC_SERVER_PROCESS is None


def test_rule044_kill_failure_is_swallowed(vm, world, monkeypatch):
    real_call = world.popen.__call__

    def launch(*args, **kwargs):
        process = real_call(*args, **kwargs)
        process.kill_error = OSError("denied")
        return process

    monkeypatch.setattr("subprocess.Popen", launch)
    assert failing_start(vm, world, monkeypatch, b"") is False
    assert world.log.has("debug", "Failed to kill an unready GRPC server process")
    assert vm.GRPC_SERVER_PROCESS is None


def test_rule044_log_handle_is_closed_after_failure(vm, world, monkeypatch):
    failing_start(vm, world, monkeypatch, b"")
    handle = world.popen.instances[0].kwargs["stdout"]
    assert handle.closed is True
    assert os.path.exists(world.log_path)
