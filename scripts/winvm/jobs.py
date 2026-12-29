"""Hand jobs to the guest through the share and read back its untrusted results."""

import os
import re
import secrets
import shutil
import stat
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from scripts.winvm.manifest import WinvmError
from scripts.winvm.store import Store

POLL_S = 1.0
EXIT_LIMIT = 32
LOG_LIMIT = 100 * 1024 * 1024


def clear_share(store: Store) -> None:
    """Empty the share but keep the directory, because a running guest has it mounted."""
    store.share.mkdir(parents=True, exist_ok=True)
    for path in store.share.iterdir():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()


def submit(store: Store, script: str, files: Sequence[Path] = ()) -> str:
    """Write the job that the next guest start runs; Windows' file-share cache hides it from a running guest."""
    clear_share(store)
    for path in files:
        shutil.copy(path, store.share)
    (store.share / "job.cmd").write_bytes(script.replace("\n", "\r\n").encode())
    job_id = secrets.token_hex(8)
    pending = store.share / "job.id.tmp"
    pending.write_text(job_id)
    pending.rename(store.share / "job.id")
    return job_id


def wait(store: Store, job_id: str, timeout_s: float, alive: Callable[[], bool]) -> int:
    path = store.share / f"exit.{job_id}"
    wait_for(path, timeout_s, alive)
    content = read_result(path, EXIT_LIMIT).strip()
    if not re.fullmatch(rb"-?\d+", content):
        raise WinvmError(f"the guest's exit file is not a number: {content!r}")
    return int(content)


def wait_for(path: Path, timeout_s: float, alive: Callable[[], bool]) -> None:
    """Return when the guest created `path`; raise when it stops or runs out of time first."""
    deadline = time.monotonic() + timeout_s
    while not os.path.lexists(path):
        running = alive()
        if os.path.lexists(path):
            return
        if not running:
            raise WinvmError("the guest stopped before it finished the job")
        if time.monotonic() > deadline:
            raise WinvmError(
                f"the guest did not finish the job in time ({timeout_s:.0f} s)"
            )
        time.sleep(min(POLL_S, timeout_s))


def read_result(path: Path, limit: int) -> bytes:
    """Read a regular file of at most `limit` bytes; the guest may have put anything there."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise WinvmError(
            f"cannot read the guest's {path.name}: {error.strerror}"
        ) from error
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise WinvmError(f"the guest's {path.name} is not a regular file")
        with os.fdopen(handle, "rb", closefd=False) as source:
            content = source.read(limit + 1)
    finally:
        os.close(handle)
    if len(content) > limit:
        raise WinvmError(f"the guest's {path.name} is larger than {limit} bytes")
    return content


def copy_log(store: Store, job_id: str, dest: Path) -> None:
    dest.write_bytes(read_result(store.share / f"job.{job_id}.log", LOG_LIMIT))
