"""Stubs, fakes and loaders for the kokoro_download tests. NVDA/wx classes are plain classes, never mocks."""

import builtins
import contextlib
import hashlib
import importlib
import importlib.util
import io
import os
import sys
import tempfile
import types
from pathlib import Path

sys.dont_write_bytecode = True

PKG = "kk_pkg"
HERE = Path(__file__).resolve().parent
MODERNIZED = HERE.parents[2]
LEGACY_ROOT = Path(
    os.environ.get("KOKORO_LEGACY_ROOT") or HERE.parents[4] / "legacy/dengjen-nvda"
).resolve()
LEGACY_GP = LEGACY_ROOT / "addon/globalPlugins/dengjen_tts_global_plugin"
LEGACY_METADATA = (
    LEGACY_ROOT / "addon/synthDrivers/dengjen_neural_voices/domain/voice_metadata.py"
)
NEW_DIR = Path(os.environ.get("KOKORO_IMPL") or HERE.parent / "main").resolve()
NEW_INFRA_DIR = Path(
    os.environ.get("INFRA_DIR") or MODERNIZED / "gp_download_infra.py/src/main"
).resolve()
IMPLS = {
    "legacy": (LEGACY_GP, LEGACY_GP),
    "new": (NEW_DIR, NEW_INFRA_DIR),
}
REQUIRED_LEGACY = (
    LEGACY_GP / "kokoro_download.py",
    LEGACY_GP / "kokoro_pins.py",
    LEGACY_GP / "download_infra.py",
    LEGACY_METADATA,
)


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


class Ui:
    def __init__(self):
        self.reset()

    def reset(self):
        self.dialogs = []
        self.message_boxes = []
        self.later_calls = []
        self.message_box_result = 8  # wx.NO


LOG = RecordingLog()
UI = Ui()
CONFIG = {"hosting": {}}


class Dialog:
    def __init__(self, **kwargs):
        self.init_kwargs = kwargs
        self.updates = []
        UI.dialogs.append(self)

    def Update(self, percent, message):
        self.updates.append((percent, message))

    def CenterOnScreen(self):
        pass

    def Hide(self):
        pass

    def Destroy(self):
        pass


def restart():
    pass


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod


def _message_box(*args, **kwargs):
    UI.message_boxes.append((args, kwargs))
    return UI.message_box_result


def _load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def install_stubs():
    builtins._ = lambda text: text
    _module("addonHandler", initTranslation=lambda: None)
    _module("core", restart=restart)
    _module("gui", mainFrame="MAIN_FRAME", messageBox=_message_box)
    _module(
        "wx",
        YES=2,
        NO=8,
        YES_NO=10,
        ICON_WARNING=256,
        ICON_ERROR=512,
        CallAfter=lambda fn, *a, **k: fn(*a, **k),
        CallLater=lambda ms, fn, *a: UI.later_calls.append((ms, fn)),
        ProgressDialog=Dialog,
    )
    _module("logHandler", log=LOG)
    _module("mureq")
    package = _module("dengjen_neural_voices", __path__=[])
    package._config = _module("dengjen_neural_voices._config", DengjenConfig=CONFIG)
    package.const = _module(
        "dengjen_neural_voices.const", DENGJEN_KOKORO_VOICES_DIR="unset"
    )
    package.domain = _module("dengjen_neural_voices.domain", __path__=[])
    package.domain.voice_metadata = _load_file(
        "dengjen_neural_voices.domain.voice_metadata", LEGACY_METADATA
    )


class Env:
    """One freshly loaded implementation with its own folders."""


