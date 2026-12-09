# Copyright (c) 2026 Musharraf Omer, Ali Ustek, and contributors
# This file is covered by the GNU General Public License.

"""Storage port for per-application voice profiles."""

from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol


class ProfileStore(Protocol):
    """Persists profiles under names the caller has already validated."""

    def read(self, app: str) -> Mapping[str, Any]:
        """Return the stored settings, empty when the app has no profile."""

    def read_all(
        self, include: Callable[[str], bool]
    ) -> Iterable[tuple[str, Mapping[str, Any]]]:
        """Yield (app name, settings) for every app whose name `include` accepts."""

    def write(self, app: str, settings: Mapping[str, Any]) -> None:
        """Store the given settings; a None value removes that setting."""

    def delete(self, app: str) -> None:
        """Remove the app's profile."""
