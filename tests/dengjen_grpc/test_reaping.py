"""RULE-047 (abandoned engine cleanup)."""

import os
import sys

import pytest

from tests.dengjen_grpc.support import FakeProc, FakeProcess

ERROR_PRIVILEGE_NOT_HELD = 1314


@pytest.fixture
def exe(world):
    with open(world.exe, "wb") as handle:
        handle.write(b"fake exe")
    return world.exe


def reap(vm, world, exe, *procs):
    world.psutil_procs = list(procs)
    vm._reap_stale_grpc_servers(exe)


def test_rule047_matching_name_exe_and_parent_is_terminated_and_awaited_3s(
    vm, world, exe
):
    proc = FakeProc(exe=exe)
    reap(vm, world, exe, proc)
    assert proc.terminated is True
    assert world.psutil_calls == [
        ("process_iter", ["name", "exe"]),
        ("wait_procs", [proc], 3),
    ]
    assert world.log.messages("info") == [
        "Removed 1 abandoned Dengjen GRPC helper process(es)"
    ]


def test_rule047_name_match_is_case_insensitive_substring(vm, world, exe):
    proc = FakeProc(name="C:\\x\\Dengjen-TTS-GRPC.EXE", exe=exe)
    reap(vm, world, exe, proc)
    assert proc.terminated is True


def test_rule047_exe_match_follows_links_via_samefile(vm, world, exe):
    link = world.tmp / "linked.exe"
    try:
        os.symlink(exe, link)
    except OSError as exc:
        if getattr(exc, "winerror", None) != ERROR_PRIVILEGE_NOT_HELD:
            raise
        pytest.skip("creating a symbolic link needs Developer Mode on Windows")
    proc = FakeProc(exe=str(link))
    reap(vm, world, exe, proc)
    assert proc.terminated is True


@pytest.mark.parametrize(
    "name",
    ["python.exe", "", None, RuntimeError("access denied")],
    ids=["other", "empty", "none", "raises"],
)
def test_rule047_other_name_is_left_alone(vm, world, exe, name):
    proc = FakeProc(name=name, exe=exe)
    reap(vm, world, exe, proc)
    assert proc.terminated is False


def test_rule047_other_executable_file_is_left_alone(vm, world, exe):
    other = world.tmp / "other-dengjen-tts-grpc.exe"
    other.write_bytes(b"different file")
    proc = FakeProc(exe=str(other))
    reap(vm, world, exe, proc)
    assert proc.terminated is False


@pytest.mark.parametrize(
    "exe_value",
    [None, "", RuntimeError("denied"), "/does/not/exist.exe"],
    ids=["none", "empty", "raises", "missing"],
)
def test_rule047_unreadable_or_missing_exe_is_left_alone(vm, world, exe, exe_value):
    proc = FakeProc(exe=exe_value)
    reap(vm, world, exe, proc)
    assert proc.terminated is False


def test_rule047_helper_parented_by_another_process_is_left_alone(vm, world, exe):
    proc = FakeProc(exe=exe, parent_pid=os.getpid() + 1)
    reap(vm, world, exe, proc)
    assert proc.terminated is False


def test_rule047_helper_without_parent_is_left_alone(vm, world, exe):
    proc = FakeProc(exe=exe)
    proc.parent_value = None
    reap(vm, world, exe, proc)
    assert proc.terminated is False


def test_rule047_parent_lookup_failure_is_left_alone(vm, world, exe):
    proc = FakeProc(exe=exe)
    proc.parent_value = RuntimeError("gone")
    reap(vm, world, exe, proc)
    assert proc.terminated is False


def test_rule047_only_matching_processes_among_many_are_terminated(vm, world, exe):
    mine = FakeProc(exe=exe, pid=1)
    foreign = FakeProc(exe=exe, parent_pid=os.getpid() + 1, pid=2)
    unrelated = FakeProc(name="explorer.exe", exe=exe, pid=3)
    reap(vm, world, exe, mine, foreign, unrelated)
    assert [p.terminated for p in (mine, foreign, unrelated)] == [True, False, False]
    assert ("wait_procs", [mine], 3) in world.psutil_calls


