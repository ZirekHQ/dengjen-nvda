"""Checks that the host can run the guest now."""

import os
import re
import shutil
import sys
from pathlib import Path

from scripts.winvm.container import Mode, engine_version
from scripts.winvm.manifest import WinvmError
from scripts.winvm.store import Store

GIB = 2**30
PROC = Path("/proc")
KVM = Path("/dev/kvm")
BUILD_DISK_GIB = 40
RUN_DISK_GIB = 10
MEMORY_GIB = 6
# Before 28.0, the local network reaches loopback ports; 28.2.0 to 28.3.2 have CVE-2025-54388.
DOCKER_VERSION = (28, 3, 3)
TOOLS = ("docker", "git", "qemu-img", "uv")


def check_host(store: Store, mode: Mode) -> None:
    missing = [tool for tool in TOOLS if shutil.which(tool) is None]
    if missing:
        raise WinvmError(f"install {', '.join(missing)} on this host first")
    _require_safe_docker()
    if not os.access(KVM, os.R_OK | os.W_OK):
        raise WinvmError(f"this account cannot use {KVM}")
    needed = BUILD_DISK_GIB if mode is Mode.BUILD else RUN_DISK_GIB
    _require("disk space", shutil.disk_usage(store.root).free, needed)
    _require("memory", _available_memory(), MEMORY_GIB)
    if _vmware_guest_runs():
        raise WinvmError("a VMware guest is running; stop it first")


def check_cpu_pressure(limit: float = 10.0) -> None:
    """Refuse a latency run on a busy host, where it would measure the host."""
    pressure = _cpu_pressure()
    if pressure is None:
        print(
            "winvm: warning: cannot read the host's CPU load; latency results may be wrong",
            file=sys.stderr,
            flush=True,
        )
    elif pressure > limit:
        raise WinvmError(
            f"host CPU pressure is {pressure:.2f}%, above {limit}%; stop other jobs first"
        )


def _cpu_pressure() -> float | None:
    try:
        text = (PROC / "pressure" / "cpu").read_text()
    except OSError:
        return None
    found = re.search(r"^some .*?avg60=([\d.]+)", text, re.MULTILINE)
    return float(found[1]) if found else None


def _require_safe_docker() -> None:
    """Refuse an engine that lets the local network reach ports published on loopback."""
    version = engine_version()
    if version is None or version < DOCKER_VERSION:
        needed = ".".join(map(str, DOCKER_VERSION))
        raise WinvmError(
            f"Docker Engine {needed} or newer is needed; an older one can show the guest to the local network"
        )


def _require(what: str, free_bytes: int, needed_gib: int) -> None:
    if free_bytes < needed_gib * GIB:
        raise WinvmError(
            f"not enough {what}: {free_bytes / GIB:.1f} GiB free, {needed_gib} GiB needed"
        )


def _available_memory() -> int:
    found = re.search(
        r"^MemAvailable:\s+(\d+) kB", (PROC / "meminfo").read_text(), re.MULTILINE
    )
    return int(found[1]) * 1024 if found else 0


def _vmware_guest_runs() -> bool:
    return any(
        _process_name(path).startswith("vmware-vmx")
        for path in PROC.glob("[0-9]*/comm")
    )


def _process_name(path: Path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ""
