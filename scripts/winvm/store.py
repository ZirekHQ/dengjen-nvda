"""Directories and disks of the disposable Windows guest."""

import json
import os
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from scripts.winvm.manifest import WinvmError

DISK = "data.qcow2"
BOOT_MARKER = "windows.boot"
BASE_INFO = "winvm-base.json"
NOT_COPIED = {DISK, "setup.img"}


@dataclass(frozen=True)
class Store:
    root: Path

    @property
    def iso(self) -> Path:
        return self.root / "iso"

    @property
    def building(self) -> Path:
        return self.root / "building"

    @property
    def base(self) -> Path:
        return self.root / "base"

    @property
    def old_base(self) -> Path:
        return self.root / "base.old"

    @property
    def run(self) -> Path:
        return self.root / "run"

    @property
    def share(self) -> Path:
        return self.root / "share"

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def lock(self) -> Path:
        return self.root / "lock"


@dataclass(frozen=True)
class BaseInfo:
    fingerprint: str
    installed: date


@contextmanager
def session_lock(store: Store) -> Iterator[None]:
    """Hold the guest for this process; the kernel frees the lock if the process dies."""
    import fcntl

    store.root.mkdir(parents=True, exist_ok=True)
    with store.lock.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise WinvmError("another session is using the guest") from error
        yield


def read_base(store: Store) -> BaseInfo | None:
    path = store.base / BASE_INFO
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return BaseInfo(data["fingerprint"], date.fromisoformat(data["installed"]))
    except (ValueError, KeyError, TypeError) as error:
        raise WinvmError(f"{BASE_INFO} is damaged; run `rebuild`") from error


def promote(store: Store, info: BaseInfo) -> None:
    """Turn the finished build into the base; `recover` completes an interrupted swap."""
    if not (store.building / BOOT_MARKER).is_file():
        raise WinvmError(
            f"the base is not finished: {BOOT_MARKER} is missing after the shutdown"
        )
    record = {"fingerprint": info.fingerprint, "installed": info.installed.isoformat()}
    (store.building / BASE_INFO).write_text(json.dumps(record), encoding="utf-8")
    os.chmod(store.building / DISK, 0o444)
    if store.base.exists():
        store.base.rename(store.old_base)
    store.building.rename(store.base)
    _remove(store.old_base)


def recover(store: Store) -> None:
    if not store.old_base.exists():
        return
    if store.base.exists():
        _remove(store.old_base)
    else:
        store.old_base.rename(store.base)


def prepare_run(store: Store) -> None:
    """Create a throwaway disk on top of the base, with the base's machine state."""
    reset_dir(store.run)
    for path in store.base.iterdir():
        if path.is_file() and path.name not in NOT_COPIED:
            shutil.copy(path, store.run)
    argv = [
        "qemu-img",
        "create",
        "-q",
        "-f",
        "qcow2",
        "-F",
        "qcow2",
        "-b",
        f"../base/{DISK}",
        DISK,
    ]
    result = subprocess.run(
        argv, cwd=store.run, capture_output=True, text=True, check=False
    )
    if result.returncode:
        raise WinvmError(f"cannot create the throwaway disk: {result.stderr.strip()}")


def reset_dir(path: Path) -> None:
    _remove(path)
    path.mkdir(parents=True)


def delete_run(store: Store) -> None:
    _remove(store.run)


def delete_base(store: Store) -> None:
    for path in (store.building, store.base, store.old_base):
        _remove(path)


def delete_building(store: Store) -> None:
    _remove(store.building)


def delete_share(store: Store) -> None:
    _remove(store.share)


def delete_iso(store: Store) -> None:
    _remove(store.iso)


def _remove(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
