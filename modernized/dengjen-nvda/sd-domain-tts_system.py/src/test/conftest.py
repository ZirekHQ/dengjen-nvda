import importlib
import importlib.util
import os
import sys
import tempfile
import types
from pathlib import Path

import pytest

# Loading the legacy modules must not leave a __pycache__ beside them.
sys.dont_write_bytecode = True

HERE = Path(__file__).resolve()
PACKAGE = "dengjen_neural_voices"
DEPENDENCIES = (
    "const.py",
    "ports/tts_backend.py",
    "voice_migration.py",
    "domain/model_profiles.py",
    "domain/voice_metadata.py",
)


def _deps_dir():
    if os.environ.get("DEPS_DIR"):
        return Path(os.environ["DEPS_DIR"]).resolve()
    if len(HERE.parents) < 6:
        raise pytest.UsageError("DEPS_DIR is not set and there is no repo root")
    legacy = HERE.parents[5] / "legacy" / "dengjen-nvda" / "addon" / "synthDrivers"
    return legacy / PACKAGE


IMPL_DIR = Path(os.environ.get("IMPL_DIR") or HERE.parents[1] / "main").resolve()
DEPS_DIR = _deps_dir()
SOURCE = IMPL_DIR / "tts_system.py"

for _required in (SOURCE, *(DEPS_DIR / name for name in DEPENDENCIES)):
    if not _required.is_file():
        raise pytest.UsageError(f"missing file under test or dependency: {_required}")


def _stub(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules[name] = module
    return module


def _normalize_language(lang: str) -> str:
    """Port of NVDA's languageHandler.normalizeLanguage: dash -> underscore,
    lowercase language, uppercase dialect. Kept in sync with NVDA's real
    implementation so tests catch separator/casing bugs the real driver
    would hit (see issue #63)."""
    lang = lang.replace("-", "_")
    ld = lang.split("_")
    ld[0] = ld[0].lower()
    if ld[0] == "x":
        return None
    if len(ld) >= 2:
        ld[1] = ld[1].upper()
    return "_".join(ld)


class _SilentLog:
    def debug(self, *args, **kwargs):
        pass

    info = warning = error = exception = debugWarning = debug


def _install_nvda_stubs():
    config_path = os.path.join(tempfile.gettempdir(), "dengjen-tts-system-unused")
    _stub(
        "globalVars",
        appArgs=types.SimpleNamespace(configPath=config_path, secure=False),
    )
    _stub(
        "languageHandler",
        normalizeLanguage=_normalize_language,
        getLanguage=lambda: "en",
    )
    _stub("logHandler", log=_SilentLog())
    _stub("addonHandler", getAvailableAddons=list, initTranslation=lambda: None)


def _hollow_package(name, directory):
    package = _stub(name, __path__=[str(directory)], __package__=name)
    parent, _, child = name.rpartition(".")
    if parent:
        setattr(sys.modules[parent], child, package)
    return package


def _load_module_under_test():
    _install_nvda_stubs()
    _hollow_package(PACKAGE, DEPS_DIR)
    domain = _hollow_package(f"{PACKAGE}.domain", DEPS_DIR / "domain")
    _hollow_package(f"{PACKAGE}.ports", DEPS_DIR / "ports")
    for name in DEPENDENCIES:
        importlib.import_module(f"{PACKAGE}." + name[:-3].replace("/", "."))
    full_name = f"{PACKAGE}.domain.tts_system"
    spec = importlib.util.spec_from_file_location(full_name, SOURCE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = module
    spec.loader.exec_module(module)
    domain.tts_system = module


_load_module_under_test()


@pytest.fixture(autouse=True)
def config_dirs(tmp_path, monkeypatch):
    """Redirects the voices folders and records migration calls."""
    module = sys.modules[f"{PACKAGE}.domain.tts_system"]
    dirs = types.SimpleNamespace(
        piper=tmp_path / "config" / "voices" / "piper",
        kokoro=tmp_path / "config" / "voices" / "kokoro",
        migrations=[],
    )
    monkeypatch.setattr(module, "DENGJEN_VOICES_DIR", str(dirs.piper))
    monkeypatch.setattr(module, "DENGJEN_KOKORO_VOICES_DIR", str(dirs.kokoro))
    monkeypatch.setattr(
        module,
        "migrate_voices_directory",
        lambda *args, **kwargs: dirs.migrations.append((args, kwargs)),
    )
    return dirs


@pytest.fixture
def make_backend():
    from support import FakeBackend

    created = []

    def make(**kwargs):
        created.append(FakeBackend(**kwargs))
        return created[-1]

    yield make
    for backend in created:
        backend.gate.set()


@pytest.fixture
def backend(make_backend):
    return make_backend()


@pytest.fixture
def make_voice(tmp_path, backend):
    from support import tts

    def make(
        key="en_US-amy-low",
        language="en_US",
        model_type="piper",
        voice_backend=None,
        files=("config.json",),
    ):
        location = tmp_path / "installed" / key
        location.mkdir(parents=True, exist_ok=True)
        for name in files:
            (location / name).write_text("{}", encoding="utf-8")
        return tts.DengjenVoice(
            key=key,
            name=key,
            language=language,
            description="",
            location=location,
            backend=voice_backend or backend,
            model_type=model_type,
        )

    return make
