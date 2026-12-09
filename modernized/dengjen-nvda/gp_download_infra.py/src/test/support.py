"""Stubs and fakes for download_infra tests. All NVDA/wx classes are plain classes, never mocks."""

import builtins
import contextlib
import importlib.util
import io
import shutil
import ssl
import sys
import tempfile
import types
from http.client import HTTPException
from pathlib import Path

PKG = "dl_pkg"
HERE = Path(__file__).resolve().parent
LIB_DIR = Path(tempfile.mkdtemp(prefix="dl_lib_"))
shutil.copyfile(HERE / "fake_ca.pem", LIB_DIR / "cacert.pem")
VOICES_DIR = "unset"


class RecordingLog:
    def __init__(self):
        self.records = []

    def _record(self, level):
        def write(msg, *args, **kwargs):
            self.records.append((level, msg, kwargs))

        return write

    def __getattr__(self, name):
        if name in ("debug", "info", "warning", "error", "exception"):
            return self._record(name)
        raise AttributeError(name)

    def at(self, level):
        return [r for r in self.records if r[0] == level]


LOG = RecordingLog()


class WxState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.after_calls = []
        self.later_calls = []
        self.message_boxes = []
        self.message_box_result = 0
        self.dialogs = []


STATE = WxState()
CONFIG = {"hosting": {}}


def _core_restart():
    pass


class _Dialog:
    def __init__(self, **kwargs):
        self.init_kwargs = kwargs
        self.updates = []
        self.calls = []
        STATE.dialogs.append(self)

    def Update(self, percent, message):
        self.updates.append((percent, message))

    def CenterOnScreen(self):
        self.calls.append("CenterOnScreen")

    def Hide(self):
        self.calls.append("Hide")

    def Destroy(self):
        self.calls.append("Destroy")


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod


def _call_after(fn, *args, **kwargs):
    STATE.after_calls.append((fn, args))
    fn(*args, **kwargs)


def _call_later(ms, fn, *args):
    STATE.later_calls.append((ms, fn))


def _message_box(*args, **kwargs):
    STATE.message_boxes.append((args, kwargs))
    return STATE.message_box_result


def install_stubs():
    _module("addonHandler", initTranslation=_init_translation)
    _module("core", restart=_core_restart)
    _module("gui", mainFrame="MAIN_FRAME", messageBox=_message_box)
    _module(
        "wx",
        YES=2,
        NO=8,
        YES_NO=10,
        ICON_WARNING=256,
        ICON_ERROR=512,
        CallAfter=_call_after,
        CallLater=_call_later,
        ProgressDialog=_Dialog,
    )
    _module("logHandler", log=LOG)
    pkg = _module("dengjen_neural_voices", __path__=[])
    pkg._config = _module("dengjen_neural_voices._config", DengjenConfig=CONFIG)
    _module("mureq")


def _init_translation():
    builtins._ = lambda text: text


def load(impl_dir):
    helpers = types.ModuleType(f"{PKG}.helpers")
    helpers.LIB_DIRECTORY = str(LIB_DIR)
    helpers.import_bundled_library = contextlib.nullcontext
    pkg = types.ModuleType(PKG)
    pkg.__path__ = []
    pkg.DENGJEN_VOICES_DIR = VOICES_DIR
    pkg.helpers = helpers
    sys.modules[PKG] = pkg
    sys.modules[f"{PKG}.helpers"] = helpers
    name = f"{PKG}.download_infra"
    spec = importlib.util.spec_from_file_location(name, impl_dir / "download_infra.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b""):
        self.status = status
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._buf = io.BytesIO(body)
        self.read_sizes = []
        self.consumed = 0
        self.closed = False

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, size=-1):
        self.read_sizes.append(size)
        data = self._buf.read(size)
        self.consumed += len(data)
        return data


def redirect(status, location=None):
    headers = {} if location is None else {"Location": location}
    return FakeResponse(status, headers)


def ok(content_type="application/octet-stream", status=200, body=b""):
    headers = {} if content_type is None else {"Content-Type": content_type}
    return FakeResponse(status, headers, body)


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
        response = self._next()
        try:
            yield response
        finally:
            response.closed = True

    @property
    def urls(self):
        return [call[1] for call in self.calls]


def cert_error():
    error = HTTPException("certificate verify failed")
    error.__cause__ = ssl.SSLCertVerificationError(1, "unable to get local issuer")
    return error


def other_ssl_error():
    error = HTTPException("handshake failure")
    error.__cause__ = ssl.SSLError(1, "handshake failure")
    return error
