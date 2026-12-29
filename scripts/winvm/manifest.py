"""Tracked inputs of the disposable Windows guest."""

import hashlib
import tomllib
from dataclasses import dataclass
from datetime import date
from enum import Enum
from pathlib import Path

WINVM_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = WINVM_DIR / "winvm.toml"


class WinvmError(Exception):
    """An expected failure; its message is all the user needs to see."""


class Age(Enum):
    FRESH = "fresh"
    WARN = "warn"
    EXPIRED = "expired"


@dataclass(frozen=True)
class Download:
    name: str
    url: str
    sha256: str


@dataclass(frozen=True)
class Manifest:
    image: str
    iso: Download
    installers: tuple[Download, ...]
    provisioning_version: int
    ram_gb: int
    cpus: int
    disk_gb: int
    warn_day: int
    refuse_day: int


def load(path: Path = MANIFEST_PATH) -> Manifest:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return Manifest(
        image=data["image"],
        iso=Download(**data["iso"]),
        installers=tuple(Download(**item) for item in data["installers"]),
        provisioning_version=data["provisioning_version"],
        **data["resources"],
        **data["evaluation"],
    )


def fingerprint(root: Path = WINVM_DIR) -> str:
    """Identify the inputs of a base; a checkout's line endings do not matter."""
    guest = (path for path in (root / "guest").rglob("*") if path.is_file())
    digest = hashlib.sha256()
    for path in sorted(
        [root / "winvm.toml", *guest],
        key=lambda item: item.relative_to(root).as_posix(),
    ):
        content = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        digest.update(f"{path.relative_to(root).as_posix()} {content}\n".encode())
    return digest.hexdigest()


def age(installed: date, today: date, manifest: Manifest) -> Age:
    days = (today - installed).days
    if days >= manifest.refuse_day:
        return Age.EXPIRED
    return Age.WARN if days >= manifest.warn_day else Age.FRESH