def test_rule047_nothing_to_reap_means_no_wait(vm, world, exe):
    reap(vm, world, exe, FakeProc(name="explorer.exe", exe=exe))
    assert [c[0] for c in world.psutil_calls] == ["process_iter"]
    assert world.log.messages("info") == []


def test_rule047_terminate_failure_is_logged_and_others_still_terminated(
    vm, world, exe
):
    first = FakeProc(exe=exe, pid=1)
    first.terminate_error = PermissionError("denied")
    second = FakeProc(exe=exe, pid=2)
    reap(vm, world, exe, first, second)
    assert second.terminated is True
    assert world.log.has(
        "debug", "Could not terminate an abandoned Dengjen GRPC helper"
    )
    assert world.log.messages("info") == [
        "Removed 2 abandoned Dengjen GRPC helper process(es)"
    ]


def test_rule047_survivor_is_reported_once_without_second_attempt(vm, world, exe):
    stubborn = FakeProc(exe=exe, pid=1)
    gone = FakeProc(exe=exe, pid=2)
    world.psutil_stubborn = [stubborn]
    reap(vm, world, exe, stubborn, gone)
    assert world.log.messages("info") == [
        "Removed 1 abandoned Dengjen GRPC helper process(es)"
    ]
    assert world.log.messages("warning") == [
        "Could not remove 1 abandoned Dengjen GRPC helper process(es)"
    ]


def test_rule047_all_survivors_log_only_a_warning(vm, world, exe):
    stubborn = FakeProc(exe=exe)
    world.psutil_stubborn = [stubborn]
    reap(vm, world, exe, stubborn)
    assert world.log.messages("info") == []
    assert world.log.messages("warning") == [
        "Could not remove 1 abandoned Dengjen GRPC helper process(es)"
    ]


def test_rule047_missing_psutil_is_logged_and_swallowed(vm, world, exe, monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)
    vm._reap_stale_grpc_servers(exe)
    assert world.log.has(
        "debug", "psutil unavailable; skipping abandoned-helper cleanup"
    )


def test_rule047_scan_failure_is_logged_and_swallowed(vm, world, exe):
    world.psutil_iter_error = RuntimeError("enumeration failed")
    vm._reap_stale_grpc_servers(exe)
    assert world.log.has(
        "exception", "Failed while checking for abandoned Dengjen GRPC helpers"
    )


def test_rule047_skipped_when_saved_engine_is_alive(vm, world, exe):
    world.globalVars.DENGJEN_GRPC_SERVER_PORT = 50001
    world.globalVars.GRPC_SERVER_PROCESS = FakeProcess({})
    world.globalVars.DENGJEN_GRPC_AUTH_TOKEN = "fake-token-SAVED"
    world.globalVars.DENGJEN_GRPC_TLS_CERT = b"fake-saved-certificate"
    vm._reap_if_needed(exe)
    assert world.psutil_calls == []
    assert world.globalVars.DENGJEN_GRPC_SERVER_PORT == 50001
    assert world.globalVars.DENGJEN_GRPC_AUTH_TOKEN == "fake-token-SAVED"


def test_rule047_without_live_saved_engine_state_is_cleared_then_scan_runs(
    vm, world, exe
):
    dead = FakeProcess({})
    dead.die(1)
    world.globalVars.DENGJEN_GRPC_SERVER_PORT = 50001
    world.globalVars.GRPC_SERVER_PROCESS = dead
    world.globalVars.DENGJEN_GRPC_AUTH_TOKEN = "fake-token-SAVED"
    world.globalVars.DENGJEN_GRPC_TLS_CERT = b"fake-saved-certificate"
    vm._reap_if_needed(exe)
    assert world.psutil_calls == [("process_iter", ["name", "exe"])]
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_SERVER_PORT")
    assert not hasattr(world.globalVars, "GRPC_SERVER_PROCESS")
    assert not hasattr(world.globalVars, "DENGJEN_GRPC_AUTH_TOKEN")
