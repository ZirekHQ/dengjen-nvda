# Copyright (c) 2026 Musharraf Omer, Ali Ustek, and contributors
# This file is covered by the GNU General Public License.

"""Application-specific voice profiles for Dengjen Neural Voices."""

from collections.abc import Mapping
from typing import Any

from logHandler import log

from ..ports.profile_store import ProfileStore

_NUMERIC_SETTINGS = ("rate", "volume", "pitch")


def _is_app_name(name: str) -> bool:
    return bool(name) and not name.startswith("__")


def _settings(stored: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in stored.items()
        if value is not None and not key.startswith("__")
    }


def _is_unavailable(voice: str, synth: Any) -> bool:
    available = getattr(synth, "availableVoices", None)
    return available is not None and voice not in available


def _apply_names(profile: Mapping[str, Any], synth: Any) -> None:
    voice = profile.get("voice")
    if voice and synth.voice != voice:
        if _is_unavailable(voice, synth):
            log.debug(f"Dengjen: app profile voice {voice!r} is not installed")
        else:
            synth.voice = voice
    for setting in ("variant", "speaker"):
        if value := profile.get(setting):
            setattr(synth, setting, value)


def _apply_numbers(profile: Mapping[str, Any], synth: Any) -> None:
    for setting in _NUMERIC_SETTINGS:
        value = profile.get(setting)
        if value is None:
            continue
        try:
            number = max(0, min(100, int(value)))
        except (ValueError, TypeError):
            log.debug(
                f"Dengjen: invalid {setting} in app profile: %r", value, exc_info=True
            )
            continue
        setattr(synth, setting, number)


class AppProfileManager:
    """Reads, writes and applies per-application voice settings."""

    def __init__(self, store: ProfileStore):
        self._store = store

    def get_profile(self, exe_name: str) -> dict:
        app = exe_name.lower()
        return _settings(self._store.read(app)) if _is_app_name(app) else {}

    def set_profile(self, exe_name: str, **settings: Any) -> None:
        app = exe_name.lower()
        if _is_app_name(app):
            self._store.write(app, settings)

    def delete_profile(self, exe_name: str) -> None:
        app = exe_name.lower()
        if _is_app_name(app):
            self._store.delete(app)

    def list_profiles(self) -> list[tuple[str, dict]]:
        stored = self._store.read_all(_is_app_name)
        return sorted(
            ((name, _settings(data)) for name, data in stored),
            key=lambda entry: entry[0],
        )

    def apply_profile_dict(self, profile: Mapping[str, Any], synth_driver: Any) -> bool:
        """Apply a profile; False when it is empty or the synthesizer fails.

        A saved voice is skipped, so the driver keeps its voice, when the synthesizer
        exposes `availableVoices` and does not list it. A number that cannot be read is logged and skipped. Any error the
        synthesizer raises while setting a value stops the apply and returns False.
        """
        if not profile:
            return False
        try:
            _apply_names(profile, synth_driver)
            _apply_numbers(profile, synth_driver)
        except Exception:
            log.exception("Dengjen: failed to apply profile dict")
            return False
        return True

    def apply_for_exe(self, exe_name: str, synth_driver: Any) -> bool:
        applied = self.apply_profile_dict(self.get_profile(exe_name), synth_driver)
        if applied:
            log.debug(f"Dengjen: applied app profile for '{exe_name}'")
        return applied
