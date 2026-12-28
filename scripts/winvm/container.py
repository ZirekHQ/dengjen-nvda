"""Docker container that runs the disposable Windows guest."""

import subprocess
from enum import StrEnum

from scripts.winvm.manifest import Manifest, WinvmError
from scripts.winvm.store import Store

NAME = "dengjen-winvm"
LABEL = "dengjen-winvm=test-guest"
MODE_LABEL = "dengjen-winvm.mode"
SHUTDOWN_S = 150


class Mode(StrEnum):
    UP = "up"
    TEST = "test"
    BUILD = "build"


def run_args(manifest: Manifest, store: Store, mode: Mode, install: bool) -> list[str]:
    settings = {
        "NETWORK": "user",
        "VERSION": "11l",
        "RAM_SIZE": f"{manifest.ram_gb}G",
        "CPU_CORES": manifest.cpus,
        "DISK_SIZE": f"{manifest.disk_gb}G",
        "DISK_FMT": "qcow2",
    }
    args = [
        "docker",
        "run",
        "-d",
        "--name",
        NAME,
        "--label",
        LABEL,
        "--label",
        f"{MODE_LABEL}={mode}",
    ]
    args += [
        "--restart",
        "no",
        "--device",
        "/dev/kvm",
        "--stop-timeout",
        str(SHUTDOWN_S),
    ]
    args += ["-p", "127.0.0.1:8006:8006"]
    for name, value in settings.items():
        args += ["-e", f"{name}={value}"]
    for mount in _mounts(manifest, store, mode, install):
        args += ["-v", mount]
    return [*args, manifest.image]


def _mounts(manifest: Manifest, store: Store, mode: Mode, install: bool) -> list[str]:
    share = f"{store.share}:/shared"
    if mode is not Mode.BUILD:
        return [share, f"{store.run}:/storage", f"{store.base}:/base:ro"]
    building = [share, f"{store.building}:/storage"]
    if not install:
        return building
    return [
        *building,
        f"{store.iso / manifest.iso.name}:/custom.iso:ro",
        f"{store.cache / 'oem'}:/oem:ro",
    ]


def start(args: list[str]) -> None:
    _run(args)


def running_mode() -> Mode | None:
    output = _run(
        [
            "docker",
            "ps",
            "-f",
            f"label={LABEL}",
            "--format",
            f'{{{{.Label "{MODE_LABEL}"}}}}',
        ]
    )
    return Mode(output.split()[0]) if output.strip() else None


def is_running() -> bool:
    return running_mode() is not None


def kill() -> None:
    containers = _run(["docker", "ps", "-aq", "-f", f"label={LABEL}"]).split()
    if containers:
        _run(["docker", "rm", "-f", *containers])


def stop_cleanly() -> None:
    _run(["docker", "stop", "-t", str(SHUTDOWN_S), NAME])
    _run(["docker", "rm", NAME])


def _run(argv: list[str]) -> str:
    try:
        result = subprocess.run(argv, capture_output=True, text=True, check=False)
    except OSError as error:
        raise WinvmError(f"cannot start docker: {error}") from error
    if result.returncode:
        raise WinvmError(f"docker {argv[1]} failed: {result.stderr.strip()}")
    return result.stdout
