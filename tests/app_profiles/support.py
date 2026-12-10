"""Fakes for NVDA's configuration and a synth driver.

FakeConfigManager and FakeAggregatedSection follow `ConfigManager` and
`AggregatedSection` in NVDA 2026.1 `source/config/__init__.py` for every member
the profile store can reach. They have no `__delitem__` and no `pop`.
"""

import importlib
import itertools
import sys
from io import StringIO


def _import_real_configobj():
    """Import the real package; `tests.nvda_stubs` registers a stub under its name."""
    names = ("configobj", "configobj.validate")
    stubs = {name: sys.modules.pop(name, None) for name in names}
    try:
        return (
            importlib.import_module("configobj"),
            importlib.import_module("configobj.validate"),
        )
    finally:
        for name in names:
            sys.modules.pop(name, None)
            if stubs[name] is not None:
                sys.modules[name] = stubs[name]


REAL_CONFIGOBJ, REAL_VALIDATE = _import_real_configobj()
ConfigObj = REAL_CONFIGOBJ.ConfigObj
Validator = REAL_VALIDATE.Validator
VdtTypeError = REAL_VALIDATE.VdtTypeError
VdtValueTooBigError = REAL_VALIDATE.VdtValueTooBigError
VdtValueTooSmallError = REAL_VALIDATE.VdtValueTooSmallError


def _copied(value):
    if isinstance(value, FakeAggregatedSection):
        return value.dict()
    return list(value) if isinstance(value, list) else value


NVDA_SPEC = """
[speech]
synth = string(default=auto)
"""

APP_SPEC = {
    "voice": "string(default=None)",
    "variant": "string(default=None)",
    "speaker": "string(default=None)",
    "rate": "integer(default=None, min=0, max=100)",
    "volume": "integer(default=None, min=0, max=100)",
    "pitch": "integer(default=None, min=0, max=100)",
}

INIT_FAILED = "Dengjen: Failed to initialize app_profiles configspec"
APPLY_FAILED = "Dengjen: failed to apply profile dict"


class FakeAggregatedSection:
    def __init__(self, manager, path, spec, profiles):
        self.manager = manager
        self.path = path
        self._spec = spec
        self.profiles = profiles
        self._cache = {}

    def __getitem__(self, key, checkValidity=True):
        if key in self._cache:
            if self._cache[key] is KeyError:
                raise KeyError(key)
            return self._cache[key]
        spec = self._spec.get(key)
        found_section = isinstance(spec, dict)
        sub_profiles = []
        for profile in reversed(self.profiles):
            try:
                val = profile[key]
            except (KeyError, TypeError):
                sub_profiles.append(None)
                continue
            if not isinstance(val, dict):
                return self._cache_leaf(key, spec, val) if checkValidity else val
            found_section = True
            sub_profiles.append(val)
        sub_profiles.reverse()
        if found_section:
            return self._cache_section(key, spec, sub_profiles)
        return self._cache_default(key, spec)

    def _cache_section(self, key, spec, sub_profiles):
        if spec is None:
            self._spec[key] = {}
            spec = self._spec[key]
        section = FakeAggregatedSection(
            self.manager, self.path + (key,), spec, sub_profiles
        )
        self._cache[key] = section
        return section

    def _cache_default(self, key, spec):
        if spec:
            try:
                val = self.manager.validator.get_default_value(spec)
            except KeyError:
                pass
            else:
                self._cache[key] = val
                return val
        self._cache[key] = KeyError
        raise KeyError(key)

    def _cache_leaf(self, key, spec, val):
        if spec:
            val = self.manager.validator.check(spec, val)
        self._cache[key] = val
        return val

    def __contains__(self, key):
        try:
            self[key]
        except KeyError:
            return False
        return True

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def isSet(self, key):
        return any(profile and key in profile for profile in self.profiles)

    def __iter__(self):
        keys = set()
        for key, val in self._cache.items():
            keys.add(key)
            if val is not KeyError:
                yield key
        for profile in itertools.chain(reversed(self.profiles), (self._spec,)):
            for key in profile or ():
                if key not in keys:
                    keys.add(key)
                    yield key

    def items(self):
        for key in self:
            try:
                yield (key, self[key])
            except KeyError:
                pass

    def copy(self):
        return dict(self.items())

    def dict(self):
        return {key: _copied(value) for key, value in self.items()}

    def __setitem__(self, key, val):
        spec = self._spec.get(key) if self.spec else None
        if isinstance(spec, dict) and not isinstance(val, dict):
            raise TypeError("Value must be a section")
        if isinstance(spec, dict) or isinstance(val, dict):
            self._set_section(key, val)
        else:
            self._set_leaf(key, spec, val)

    def _set_section(self, key, val):
        update = self._getUpdateSection()
        update[key] = val
        self.manager._markWriteProfileDirty()
        cache = self._cache.get(key)
        if cache and cache is not KeyError:
            cache.profiles[-1] = update[key]
            cache._cache.clear()
        elif cache is KeyError:
            del self._cache[key]

    def _set_leaf(self, key, spec, val):
        if spec:
            val = self.manager.validator.check(spec, val)
        try:
            current = self.__getitem__(key, checkValidity=False)
        except KeyError:
            pass
        else:
            if not isinstance(current, FakeAggregatedSection) and str(val) == str(
                current
            ):
                return
        self._getUpdateSection()[key] = val
        self.manager._markWriteProfileDirty()
        self._cache[key] = val

    def _getUpdateSection(self):
        if self.profiles[-1] is not None:
            return self.profiles[-1]
        section = self.manager.rootSection
        profile = section.profiles[-1]
        for part in self.path:
            parent = profile
            section = section[part]
            profile = section.profiles[-1]
            if profile is None:
                parent[part] = {}
                profile = section.profiles[-1] = parent[part]
        return profile

    @property
    def spec(self):
        return self._spec

    @spec.setter
    def spec(self, val):
        self._spec.clear()
        self._spec.update(val)


