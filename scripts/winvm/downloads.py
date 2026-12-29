"""Verified download cache for the Windows image, installers and wheels."""

import hashlib
import re
import shutil
import subprocess
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from scripts.winvm.manifest import Download, WinvmError
from scripts.winvm.store import reset_dir

TIMEOUT_S = 60
PIP_DOWNLOAD = [
    *("uv", "run", "--no-project", "--python", "3.13", "--with", "pip"),
    *("python", "-m", "pip", "download", "--quiet", "--require-hashes", "--no-deps"),
    *("--only-binary", ":all:", "--platform", "win_amd64", "--python-version", "3.13"),
    *("--implementation", "cp", "--abi", "cp313", "--abi", "abi3", "--abi", "none"),
]


def fetch(download: Download, dest: Path) -> Path:
    """Return the verified file, downloading it only when the cached one is missing or changed."""
    final = dest / download.name
    if final.is_file() and _sha256(final) == download.sha256:
        return final
    dest.mkdir(parents=True, exist_ok=True)
    part = dest / f"{download.name}.part"
    try:
        _transfer(download, part)
        part.replace(final)
    finally:
        part.unlink(missing_ok=True)
    return final


def _transfer(download: Download, part: Path) -> None:
    try:
        with (
            urllib.request.urlopen(download.url, timeout=TIMEOUT_S) as source,
            part.open("wb") as target,
        ):
            shutil.copyfileobj(source, target, 1024 * 1024)
    except OSError as error:
        raise WinvmError(f"cannot download {download.name}: {error}") from error
    found = _sha256(part)
    if found != download.sha256:
        raise WinvmError(
            f"{download.name} has SHA-256 {found}, expected {download.sha256}"
        )


def fetch_wheels(lock: Path, dest: Path) -> None:
    """Fill `dest` with every wheel of the lock; a complete cache needs no network."""
    if _has_every_wheel(lock, dest):
        return
    with _replaced_on_success(dest):
        argv = [*PIP_DOWNLOAD, "-r", str(lock), "-d", str(dest)]
        result = subprocess.run(argv, capture_output=True, text=True, check=False)
        if result.returncode:
            raise WinvmError(
                f"cannot download the guest packages: {result.stderr.strip()}"
            )


@contextmanager
def _replaced_on_success(directory: Path) -> Iterator[None]:
    """Give the body an empty `directory`; bring the old content back if the body fails."""
    old = directory.with_name(f"{directory.name}.old")
    reset_dir(old)
    if directory.exists():
        directory.replace(old)
    directory.mkdir(parents=True)
    try:
        yield
    except BaseException:
        shutil.rmtree(directory)
        old.replace(directory)
        raise
    shutil.rmtree(old)


def _has_every_wheel(lock: Path, dest: Path) -> bool:
    if not dest.is_dir():
        return False
    present = {_sha256(path) for path in dest.iterdir()}
    packages = re.split(
        r"^(?=[A-Za-z0-9])", lock.read_text(encoding="utf-8"), flags=re.MULTILINE
    )
    hashes = [
        set(re.findall(r"--hash=sha256:([0-9a-f]{64})", package))
        for package in packages
    ]
    return all(allowed & present for allowed in hashes if allowed)


def _sha256(path: Path) -> str:
    with path.open("rb") as content:
        return hashlib.file_digest(content, "sha256").hexdigest()
