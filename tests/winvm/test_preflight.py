import sys
from types import SimpleNamespace

import pytest

from scripts.winvm import preflight
from scripts.winvm.container import Mode
from scripts.winvm.manifest import WinvmError
from scripts.winvm.preflight import check_cpu_pressure, check_host
from scripts.winvm.store import Store

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="winvm needs a Linux host"
)

GIB = 2**30


@pytest.fixture
def host(tmp_path, monkeypatch):
    """A host with enough of everything; tests take one thing away."""
    proc = tmp_path / "proc"
    (proc / "100").mkdir(parents=True)
    (proc / "100" / "comm").write_text("bash\n")
    (proc / "meminfo").write_text(
        f"MemTotal: 1 kB\nMemAvailable:   {8 * GIB // 1024} kB\n"
    )
    kvm = tmp_path / "kvm"
    kvm.touch()
    state = SimpleNamespace(
        proc=proc,
        kvm=kvm,
        free=100 * GIB,
        store=Store(tmp_path),
        missing=None,
        engine=(29, 0, 0),
    )
    monkeypatch.setattr(
        preflight, "engine_version", lambda: state.engine, raising=False
    )
    monkeypatch.setattr(
        preflight.shutil,
        "which",
        lambda tool: None if tool == state.missing else f"/usr/bin/{tool}",
    )
    monkeypatch.setattr(preflight, "PROC", proc)
    monkeypatch.setattr(preflight, "KVM", kvm)
    monkeypatch.setattr(
        preflight.shutil, "disk_usage", lambda _path: SimpleNamespace(free=state.free)
    )
    return state


@pytest.mark.parametrize("mode", list(Mode))
def test_a_free_host_is_accepted(host, mode):
    check_host(host.store, mode)


@pytest.mark.parametrize(
    ("mode", "free", "refused"),
    [
        (Mode.BUILD, 39, True),
        (Mode.BUILD, 41, False),
        (Mode.TEST, 9, True),
        (Mode.UP, 11, False),
    ],
)
def test_disk_limit_depends_on_the_mode(host, mode, free, refused):
    host.free = free * GIB

    if refused:
        with pytest.raises(WinvmError, match="disk"):
            check_host(host.store, mode)
    else:
        check_host(host.store, mode)


def test_low_memory_is_refused(host):
    (host.proc / "meminfo").write_text(f"MemAvailable: {5 * GIB // 1024} kB\n")

    with pytest.raises(WinvmError, match="memory"):
        check_host(host.store, Mode.TEST)


def test_a_running_vmware_guest_is_refused(host):
    (host.proc / "200").mkdir()
    (host.proc / "200" / "comm").write_text("vmware-vmx\n")

    with pytest.raises(WinvmError, match="VMware"):
        check_host(host.store, Mode.UP)


@pytest.mark.parametrize("tool", ["docker", "git", "qemu-img", "uv"])
def test_missing_host_tool_is_refused_before_the_build(host, tool):
    host.missing = tool

    with pytest.raises(WinvmError, match=tool):
        check_host(host.store, Mode.BUILD)


@pytest.mark.parametrize(
    ("version", "refused"),
    [
        ((27, 5, 1), True),
        (None, True),
        ((28, 3, 2), True),
        ((28, 3, 3), False),
        ((29, 0, 0), False),
    ],
)
def test_docker_that_exposes_loopback_ports_is_refused(host, version, refused):
    host.engine = version

    if refused:
        with pytest.raises(WinvmError, match=r"Docker Engine 28\.3\.3"):
            check_host(host.store, Mode.TEST)
    else:
        check_host(host.store, Mode.TEST)


def test_missing_kvm_is_refused(host):
    host.kvm.unlink()

    with pytest.raises(WinvmError, match="kvm"):
        check_host(host.store, Mode.UP)


@pytest.mark.parametrize(("avg60", "refused"), [("10.00", False), ("27.81", True)])
def test_cpu_pressure_above_the_limit_is_refused(host, avg60, refused):
    (host.proc / "pressure").mkdir()
    (host.proc / "pressure" / "cpu").write_text(
        f"some avg10=1.00 avg60={avg60} avg300=2.00 total=1\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n"
    )

    if refused:
        with pytest.raises(WinvmError, match=r"27\.81"):
            check_cpu_pressure()
    else:
        check_cpu_pressure()


def test_host_without_pressure_data_passes(host):
    check_cpu_pressure()


@pytest.mark.parametrize("content", [None, "unknown format\n"])
def test_skipped_pressure_check_is_announced(host, capsys, content):
    if content:
        (host.proc / "pressure").mkdir()
        (host.proc / "pressure" / "cpu").write_text(content)

    check_cpu_pressure()

    assert "winvm: warning: cannot read the host's CPU load" in capsys.readouterr().err
