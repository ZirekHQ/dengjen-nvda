# Copyright (c) 2026 Musharraf Omer, Ali Ustek, and contributors
# This file is covered by the GNU General Public License.

"""ProfileStore over NVDA's configuration, including its private members."""

import contextlib
from collections.abc import Callable, Iterator, Mapping
from io import StringIO
from typing import Any

import config
from configobj import ConfigObj
from logHandler import log

from ...domain.app_profiles import AppProfileManager

_CONFIGSPEC = """
[app_profiles]
[[__many__]]
voice    = string(default=None)
variant  = string(default=None)
speaker  = string(default=None)
rate     = integer(default=None, min=0, max=100)
volume   = integer(default=None, min=0, max=100)
pitch    = integer(default=None, min=0, max=100)
"""


def _install_configspec() -> None:
    try:
        if not config.conf["speech"].isSet("dengjen_neural_voices"):
            config.conf["speech"]["dengjen_neural_voices"] = {}
        spec = ConfigObj(StringIO(_CONFIGSPEC), list_values=False, encoding="UTF-8")
        config.conf["speech"]["dengjen_neural_voices"].spec.update(spec)
    except Exception:
        log.exception(
            "Dengjen: Failed to initialize app_profiles configspec", exc_info=True
        )


@contextlib.contextmanager
def _tolerate(action: str) -> Iterator[None]:
    """Log a failure of `action` at debug level and carry on."""
    try:
        yield
    except Exception:
        log.debug(f"Dengjen: could not {action}", exc_info=True)


def _profiles_section() -> Any:
    addon = config.conf["speech"]["dengjen_neural_voices"]
    if "app_profiles" not in addon:
        addon["app_profiles"] = {}
    return addon["app_profiles"]


def _is_unsaved(section: Any, app: str) -> bool:
    is_set = getattr(section, "isSet", None)
    return is_set is not None and not is_set(app)


def _ensure_spec(section: Any, app: str) -> None:
    """Give the app's section the `__many__` spec, so NVDA validates its values."""
    spec = getattr(section, "_spec", None)
    if spec is None or not hasattr(spec, "get"):
        return
    if app in spec or "__many__" not in spec:
        return
    with _tolerate("copy the app profile spec"):
        template = spec["__many__"]
        if hasattr(template, "copy"):
            spec[app] = template.copy()
        elif isinstance(template, dict):
            spec[app] = dict(template)


def _as_mapping(data: Any) -> Mapping[str, Any]:
    if hasattr(data, "dict"):
        return data.dict()
    return data if hasattr(data, "items") else {}


def _forget_cached(section: Any, key: str) -> None:
    cache = getattr(section, "_cache", None)
    if isinstance(cache, dict):
        cache.pop(key, None)


def _update_section(section: Any) -> Any:
    """Return the dict NVDA writes into for this section, or None."""
    if hasattr(section, "_getUpdateSection"):
        with _tolerate("read the update section"):
            return section._getUpdateSection()
    return None


def _remove_setting(target: Any, key: str) -> None:
    underlying = _update_section(target)
    if hasattr(underlying, "pop"):
        underlying.pop(key, None)
    elif hasattr(target, "pop"):
        target.pop(key, None)
    elif hasattr(target, "__delitem__"):
        with _tolerate("remove a setting"):
            del target[key]
    _forget_cached(target, key)


def _mark_write_profile_dirty() -> None:
    if hasattr(config.conf, "_markWriteProfileDirty"):
        with _tolerate("mark the write profile dirty"):
            config.conf._markWriteProfileDirty()


def _app_profiles_of(profile: Any) -> Any:
    node = profile
    for key in ("speech", "dengjen_neural_voices", "app_profiles"):
        if not hasattr(node, "get"):
            return None
        node = node.get(key)
    return node


def _delete_from_every_profile(app: str) -> None:
    for profile in getattr(config.conf, "profiles", []):
        with _tolerate("delete the app profile from a configuration profile"):
            apps = _app_profiles_of(profile)
            if apps is None or app not in apps:
                continue
            del apps[app]
            name = getattr(profile, "name", None)
            if name and hasattr(config.conf, "_dirtyProfiles"):
                config.conf._dirtyProfiles.add(name)


def _delete_from_section(section: Any, app: str) -> None:
    underlying = _update_section(section)
    with _tolerate("delete the app profile from the update section"):
        if hasattr(underlying, "__delitem__") and app in underlying:
            del underlying[app]
    with _tolerate("delete the app profile from the section"):
        if app in section and hasattr(section, "__delitem__"):
            del section[app]
    _forget_cached(section, app)


def _remove_spec(section: Any, app: str) -> None:
    spec = getattr(section, "_spec", None)
    if hasattr(spec, "pop"):
        with _tolerate("remove the app profile spec"):
            spec.pop(app, None)


class NvdaProfileStore:
    """Keeps profiles in `speech/dengjen_neural_voices/app_profiles`."""

    def __init__(self):
        _install_configspec()
        self._awaiting_spec: set[str] = set()

    def read(self, app: str) -> Mapping[str, Any]:
        section = _profiles_section()
        if _is_unsaved(section, app):
            # Reading an unsaved app caches an empty section; read_all or write adds the spec.
            self._awaiting_spec.add(app)
            return {}
        _ensure_spec(section, app)
        return _as_mapping(section[app]) if app in section else {}

    def read_all(
        self, include: Callable[[str], bool]
    ) -> Iterator[tuple[str, Mapping[str, Any]]]:
        section = _profiles_section()
        if not hasattr(section, "items"):
            return
        # Iterating caches each section, so a spec added later is ignored.
        self._specify_saved_lookups(section)
        for name, data in section.items():
            if include(name):
                yield name, _as_mapping(data)

    def _specify_saved_lookups(self, section: Any) -> None:
        for app in self._awaiting_spec:
            if not _is_unsaved(section, app):
                _ensure_spec(section, app)

    def write(self, app: str, settings: Mapping[str, Any]) -> None:
        section = _profiles_section()
        _ensure_spec(section, app)
        if app not in section:
            section[app] = {}
        target = section[app]
        for key, value in settings.items():
            if value is None:
                _remove_setting(target, key)
                _mark_write_profile_dirty()
            else:
                target[key] = value

    def delete(self, app: str) -> None:
        section = _profiles_section()
        _delete_from_every_profile(app)
        _delete_from_section(section, app)
        _remove_spec(section, app)
        self._awaiting_spec.discard(app)
        _mark_write_profile_dirty()


app_profile_manager = AppProfileManager(NvdaProfileStore())
