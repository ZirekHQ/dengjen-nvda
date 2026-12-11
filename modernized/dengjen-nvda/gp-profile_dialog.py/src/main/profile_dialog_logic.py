# Copyright (c) 2026 Musharraf Omer, Ali Ustek, and contributors
# This file is covered by the GNU General Public License.

"""wx-free decisions behind the application profile dialogs (RULE-039)."""

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from dengjen_neural_voices.domain import voice_metadata
from dengjen_neural_voices.voice_migration import STAGING_SUFFIX
from logHandler import log

_SETTINGS_THE_DIALOG_CANNOT_EDIT = ("variant", "speaker")


def normalize_app_name(text: str) -> str:
    return text.strip().lower()


def is_reserved_app_name(name: str) -> bool:
    """Report whether the profile store ignores `name`."""
    return name.startswith("__")


def parse_percent(text: str) -> int | None:
    """Return `text` as a number limited to 0-100, or None when it is not a number."""
    try:
        value = int(text.strip())
    except ValueError:
        return None
    return max(0, min(100, value))


def is_percent_text(text: str) -> bool:
    """Report whether `text` is empty, which clears the setting, or an integer."""
    return not text.strip() or parse_percent(text) is not None


def field_text(value: Any) -> str:
    return "" if value is None else str(value)


def voice_choices(installed: Sequence[str], saved: str) -> list[str]:
    """Return the empty choice, the installed ids and, when it is missing, `saved`."""
    choices = ["", *installed]
    return choices if saved in choices else [*choices, saved]


def _is_voice_folder(folder: Path) -> bool:
    if not folder.is_dir() or folder.name.endswith(STAGING_SUFFIX):
        return False
    try:
        voice_metadata.read(folder)
    except ValueError:
        return False
    except OSError:
        # An unreadable folder stays listed so the editor can still open.
        log.exception(f"Cannot check voice folder {folder}")
    return True


def installed_voice_ids(directories: Iterable[str]) -> list[str]:
    """Return sorted standard voice ids (`+RT` removed) for folders the synth driver loads.

    Never writes to a voice folder.
    """
    return sorted(
        {
            folder.name.replace("+RT", "")
            for root in map(Path, directories)
            if root.is_dir()
            for folder in root.iterdir()
            if _is_voice_folder(folder)
        }
    )


def settings_to_carry_over(profile: Mapping[str, Any]) -> dict[str, Any]:
    """Return the settings a renamed profile keeps from its old name."""
    return {
        key: profile[key]
        for key in _SETTINGS_THE_DIALOG_CANNOT_EDIT
        if profile.get(key)
    }
