"""Finds the folders that links in the voice directory lead to."""

from __future__ import annotations

import os

from logHandler import log

VOICE_ROOTS_ENVIRONMENT_VARIABLE = "DENGJEN_GRPC_VOICE_ROOTS"
# voices/<engine>/<voice>/<file>
_DEPTH = 3


def _resolved_entries(folder, depth):
    if depth == 0:
        return
    try:
        with os.scandir(folder) as entries:
            paths = [entry.path for entry in entries]
    except OSError:
        log.warning(f"Could not look for linked voices in {folder}", exc_info=True)
        return
    for path in paths:
        target = os.path.realpath(path)
        yield target
        if os.path.isdir(target):
            yield from _resolved_entries(target, depth - 1)


def _root_of(target):
    """A linked config needs its folder as a root; the helper never follows a linked model."""
    if os.path.isdir(target):
        return target
    if target.endswith(".json") and os.path.isfile(target):
        return os.path.dirname(target)
    return None


def _prefix(folder):
    return os.path.join(os.path.normcase(folder), "")


def _outermost(folders):
    """Drop each folder inside another one; a prefix sorts right before what it contains."""
    kept = []
    for folder in sorted(folders, key=_prefix):
        if not kept or not _prefix(folder).startswith(_prefix(kept[-1])):
            kept.append(folder)
    return kept


def _can_be_listed(folder):
    """A path holding the list separator would split into entries that stop the helper."""
    if os.pathsep not in folder:
        return True
    log.warning(
        f"Linked voices in {folder} cannot be loaded: "
        f"its path must not contain {os.pathsep!r}."
    )
    return False


def voice_roots_environment(voices_dir):
    """Return the environment entry for linked voices; empty when no link leaves `voices_dir`."""
    home = os.path.realpath(voices_dir)
    if not os.path.isdir(home):
        return {}
    roots = {_root_of(target) for target in _resolved_entries(home, _DEPTH)}
    outside = {
        root for root in roots if root and not _prefix(root).startswith(_prefix(home))
    }
    linked = [root for root in _outermost(outside) if _can_be_listed(root)]
    if not linked or not _can_be_listed(voices_dir):
        return {}
    return {VOICE_ROOTS_ENVIRONMENT_VARIABLE: os.pathsep.join([voices_dir, *linked])}