def load(name, root):
    impl_dir, infra_dir = IMPLS[name]
    if not (impl_dir / "kokoro_download.py").is_file():
        raise FileNotFoundError(f"no kokoro_download.py in {impl_dir}")
    for loaded in [n for n in sys.modules if n == PKG or n.startswith(PKG + ".")]:
        del sys.modules[loaded]
    env = Env()
    env.name, env.root = name, Path(root)
    env.voices = env.root / "voices"
    env.kokoro_dir = env.voices / "kokoro"
    env.install_dir = env.kokoro_dir / "kokoro-multilingual"
    env.backup_dir = env.voices / ".kokoro-previous"
    env.voices.mkdir(parents=True)
    sys.modules["dengjen_neural_voices.const"].DENGJEN_KOKORO_VOICES_DIR = str(
        env.kokoro_dir
    )
    helpers = types.ModuleType(f"{PKG}.helpers")
    helpers.LIB_DIRECTORY = tempfile.gettempdir()
    helpers.import_bundled_library = contextlib.nullcontext
    package = types.ModuleType(PKG)
    package.__path__ = [str(impl_dir)]
    package.DENGJEN_VOICES_DIR = str(env.voices)
    package.helpers = helpers
    sys.modules[PKG] = package
    sys.modules[helpers.__name__] = helpers
    env.infra = _load_file(f"{PKG}.download_infra", infra_dir / "download_infra.py")
    env.mod = importlib.import_module(f"{PKG}.kokoro_download")
    env.pins = importlib.import_module(f"{PKG}.kokoro_pins")
    return env


class FakeResponse:
    def __init__(self, body=b"", headers=None, status=200, fail_after=None):
        self.status = status
        self.consumed = 0
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._buffer = io.BytesIO(body)
        self._fail_after = fail_after

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, size=-1):
        if self._fail_after is not None and self.consumed >= self._fail_after:
            raise ConnectionResetError("connection reset")
        chunk = self._buffer.read(size)
        self.consumed += len(chunk)
        return chunk


class FakeRedirects:
    """Stand-in for follow_redirects. `answer(relative_path)` builds the response."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []
        self.responses = []

    @contextlib.contextmanager
    def __call__(self, url, label, headers=None, **kwargs):
        self.calls.append((url, label, headers, kwargs))
        response = self.answer(label)
        self.responses.append(response)
        yield response

    @property
    def urls(self):
        return [call[0] for call in self.calls]


class FakeMureq:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    @contextlib.contextmanager
    def yield_response(self, method, url, headers=None, **kwargs):
        self.calls.append((method, url, headers))
        yield self.responses.pop(0)


class ImmediateExecutor:
    def submit(self, fn):
        from concurrent.futures import Future

        future = Future()
        try:
            future.set_result(fn())
        except Exception as exc:
            future.set_exception(exc)
        return future


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def body_for(relative_path):
    return f"body of {relative_path}".encode()


def tree(directory):
    base = Path(directory)
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*"))


def snapshot(directory):
    base = Path(directory)
    return {
        p.relative_to(base).as_posix(): p.read_bytes()
        for p in base.rglob("*")
        if p.is_file()
    }


PRESETS = [
    "af_alloy",
    "af_aoede",
    "af_bella",
    "af_heart",
    "af_jessica",
    "af_kore",
    "af_nicole",
    "af_nova",
    "af_river",
    "af_sarah",
    "af_sky",
    "am_adam",
    "am_echo",
    "am_eric",
    "am_fenrir",
    "am_liam",
    "am_michael",
    "am_onyx",
    "am_puck",
    "am_santa",
    "bf_alice",
    "bf_emma",
    "bf_isabella",
    "bf_lily",
    "bm_daniel",
    "bm_fable",
    "bm_george",
    "bm_lewis",
    "ef_dora",
    "em_alex",
    "em_santa",
    "ff_siwis",
    "hf_alpha",
    "hf_beta",
    "hm_omega",
    "hm_psi",
    "if_sara",
    "im_nicola",
    "jf_alpha",
    "jf_gongitsune",
    "jf_nezumi",
    "jf_tebukuro",
    "jm_kumo",
    "pf_dora",
    "pm_alex",
    "pm_santa",
    "zf_xiaobei",
    "zf_xiaoni",
    "zf_xiaoxiao",
    "zf_xiaoyi",
    "zm_yunjian",
    "zm_yunxi",
    "zm_yunxia",
    "zm_yunyang",
]
PATHS = ["onnx/model.onnx", "tokenizer.json"] + [f"voices/{n}.bin" for n in PRESETS]
RESULT_KEYS = ["model.onnx", *PATHS[1:]]
