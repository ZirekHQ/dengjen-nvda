# Copyright (c) 2023 Musharraf Omer
# This file is covered by the GNU General Public License.

"""Applies per-application profiles as focus moves (RULE-038)."""


def _current_settings(names, synth) -> dict:
    values = ((name, getattr(synth, name, None)) for name in names)
    return {name: value for name, value in values if value is not None}


class AppProfileSwitcher:
    """Keeps the user's own settings while an application's profile is applied.

    RULE-038: an empty baseline means there is nothing to restore. A baseline belongs
    to the synthesizer it was read from, so a reloaded synthesizer starts afresh.
    """

    def __init__(self, profile_manager):
        self._profiles = profile_manager
        self._last_app = None
        self._synth = None
        self._baseline = {}

    def is_new_app(self, app: str, synth) -> bool:
        return bool(app) and (app != self._last_app or synth is not self._synth)

    def focus(self, app: str, synth) -> None:
        """Switch to ``app``; after a failed switch the next focus event retries."""
        if synth is not self._synth:
            self._baseline = {}
            self._synth = synth
            self._last_app = None
        switched = self._switch(app, synth)
        self._last_app = app if switched else None

    def _switch(self, app, synth) -> bool:
        profile = self._profiles.get_profile(app)
        if not self._restore_baseline(synth):
            return False
        if not profile:
            return True
        self._baseline = _current_settings(profile, synth)
        return self._profiles.apply_profile_dict(profile, synth)

    def _restore_baseline(self, synth) -> bool:
        if self._baseline and not self._profiles.apply_profile_dict(
            self._baseline, synth
        ):
            return False
        self._baseline = {}
        return True
