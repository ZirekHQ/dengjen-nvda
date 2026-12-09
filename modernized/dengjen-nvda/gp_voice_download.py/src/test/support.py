"""Stubs, fakes and builders for voice_download tests. NVDA/wx classes are plain classes, never mocks."""

import builtins
import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import types
from pathlib import Path
from typing import ClassVar

PKG = "dl_pkg"
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
LEGACY_GP = REPO / "legacy/dengjen-nvda/addon/globalPlugins/dengjen_tts_global_plugin"
LEGACY_DOMAIN = (
    REPO / "legacy/dengjen-nvda/addon/synthDrivers/dengjen_neural_voices/domain"
)
# download_infra comes from the already-transformed sibling module; override with INFRA_DIR.
INFRA_DIR = Path(
    os.environ.get("INFRA_DIR") or HERE.parents[2] / "gp_download_infra.py/src/main"
)
SIBLING_DIR = Path(os.environ.get("SIBLING_DIR") or LEGACY_GP)
LIB_DIR = Path(tempfile.mkdtemp(prefix="vd_lib_"))
shutil.copyfile(HERE / "fake_ca.pem", LIB_DIR / "cacert.pem")


class RecordingLog:
    def __init__(self):
        self.records = []

    def __getattr__(self, name):
        if name in ("debug", "info", "warning", "error", "exception"):

            def write(msg, *args, **kwargs):
                self.records.append((name, msg, kwargs))

            return write
        raise AttributeError(name)

    def at(self, level):
        return [r for r in self.records if r[0] == level]


LOG = RecordingLog()
CONFIG = {"hosting": {}}


class WxState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.after_calls = []
        self.later_calls = []
        self.message_boxes = []
        self.message_box_result = 8  # wx.NO, so a success never restarts NVDA


STATE = WxState()


class Dialog:
    def __init__(self, **kwargs):
        self.init_kwargs = kwargs
        self.updates = []

    def Update(self, percent, message):
        self.updates.append((percent, message))

    def CenterOnScreen(self):
        pass

    def Hide(self):
        pass

    def Destroy(self):
        pass


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod


def _call_after(fn, *args, **kwargs):
    STATE.after_calls.append((fn, args))
    fn(*args, **kwargs)


def _message_box(*args, **kwargs):
    STATE.message_boxes.append((args, kwargs))
    return STATE.message_box_result


def normalize_language(lang):
    """Stand-in for NVDA's languageHandler.normalizeLanguage: dashes to underscores, language lower, region upper."""
    parts = lang.replace("-", "_").split("_")
    parts[0] = parts[0].lower()
    if len(parts) >= 2:
        parts[1] = parts[1].upper()
    return "_".join(parts)


def _load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def install_stubs():
    builtins._ = lambda text: text
    _module("addonHandler", initTranslation=lambda: setattr(builtins, "_", lambda t: t))
    _module("core", restart=lambda: None)
    _module("gui", mainFrame="MAIN_FRAME", messageBox=_message_box)
    _module(
        "wx",
        YES=2,
        NO=8,
        YES_NO=10,
        ICON_WARNING=256,
        ICON_ERROR=512,
        CallAfter=_call_after,
        CallLater=lambda ms, fn, *a: STATE.later_calls.append((ms, fn)),
        ProgressDialog=Dialog,
    )
    _module("logHandler", log=LOG)
    _module("languageHandler", normalizeLanguage=normalize_language)
    _module("mureq")
    pkg = _module("dengjen_neural_voices", __path__=[])
    pkg._config = _module("dengjen_neural_voices._config", DengjenConfig=CONFIG)
    domain = _module("dengjen_neural_voices.domain", __path__=[])
    pkg.domain = domain
    domain.voice_metadata = _load_file(
        "dengjen_neural_voices.domain.voice_metadata",
        LEGACY_DOMAIN / "voice_metadata.py",
    )


class Env:
    """One freshly loaded voice_download module inside a fake package, with its directories."""


def _fake_tts(installed_keys):
    class FakeTTS:
        installed = installed_keys
        backends: ClassVar[list] = []
        failure = None

        @staticmethod
        def get_voice_variants(voice_key):
            std_key = voice_key.replace("+RT", "")
            try:
                lang, name, quality = std_key.split("-")
            except ValueError:
                return voice_key, voice_key
            return std_key, f"{lang}-{name}+RT-{quality}"

        @classmethod
        def load_piper_voices_from_nvda_config_dir(cls, backend):
            cls.backends.append(backend)
            if cls.failure is not None:
                raise cls.failure
            return [types.SimpleNamespace(key=k) for k in cls.installed]

    return FakeTTS