class FakeConfigManager:
    def __init__(self):
        self.spec = ConfigObj(StringIO(NVDA_SPEC), list_values=False, encoding="UTF-8")
        self.validator = Validator()
        self.profiles = [ConfigObj()]
        self._dirtyProfiles = set()
        self.switch()

    def switch(self):
        """A profile switch: new section caches over the same spec."""
        self.rootSection = FakeAggregatedSection(self, (), self.spec, self.profiles)

    def __getitem__(self, key):
        return self.rootSection[key]

    def __contains__(self, key):
        return key in self.rootSection

    def get(self, key, default=None):
        return self.rootSection.get(key, default)

    def __setitem__(self, key, val):
        self.rootSection[key] = val

    def _markWriteProfileDirty(self):
        if len(self.profiles) > 1:
            self._dirtyProfiles.add(self.profiles[-1].name)


def _tree(apps):
    return {"speech": {"dengjen_neural_voices": {"app_profiles": apps}}}


class Nvda:
    """The fake NVDA state one test runs against."""

    def __init__(self, conf, log):
        self.conf = conf
        self.log = log

    def seed(self, apps):
        """Put `apps` in the base profile, as if read from nvda.ini."""
        self.conf.profiles[0].merge(_tree(apps))
        self.conf.switch()

    def activate(self, name, apps=None):
        profile = ConfigObj(_tree(apps) if apps else {})
        profile.name = name
        self.conf.profiles.append(profile)
        self.conf.switch()
        return profile

    def stored(self, index=0):
        """The `app_profiles` data written in one configuration profile."""
        speech = self.conf.profiles[index].dict().get("speech", {})
        return speech.get("dengjen_neural_voices", {}).get("app_profiles")

    def spec_section(self):
        return self.conf.spec["speech"]["dengjen_neural_voices"]["app_profiles"]

    def live_section(self):
        return self.conf["speech"]["dengjen_neural_voices"]["app_profiles"]


class PlainSection(dict):
    """A dict section with the two NVDA members start-up needs."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.spec = {}

    def isSet(self, key):
        return key in self


class PlainConf(dict):
    """Config without `profiles`, `_dirtyProfiles` or `_markWriteProfileDirty`."""

    def __init__(self, apps=None):
        voices = PlainSection()
        if apps is not None:
            voices["app_profiles"] = apps
        super().__init__(speech=PlainSection(dengjen_neural_voices=voices))

    @property
    def apps(self):
        return self["speech"]["dengjen_neural_voices"]["app_profiles"]


class DuckSection(dict):
    """A dict that can carry NVDA's private attributes."""


def duck(data, **attrs):
    section = DuckSection(data)
    section.__dict__.update(attrs)
    return section


def raiser(error):
    def fail(*args, **kwargs):
        raise error

    return fail


class RecordingLog:
    def __init__(self):
        self.calls = []
        self.active_errors = []

    def _record(self, level, args, kwargs):
        self.calls.append((level, args, kwargs))
        self.active_errors.append(sys.exc_info()[1])

    def debug(self, *args, **kwargs):
        self._record("debug", args, kwargs)

    def debugWarning(self, *args, **kwargs):
        self._record("debugWarning", args, kwargs)

    def info(self, *args, **kwargs):
        self._record("info", args, kwargs)

    def warning(self, *args, **kwargs):
        self._record("warning", args, kwargs)

    def error(self, *args, **kwargs):
        self._record("error", args, kwargs)

    def exception(self, *args, **kwargs):
        self._record("exception", args, kwargs)


class Synth:
    """Records every successful attribute set, in order."""

    def __init__(self, voice="old-voice", failing=None, available=None):
        self.__dict__.update(voice=voice, sets=[], failing=failing or {})
        if available is not None:
            self.__dict__["availableVoices"] = available

    def __setattr__(self, name, value):
        if name in self.failing:
            raise self.failing[name]
        self.sets.append((name, value))
        self.__dict__[name] = value


def invalid_number_log(field, value):
    message = f"Dengjen: invalid {field} in app profile: %r"
    return ("debug", (message, value), {"exc_info": True})
