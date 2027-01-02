"""RULE-042 (VC++ runtime) and RULE-043 (reuse or launch the engine)."""

import os
import subprocess

from tests.dengjen_grpc.support import (
    ABOVE_NORMAL_PRIORITY_CLASS,
    CREATE_NEW_PROCESS_GROUP,
    DETACHED_PROCESS,
    FakeProcess,
    listening,
)

VC_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"


def save_live_engine(world, port=50001, token="fake-token-SAVED"):
    process = FakeProcess({})
    world.globalVars.DENGJEN_GRPC_SERVER_PORT = port
    world.globalVars.GRPC_SERVER_PROCESS = process
    world.globalVars.DENGJEN_GRPC_TLS_CERT = b"fake-saved-certificate"
    if token is not None:
        world.globalVars.DENGJEN_GRPC_AUTH_TOKEN = token
    return process


# ---- RULE-042


def test_rule042_vcruntime_missing_spawns_nothing_and_returns_false(vm, world):
    world.vcruntime_missing = True
    assert vm.start_grpc_server() is False
    assert world.windll_calls == ["vcruntime140_1.dll"]
    assert world.popen.instances == []
    assert not os.path.exists(world.log_path)


def test_rule042_vcruntime_missing_logs_error_with_download_link(vm, world):
    world.vcruntime_missing = True
    vm.start_grpc_server()
    assert world.log.messages("error") == [
        (
            "Dengjen GRPC server cannot start: vcruntime140_1.dll not found. "
            "The Microsoft Visual C++ 2015-2022 Redistributable (x64) is required. "
            f"Download and install it from {VC_URL} then restart NVDA."
        )
    ]


def test_rule042_vcruntime_missing_defers_message_box_through_wx_call_after(vm, world):
    import gui

    world.vcruntime_missing = True
    vm.start_grpc_server()
    ((func, args, kwargs),) = world.call_after
    assert func is gui.messageBox
    assert args == (
        (
            "Dengjen Neural Voices could not start because the "
            "Microsoft Visual C++ 2015-2022 Redistributable (x64) "
            f"is not installed.\n\nDownload and install it from:\n{VC_URL}\n\n"
            "Then restart NVDA."
        ),
        "Dengjen: missing dependency",
    )
    assert kwargs == {"style": 0x200, "parent": gui.mainFrame}


def test_rule042_dialog_failure_is_logged_not_raised(vm, world):
    world.vcruntime_missing = True
    world.call_after_error = RuntimeError("no gui")
    assert vm.start_grpc_server() is False
    assert world.log.has(
        "exception", "Failed to show VC++ redistributable warning dialog"
    )


def test_rule042_missing_gui_module_is_logged_not_raised(vm, world, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "gui", None)
    world.vcruntime_missing = True
    assert vm.start_grpc_server() is False
    assert world.log.has(
        "exception", "Failed to show VC++ redistributable warning dialog"
    )


def test_rule042_windll_unavailable_counts_as_missing(vm, world, monkeypatch):
    import ctypes

    monkeypatch.delattr(ctypes, "WinDLL")
    assert vm.start_grpc_server() is False
    assert world.popen.instances == []


def test_rule042_missing_runtime_clears_saved_state_first(vm, world):
    process = save_live_engine(world)
    process.die(1)
    world.vcruntime_missing = True
    vm.start_grpc_server()
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")
    assert not hasattr(world.globalVars, "GRPC_SERVER_PROCESS")
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_AUTH_TOKEN")


def test_rule042_live_saved_engine_is_reused_before_runtime_check(vm, world):
    save_live_engine(world)
    world.vcruntime_missing = True
    assert vm.start_grpc_server() is True
    assert world.windll_calls == []


# ---- RULE-043: reuse


def test_rule043_live_saved_engine_is_reused_without_spawn(vm, world):
    process = save_live_engine(world, port=50001, token="fake-token-SAVED")
    assert vm.start_grpc_server() is True
    assert world.popen.instances == []
    assert vm.DENGJEN_GRPC_SERVER_PORT == 50001
    assert vm.GRPC_SERVER_PROCESS is process
    assert vm.DENGJEN_GRPC_AUTH_TOKEN == "fake-token-SAVED"


def test_rule043_reused_engine_without_saved_token_has_none(vm, world):
    save_live_engine(world, token=None)
    assert vm.start_grpc_server() is True
    assert vm.DENGJEN_GRPC_AUTH_TOKEN is None


def test_rule043_saved_process_that_exited_is_not_reused(vm, world):
    save_live_engine(world).die(1)
    assert vm.start_grpc_server() is True
    assert len(world.popen.instances) == 1
    assert vm.DENGJEN_GRPC_SERVER_PORT == 50123


def test_rule043_saved_process_without_saved_port_is_not_reused(vm, world):
    process = FakeProcess({})
    world.globalVars.GRPC_SERVER_PROCESS = process
    world.globalVars.DENGJEN_GRPC_TLS_CERT = b"fake-saved-certificate"
    vm.start_grpc_server()
    assert len(world.popen.instances) == 1


def test_rule043_saved_process_poll_oserror_means_not_alive(vm, world):
    save_live_engine(world).poll_error = OSError("gone")
    vm.start_grpc_server()
    assert len(world.popen.instances) == 1
    assert world.log.has("debug", "Could not inspect the saved Dengjen GRPC helper")


# ---- RULE-043: launch