def load(impl_dir, root):
    for name in [n for n in sys.modules if n == PKG or n.startswith(PKG + ".")]:
        del sys.modules[name]
    voices, data = Path(root) / "voices", Path(root) / "data"
    voices.mkdir(parents=True, exist_ok=True)
    data.mkdir(parents=True, exist_ok=True)
    helpers = types.ModuleType(f"{PKG}.helpers")
    helpers.LIB_DIRECTORY = str(LIB_DIR)
    helpers.DATA_DIRECTORY = str(data)
    helpers.import_bundled_library = contextlib.nullcontext
    pkg = types.ModuleType(PKG)
    pkg.__path__ = [str(impl_dir)]
    pkg.DENGJEN_VOICES_DIR = str(voices)
    pkg.helpers = helpers

    class DengjenGrpcBackend:
        pass

    env = Env()
    env.tts = _fake_tts([])
    pkg.DengjenGrpcBackend = DengjenGrpcBackend
    pkg.DengjenTextToSpeechSystem = env.tts
    sys.modules[PKG] = pkg
    sys.modules[f"{PKG}.helpers"] = helpers
    env.infra = _load_file(f"{PKG}.download_infra", INFRA_DIR / "download_infra.py")
    env.sources = _load_file(f"{PKG}.piper_sources", SIBLING_DIR / "piper_sources.py")
    env.pins = _load_file(f"{PKG}.rt_pins", SIBLING_DIR / "rt_pins.py")
    env.mod = importlib.import_module(f"{PKG}.voice_download")
    env.root, env.voices, env.data = Path(root), voices, data
    env.backend_class = DengjenGrpcBackend
    env.cache_path = voices / (
        f"piper-voices-{env.sources.PIPER_VOICES_REVISION[:12]}-{env.sources.PIPER_RT_REVISION[:12]}.json"
    )
    env.bundled_path = data / "piper-voices.json"
    return env


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b""):
        self.status = status
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._buf = io.BytesIO(body)

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, size=-1):
        return self._buf.read(size)


def ok(body=b"", content_type="application/octet-stream"):
    return FakeResponse(200, {"Content-Type": content_type}, body)


class JsonResponse:
    def __init__(self, data=None, status=200):
        self._data, self.status = data, status

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")

    def json(self):
        return self._data


class FakeRequest:
    """Scripted stand-in for mureq. An outcome that is an exception is raised; otherwise returned/yielded."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def _next(self):
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def get(self, url, **kwargs):
        self.calls.append(("get", url, kwargs))
        return self._next()

    @contextlib.contextmanager
    def yield_response(self, method, url, headers=None, **kwargs):
        self.calls.append((method, url, {"headers": headers, **kwargs}))
        yield self._next()

    @property
    def urls(self):
        return [call[1] for call in self.calls]


def md5_hex(data):
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def make_tar(path, members):
    """Write a gzip tar. A member is (name, bytes), ("dir", name), or ("symlink", name, target)."""
    with tarfile.open(path, "w:gz") as tar:
        for member in members:
            if member[0] == "dir":
                info = tarfile.TarInfo(member[1])
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
            elif member[0] == "symlink":
                info = tarfile.TarInfo(member[1])
                info.type = tarfile.SYMTYPE
                info.linkname = member[2]
                tar.addfile(info)
            else:
                info = tarfile.TarInfo(member[0])
                info.size = len(member[1])
                tar.addfile(info, io.BytesIO(member[1]))
    return Path(path)


def jb(obj):
    return json.dumps(obj).encode("utf-8")


def tree(directory):
    """Sorted relative POSIX paths of every file and directory below `directory`."""
    base = Path(directory)
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*"))


def voice_dict(
    key="en_US-lessac-medium",
    name="lessac",
    quality="medium",
    family="en",
    code="en_US",
    rt=False,
    files=None,
    std_installed=False,
    fast_installed=False,
    native="English",
    english="English",
    country="United States",
):
    files = files or {f"{family}/{code}/{name}/{quality}/{key}.onnx": (4, "0" * 32)}
    return {
        "key": key,
        "name": name,
        "quality": quality,
        "num_speakers": 1,
        "speaker_id_map": {},
        "language": {
            "code": code,
            "family": family,
            "region": code.split("_")[-1],
            "name_native": native,
            "name_english": english,
            "country_english": country,
        },
        "files": {p: {"size_bytes": s, "md5_digest": m} for p, (s, m) in files.items()},
        "has_rt_variant": rt,
        "standard_variant_installed": std_installed,
        "fast_variant_installed": fast_installed,
    }
