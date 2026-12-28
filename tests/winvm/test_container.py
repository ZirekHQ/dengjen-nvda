import subprocess
import sys
from itertools import pairwise

import pytest

from scripts.winvm import container
from scripts.winvm.container import (
    Mode,
    kill,
    run_args,
    running_mode,
    start,
    stop_cleanly,
)
from scripts.winvm.manifest import WinvmError, load
from scripts.winvm.store import Store

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="winvm needs a Linux host"
)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


@pytest.fixture
def docker(monkeypatch):
    """Answer docker commands by their subcommand and record every call."""
    calls, answers = [], {}

    def run(argv, **_kwargs):
        calls.append(argv[1:])
        code, out, err = answers.get(argv[1], (0, "", ""))
        return subprocess.CompletedProcess(argv, code, out, err)

    monkeypatch.setattr(container.subprocess, "run", run)
    return calls, answers


def _values(args, flag):
    return [value for name, value in pairwise(args) if name == flag]


def _all_run_args(store):
    return [
        run_args(load(), store, mode, install)
        for mode in Mode
        for install in (False, True)
    ]


def test_only_the_viewer_is_published_and_only_on_loopback(store):
    for args in _all_run_args(store):
        assert _values(args, "-p") == ["127.0.0.1:8006:8006"]
        assert not {"-P", "--publish", "--network", "--net"} & set(args)


def test_no_extra_privileges_and_no_restart(store):
    for args in _all_run_args(store):
        assert _values(args, "--device") == ["/dev/kvm"]
        assert _values(args, "--restart") == ["no"]
        assert "NETWORK=user" in _values(args, "-e")
        assert not {"--privileged", "--cap-add"} & set(args)


def test_only_the_install_mounts_the_iso(store):
    iso = f"{store.iso / load().iso.name}:/custom.iso:ro"

    install = _values(run_args(load(), store, Mode.BUILD, install=True), "-v")
    check = _values(run_args(load(), store, Mode.BUILD, install=False), "-v")

    assert install == [
        f"{store.share}:/shared",
        f"{store.building}:/storage",
        iso,
        f"{store.cache / 'oem'}:/oem:ro",
    ]
    assert check == [f"{store.share}:/shared", f"{store.building}:/storage"]


@pytest.mark.parametrize("mode", [Mode.UP, Mode.TEST])
def test_base_is_mounted_read_only_for_runs(store, mode):
    mounts = _values(run_args(load(), store, mode, install=False), "-v")

    assert mounts == [
        f"{store.share}:/shared",
        f"{store.run}:/storage",
        f"{store.base}:/base:ro",
    ]


def test_mode_travels_as_a_label(store):
    labels = _values(run_args(load(), store, Mode.TEST, install=False), "--label")

    assert labels == ["dengjen-winvm=test-guest", "dengjen-winvm.mode=test"]


@pytest.mark.parametrize(
    ("output", "expected"), [("", None), ("up\n", Mode.UP), ("build\n", Mode.BUILD)]
)
def test_running_mode_reads_the_label(docker, output, expected):
    docker[1]["ps"] = (0, output, "")

    assert running_mode() is expected


def test_kill_removes_only_labelled_containers(docker):
    calls, answers = docker
    answers["ps"] = (0, "abc\ndef\n", "")

    kill()

    assert calls == [
        ["ps", "-aq", "-f", "label=dengjen-winvm=test-guest"],
        ["rm", "-f", "abc", "def"],
    ]


def test_kill_without_a_container_removes_nothing(docker):
    kill()

    assert [call[0] for call in docker[0]] == ["ps"]


def test_clean_stop_gives_windows_time_and_removes_the_container(docker):
    stop_cleanly()

    assert docker[0] == [
        ["stop", "-t", "150", "dengjen-winvm"],
        ["rm", "dengjen-winvm"],
    ]


def test_docker_failure_carries_its_reason(docker):
    docker[1]["run"] = (
        125,
        "",
        "Bind for 127.0.0.1:8006 failed: port is already allocated",
    )

    with pytest.raises(WinvmError, match="port is already allocated"):
        start(["docker", "run"])


def test_missing_docker_is_an_expected_failure(monkeypatch):
    def missing(*_args, **_kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(container.subprocess, "run", missing)

    with pytest.raises(WinvmError, match="docker"):
        running_mode()