def test_rule043_launch_passes_exe_cwd_flags_and_stderr_to_stdout(vm, world):
    assert vm.start_grpc_server() is True
    kwargs = world.popen.instances[0].kwargs
    assert kwargs["args"] == os.path.join(world.bin_dir, "dengjen-tts-grpc.exe")
    assert kwargs["cwd"] == world.bin_dir
    assert kwargs["creationflags"] == (
        DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | ABOVE_NORMAL_PRIORITY_CLASS
    )
    assert kwargs["creationflags"] == 0x8208
    assert kwargs["stderr"] == subprocess.STDOUT


def test_rule043_launch_environment_is_exact(vm, world, monkeypatch):
    monkeypatch.setenv("FAKE_PARENT_VAR", "kept")
    monkeypatch.setenv("DENGJEN_GRPC", "debug")
    vm.start_grpc_server()
    env = world.popen.instances[0].kwargs["env"]
    assert env["FAKE_PARENT_VAR"] == "kept"
    assert env["DENGJEN_GRPC_AUTH_TOKEN"] == "fake-token-AAAA"
    assert env["DENGJEN_GRPC_SERVER_PORT"] == "0"
    assert env["DENGJEN_ESPEAKNG_DATA_DIRECTORY"] == os.path.join(
        world.app_dir, "synthDrivers"
    )
    assert env["DENGJEN_GRPC"] == "info"
    assert env["DENGJEN_FAKE_JA_DICT"] == world.ja_dir


def test_rule043_japanese_dictionary_environment_asked_with_dir_and_env(vm, world):
    vm.start_grpc_server()
    ((directory, env_seen),) = world.ja_env_calls
    assert directory == world.ja_dir
    assert env_seen["DENGJEN_GRPC_SERVER_PORT"] == "0"
    assert env_seen["DENGJEN_GRPC_AUTH_TOKEN"] == "fake-token-AAAA"


def test_rule043_token_is_32_bytes_of_urlsafe_randomness_per_launch(vm, world):
    vm.start_grpc_server()
    world.popen.instances[0].die(1)
    vm.start_grpc_server()
    assert world.token_calls == [32, 32]
    first, second = (
        p.kwargs["env"]["DENGJEN_GRPC_AUTH_TOKEN"] for p in world.popen.instances
    )
    assert (first, second) == ("fake-token-AAAA", "fake-token-BBBB")


def test_rule043_log_file_is_opened_wb_and_overwritten_each_launch(vm, world):
    os.makedirs(os.path.dirname(world.log_path))
    with open(world.log_path, "wb") as old:
        old.write(b"OLD CONTENT FROM A PREVIOUS LAUNCH\n")
    world.popen.scripts = [listening(50999)]
    vm.start_grpc_server()
    handle = world.popen.instances[0].kwargs["stdout"]
    assert handle.mode == "wb"
    assert os.path.samefile(handle.name, world.log_path)
    with open(world.log_path, "rb") as log_file:
        assert log_file.read() == listening(50999)


def test_rule043_successful_launch_saves_state_for_reuse(vm, world):
    assert vm.start_grpc_server() is True
    process = world.popen.instances[0]
    assert vm.GRPC_SERVER_PROCESS is process
    assert vm.DENGJEN_GRPC_SERVER_PORT == 50123
    assert vm.DENGJEN_GRPC_AUTH_TOKEN == "fake-token-AAAA"
    assert world.globalVars.DENGJEN_GRPC_SERVER_PORT == 50123
    assert world.globalVars.GRPC_SERVER_PROCESS is process
    assert world.globalVars.DENGJEN_GRPC_AUTH_TOKEN == "fake-token-AAAA"


def test_rule043_second_call_reuses_the_launched_engine(vm, world):
    vm.start_grpc_server()
    assert vm.start_grpc_server() is True
    assert len(world.popen.instances) == 1


def test_rule043_unwritable_log_returns_false_and_spawns_nothing(vm, world):
    os.makedirs(world.base_dir)
    with open(os.path.join(world.base_dir, "logs"), "wb") as blocker:
        blocker.write(b"a file where the logs folder should be")
    assert vm.start_grpc_server() is False
    assert world.popen.instances == []
    assert world.log.has("exception", "Failed to open server log file for writing")


def test_rule043_popen_error_returns_false_and_closes_log(vm, world):
    world.popen.error = OSError("spawn failed")
    assert vm.start_grpc_server() is False
    assert world.log.has(
        "exception",
        "Failed to start Dengjen GRPC server. The synth will not be available.",
    )
    assert vm.SERVER_LOG_HANDLE is None
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")


def test_rule043_previous_log_handle_is_closed_and_process_reaped_before_relaunch(
    vm, world
):
    class Handle:
        closed = False

        def close(self):
            self.closed = True

    old = FakeProcess({})
    old.die(1)
    handle = Handle()
    vm.SERVER_LOG_HANDLE = handle
    vm.GRPC_SERVER_PROCESS = old
    vm.start_grpc_server()
    assert handle.closed is True
    assert old.wait_calls == [0]
    assert vm.GRPC_SERVER_PROCESS is world.popen.instances[0]


def test_rule043_previous_process_wait_timeout_is_suppressed(vm, world):
    old = FakeProcess({})
    old.die(1)
    old.hang_on_wait = True
    vm.GRPC_SERVER_PROCESS = old
    assert vm.start_grpc_server() is True
