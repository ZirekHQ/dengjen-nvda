"""Staged, all-or-nothing install of the Kokoro voice folder."""

import json
import shutil
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dengjen_neural_voices.domain import voice_metadata
from logHandler import log

INSTALLED_MARKER_FILE = "config.json"
_STAGING_PREFIX = ".kokoro-install-"
_BACKUP_NAME = ".kokoro-previous"


@dataclass(frozen=True)
class VoiceContents:
    """What a voice folder holds. `file_names` are copied from `sources` in order."""

    sources: Mapping[str, Path]
    file_names: tuple[str, ...]
    metadata: voice_metadata.VoiceMetadata
    config: Mapping[str, object]


def replace_voice(install_dir: Path, contents: VoiceContents) -> None:
    """Make `install_dir` hold `contents`, keeping the previous voice on failure.

    The staging and backup folders sit outside the voices folder, so voice listing
    never sees them, but on the same filesystem, so each swap is a rename.
    """
    install_dir.parent.mkdir(parents=True, exist_ok=True)
    work_root = install_dir.parent.parent
    backup_dir = work_root / _BACKUP_NAME
    _recover_interrupted_install(install_dir, backup_dir)
    staged_dir = work_root / f"{_STAGING_PREFIX}{uuid.uuid4().hex}"
    try:
        _stage(staged_dir, contents)
        _swap_in(staged_dir, install_dir, backup_dir)
    finally:
        _discard(staged_dir)
    _discard(backup_dir)


def _recover_interrupted_install(install_dir: Path, backup_dir: Path) -> None:
    """Restore a stranded backup, then remove what earlier attempts left behind."""
    if backup_dir.exists() and not install_dir.exists():
        backup_dir.rename(install_dir)
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    for leftover in backup_dir.parent.glob(f"{_STAGING_PREFIX}*"):
        _discard(leftover)


def _stage(staged_dir: Path, contents: VoiceContents) -> None:
    staged_dir.mkdir(parents=True)
    for folder in {(staged_dir / name).parent for name in contents.file_names}:
        folder.mkdir(exist_ok=True)
    for name in contents.file_names:
        shutil.copy(contents.sources[name], staged_dir / name)
    voice_metadata.write(staged_dir, contents.metadata)
    _mark_installed(staged_dir, contents.config)


def _mark_installed(voice_dir: Path, config: Mapping[str, object]) -> None:
    (voice_dir / INSTALLED_MARKER_FILE).write_text(json.dumps(config), encoding="utf-8")


def _swap_in(staged_dir: Path, install_dir: Path, backup_dir: Path) -> None:
    """Move `staged_dir` to `install_dir`, restoring the previous one on failure.

    A previous voice that cannot be restored stays in `backup_dir`.
    """
    has_previous = install_dir.exists()
    if has_previous:
        install_dir.rename(backup_dir)
    try:
        staged_dir.rename(install_dir)
    except OSError:
        if has_previous:
            backup_dir.rename(install_dir)
        raise


def _discard(path: Path) -> None:
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        return
    except OSError:
        log.warning(f"Could not remove {path}", exc_info=True)
