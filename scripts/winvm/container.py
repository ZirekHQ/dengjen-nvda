"""Docker container that runs the disposable Windows guest."""

import re
import subprocess
import time
from enum import StrEnum

from scripts.winvm.manifest import Manifest, WinvmError
from scripts.winvm.store import Store

NAME = "dengjen-winvm"
LABEL = "dengjen-winvm=test-guest"
MODE_LABEL = "dengjen-winvm.mode"
POLL_S = 1.0
ANSWER_S = 120
# The first start also downloads the container image.
START_S = 1800


class Mode(StrEnum):
    UP = "up"
    TEST = "test"
    BUILD = "build"


def run_args(
    manifest: Manifest, store: Store, mode: Mode, install: bool, cpu: str = ""
) -> list[str]:
    settings = {
        "NETWORK": "user",
        "VERSION": "11l",
        "RAM_SIZE": f"{manifest.ram_gb}G",
        "CPU_CORES": manifest.cpus,
        "DISK_SIZE": f"{manifest.disk_gb}G",
        "DISK_FMT": "qcow2",
    }
    if cpu:
        settings["CPU_MODEL"] = cpu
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
    args += ["--restart", "no", "--device", "/dev/kvm"]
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
    _run(args, START_S)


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


def engine_version() -> tuple[int, ...] | None:
    version = _run(["docker", "version", "-f", "{{.Server.Version}}"])
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    return tuple(map(int, found.groups())) if found else None


def kill() -> None:
    containers = _run(["docker", "ps", "-aq", "-f", f"label={LABEL}"]).split()
    if containers:
        _run(["docker", "rm", "-f", *containers])


def await_power_off(timeout_s: float) -> None:
    """Wait until Windows shut itself down, which a forced stop cannot imitate."""
    deadline = time.monotonic() + timeout_s
    state, code = _state()
    while state == "running":
        if time.monotonic() > deadline:
            raise WinvmError(f"the guest did not power off within {timeout_s:.0f} s")
        time.sleep(min(POLL_S, timeout_s))
        state, code = _state()
    if code != "0":
        raise WinvmError(
            f"the guest did not shut down cleanly (container {state} with code {code})"
        )
    _run(["docker", "rm", NAME])


def _state() -> list[str]:
    return _run(
        ["docker", "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", NAME]
    ).split()


def _run(argv: list[str], timeout_s: float = ANSWER_S) -> str:
    try:
        # In its own session, docker does not get the Ctrl-C that stops this tool.
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_s,
            start_new_session=True,
        )
    except OSError as error:
        raise WinvmError(f"cannot start docker: {error}") from error
    except subprocess.TimeoutExpired as error:
        raise WinvmError(
            f"docker {argv[1]} did not answer within {timeout_s:.0f} s"
        ) from error
    if result.returncode:
        raise WinvmError(f"docker {argv[1]} failed: {result.stderr.strip()}")
    return result.stdout
