"""Carrying downloaded voices across the 4.0.0 rename.

While Sonata is still installed its folder is left alone and voices are copied
on request; once it is gone they are moved.

Imports nothing from this package: installTasks.py loads it by file path.
"""

import contextlib
import os
import shutil
import stat

import addonHandler
import globalVars
from logHandler import log

__all__ = [
    "OLD_ADDON_NAME",
    "STAGING_SUFFIX",
    "copy_voices_from_old_dir",
    "importable_voice_keys",
    "is_old_addon_installed",
    "migrate_voices_directory",
    "old_voices_dir",
]

OLD_ADDON_NAME = "sonata_neural_voices"
STAGING_SUFFIX = ".importing"
OLD_VOICES_DIR_NAME = "sonata"
VOICES_DIR_NAME = "dengjen"
_PIPER_SUBPATH = ("voices", "piper")


def _config_dir(config_path, name):
    if config_path is None:
        config_path = globalVars.appArgs.configPath
    return os.path.join(config_path, name)


def _piper_dir(config_path, name):
    return os.path.join(_config_dir(config_path, name), *_PIPER_SUBPATH)


def old_voices_dir(config_path=None):
    """Return the pre-4.0.0 data folder."""
    return _config_dir(config_path, OLD_VOICES_DIR_NAME)


def is_old_addon_installed(addons=None):
    """Return whether Sonata is installed and not pending removal."""
    if addons is None:
        addons = addonHandler.getAvailableAddons()
    return any(
        getattr(addon, "name", None) == OLD_ADDON_NAME
        and not getattr(addon, "isPendingRemove", False)
        for addon in addons
    )


# RULE-071
def importable_voice_keys(config_path=None):
    """Return, sorted, the old Piper voices that have no folder in the new location.

    Unfinished imports are not voices.
    """
    old_voices = _piper_dir(config_path, OLD_VOICES_DIR_NAME)
    if not os.path.isdir(old_voices):
        return []
    new_voices = _piper_dir(config_path, VOICES_DIR_NAME)
    return sorted(
        key
        for key in os.listdir(old_voices)
        if not key.endswith(STAGING_SUFFIX)
        and os.path.isdir(os.path.join(old_voices, key))
        and not os.path.isdir(os.path.join(new_voices, key))
    )


def _discard(folder):
    """Remove `folder` as far as possible, including read-only content."""
    # Windows refuses to delete read-only files, and copytree preserves the flag.
    for root, _, files in os.walk(folder):
        for path in (root, *(os.path.join(root, name) for name in files)):
            with contextlib.suppress(OSError):
                os.chmod(path, os.stat(path).st_mode | stat.S_IWRITE)
    shutil.rmtree(folder, ignore_errors=True)


def _copy_atomically(source, destination):
    staging = f"{destination}{STAGING_SUFFIX}"
    _discard(staging)
    try:
        shutil.copytree(source, staging)
        os.rename(staging, destination)
    except OSError:
        _discard(staging)
        raise


# RULE-071
def copy_voices_from_old_dir(config_path=None):
    """Copy the importable voices, keeping the originals, and return their keys.

    Raises OSError at the first voice that fails; voices copied before it stay.
    """
    old_voices = _piper_dir(config_path, OLD_VOICES_DIR_NAME)
    new_voices = _piper_dir(config_path, VOICES_DIR_NAME)
    keys = importable_voice_keys(config_path)
    for key in keys:
        _copy_atomically(os.path.join(old_voices, key), os.path.join(new_voices, key))
    if keys:
        log.info(f"Copied {len(keys)} voice(s) from {old_voices}")
    return keys


def _move_missing(source, target, merge_levels):
    """Move what `target` lacks, merging `merge_levels` deep; drop an emptied `source`."""
    os.makedirs(target, exist_ok=True)
    for name in os.listdir(source):
        source_path = os.path.join(source, name)
        target_path = os.path.join(target, name)
        if os.path.isdir(source_path) and os.path.isdir(target_path):
            if merge_levels:
                _move_missing(source_path, target_path, merge_levels - 1)
        elif not os.path.lexists(target_path):
            os.rename(source_path, target_path)
    with contextlib.suppress(OSError):
        os.rmdir(source)


# RULE-070
def migrate_voices_directory(config_path=None, addons=None):
    """Move the old data folder into the new one, never overwriting.

    Return True only when the old folder is gone. A failed move is logged, so the
    caller can retry later.
    """
    old_dir = old_voices_dir(config_path)
    if not os.path.isdir(old_dir):
        return False
    if is_old_addon_installed(addons):
        log.debug(f"Skipping voices migration: {OLD_ADDON_NAME} is still installed")
        return False

    new_dir = _config_dir(config_path, VOICES_DIR_NAME)
    try:
        # Voice folders sit below the Piper subpath and are never merged.
        _move_missing(old_dir, new_dir, merge_levels=len(_PIPER_SUBPATH))
    except OSError:
        log.exception(f"Could not migrate voices from {old_dir} to {new_dir}")
        return False
    if os.path.isdir(old_dir):
        log.debug(f"Voices in {old_dir} already exist in {new_dir}; left in place")
        return False
    log.info(f"Migrated voices from {old_dir} to {new_dir}")
    return True
