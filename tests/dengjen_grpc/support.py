"""Hand-written fakes and the module loader for the dengjen_grpc adapter tests.

Nothing here is a MagicMock. Every NVDA, grpc and subprocess collaborator is a small
class whose behaviour is spelled out. All tokens are fake values.
"""

import asyncio
import base64
import contextlib
import dataclasses
import functools
import importlib.util
import os
import sys
import threading
import types
from collections import namedtuple
from collections.abc import Mapping
from pathlib import Path

PKG = "dnv"
MODULE_NAME = f"{PKG}.adapters.dengjen_grpc"
FAKE_TOKENS = [
    "fake-token-AAAA",
    "fake-token-BBBB",
    "fake-token-CCCC",
    "fake-token-DDDD",
]
DEFAULT_PORT = 50123
EXE_NAME = "dengjen-tts-grpc.exe"

# Real Windows values of the subprocess creation flags the module ORs together.
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000


FAKE_CERTIFICATE_DER = b"fake-certificate-A"


def certificate_line(der=FAKE_CERTIFICATE_DER, newline="\n"):
    encoded = base64.b64encode(der).decode()
    return f"DENGJEN_GRPC_TLS_CERT_DER={encoded}{newline}".encode()


def listening(port, newline="\n", certificate=None):
    """What the helper prints once it serves: its certificate, then its port."""
    printed = certificate_line(newline=newline) if certificate is None else certificate
    return printed + f"DENGJEN_GRPC_LISTENING port={port}{newline}".encode()


ChannelCredentials = namedtuple("ChannelCredentials", "root_certificates")


# ---------------------------------------------------------------- ports.tts_backend


@dataclasses.dataclass(frozen=True)
class SynthOptions:
    speaker: str | None
    length_scale: float
    noise_scale: float
    noise_w: float
    parameters: Mapping[str, float] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class LoadedVoice:
    backend_voice_id: str
    supports_streaming_output: bool
    sample_rate: int
    speakers: Mapping[int, str]
    defaults: SynthOptions


class BackendError(Exception):
    pass


class BackendUnavailableError(BackendError):
    pass


class VoiceLoadError(BackendError):
    pass


class SynthesisError(BackendError):
    pass


class EngineRestartError(SynthesisError):
    pass


# ------------------------------------------------------------------ protobuf messages


class Msg:
    def __init__(self, **kw):
        self.kw = kw
        for key, value in kw.items():
            setattr(self, key, value)

    def __eq__(self, other):
        return type(self) is type(other) and self.kw == other.kw

    __hash__ = None

    def __repr__(self):
        return f"{type(self).__name__}({self.kw!r})"


def _msg(name):
    return type(name, (Msg,), {})


MESSAGE_NAMES = (
    "Empty",
    "VoiceConfigLocation",
    "VoiceRef",
    "VoiceSynthesisSettings",
    "SynthesisSettings",
    "ProsodyControls",
    "SynthesisRequest",
)


# ------------------------------------------------------------------------ rpc script


class Hang:
    """An RPC that never answers."""


HANG = Hang()


@dataclasses.dataclass
class Synth:
    chunks: list = dataclasses.field(default_factory=list)
    error: Exception | None = None
    gate: asyncio.Event | None = None


class Script:
    """What the fake gRPC service answers. The last queued outcome repeats."""

    def __init__(self):
        self.version = ["1.2.3"]
        self.unary = {}
        self.synth = [Synth([b"pcm"])]
        self.calls = []

    @staticmethod
    def take(queue):
        return queue.pop(0) if len(queue) > 1 else queue[0]


class FakeService:
    """Replaces DengjenGrpcStub."""

    def __init__(self, world, channel):
        self.world = world
        self.channel = channel

    async def GetDengjenVersion(self, request):
        script = self.world.script
        script.calls.append(("GetDengjenVersion", request))
        outcome = script.take(script.version)
        if isinstance(outcome, Hang):
            await asyncio.sleep(3600)
        if isinstance(outcome, Exception):
            raise outcome
        return types.SimpleNamespace(version=outcome)

    async def _unary(self, name, request):
        self.world.script.calls.append((name, request))
        outcome = self.world.script.unary[name]
        if callable(outcome):
            outcome = outcome(request)
        if asyncio.iscoroutine(outcome):
            outcome = await outcome
        if isinstance(outcome, Hang):
            await asyncio.sleep(3600)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def LoadVoice(self, request):
        return await self._unary("LoadVoice", request)

    async def GetSynthesisOptions(self, request):
        return await self._unary("GetSynthesisOptions", request)

    async def SetSynthesisOptions(self, request):
        return await self._unary("SetSynthesisOptions", request)

    async def _synth(self, name, request):
        script = self.world.script
        script.calls.append((name, request))
        outcome = script.take(script.synth)
        for chunk in outcome.chunks:
            yield types.SimpleNamespace(audio_bytes=chunk)
        if outcome.gate is not None:
            await outcome.gate.wait()
        if outcome.error is not None:
            raise outcome.error

    def SynthesizeUtterance(self, request):
        return self._synth("SynthesizeUtterance", request)

    def SynthesizeUtteranceRealtime(self, request):
        return self._synth("SynthesizeUtteranceRealtime", request)


class FakeChannel:
    def __init__(self, world, target, credentials, interceptors, options):
        self.credentials = credentials
        self.world = world
        self.target = target
        self.interceptors = interceptors
        self.options = options
        self._loop = asyncio.get_running_loop()
        self.closed = False

    async def close(self):
        self.world.events.append("channel.close")
        if self.world.channel_close_error is not None:
            raise self.world.channel_close_error
        self.closed = True


class Metadata:
    def __init__(self, *pairs):
        self.pairs = list(pairs)

    def add(self, key, value):
        self.pairs.append((key, value))

    def __iter__(self):
        return iter(self.pairs)


CallDetails = namedtuple(
    "CallDetails", "method timeout metadata credentials wait_for_ready"
)


# ------------------------------------------------------------------------- processes


class FakeProcess:
    _next_pid = 4000

    def __init__(self, kwargs):
        FakeProcess._next_pid += 1
        self.pid = FakeProcess._next_pid
        self.kwargs = kwargs
        self.returncode = None
        self.terminated = False
        self.killed = False
        self.wait_calls = []
        self.poll_error = None
        self.terminate_error = None
        self.kill_error = None
        self.hang_on_wait = False
        self.events = None

    def _note(self, what):
        if self.events is not None:
            self.events.append(what)

    def poll(self):
        if self.poll_error is not None:
            raise self.poll_error
        return self.returncode

    def wait(self, timeout=None):
        import subprocess

        self.wait_calls.append(timeout)
        if self.hang_on_wait:
            raise subprocess.TimeoutExpired("fake", timeout)
        return self.returncode

    def terminate(self):
        self._note("process.terminate")
        if self.terminate_error is not None:
            raise self.terminate_error
        self.terminated = True
        self.returncode = 1

    def kill(self):
        self._note("process.kill")
        if self.kill_error is not None:
            raise self.kill_error
        self.killed = True
        self.returncode = -9

    def die(self, code=1):
        self.returncode = code


class FakePopen:
    """Stands in for subprocess.Popen; writes the scripted log output on launch."""

    def __init__(self, events):
        self.events = events
        self.instances = []
        self.scripts = [listening(DEFAULT_PORT)]
        self.error = None
        self.on_spawn = None

    def __call__(self, *args, **kwargs):
        if self.error is not None:
            raise self.error
        process = FakeProcess(kwargs)
        process.events = self.events
        script = self.scripts.pop(0) if len(self.scripts) > 1 else self.scripts[0]
        stdout = kwargs["stdout"]
        stdout.write(script)
        stdout.flush()
        self.instances.append(process)
        if self.on_spawn is not None:
            self.on_spawn(process)
        return process


class FakeProc:
    """A psutil.Process look-alike. An Exception value makes that accessor raise."""

    def __init__(self, name=EXE_NAME, exe=None, parent_pid=None, pid=900):
        self.name_value = name
        self.exe_value = exe
        self.parent_value = parent_pid if parent_pid is not None else os.getpid()
        self.pid = pid
        self.terminate_error = None
        self.terminated = False

    @staticmethod
    def _get(value):
        if isinstance(value, Exception):
            raise value
        return value

    def name(self):
        return self._get(self.name_value)

    def exe(self):
        return self._get(self.exe_value)

    def parent(self):
        value = self._get(self.parent_value)
        if value is None or isinstance(value, types.SimpleNamespace):
            return value
        return types.SimpleNamespace(pid=value)

    def terminate(self):
        if self.terminate_error is not None:
            raise self.terminate_error
        self.terminated = True


class RecordingLog:
    def __init__(self):
        self.calls = []

    def _record(self, level, args, kwargs):
        self.calls.append((level, args, kwargs))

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

    def messages(self, level):
        return [str(args[0]) for lvl, args, _ in self.calls if lvl == level and args]

    def has(self, level, fragment):
        return any(fragment in message for message in self.messages(level))


class World:
    """Everything the module touches, built fresh for each test."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.events = []
        self.log = RecordingLog()
        self.script = Script()
        self.popen = FakePopen(self.events)
        self.channels = []
        self.channel_close_error = None
        self.aio_terminate_error = None
        self.aio_terminate_calls = 0
        self.vcruntime_missing = False
        self.windll_calls = []
        self.token_calls = []
        self.tokens = list(FAKE_TOKENS)
        self.call_after = []
        self.call_after_error = None
        self.reaped_with = []
        self.psutil_procs = []
        self.psutil_stubborn = []
        self.psutil_calls = []
        self.executor_calls = []
        self.psutil_iter_error = None
        self.ja_env_calls = []
        self.atexit_registered = []
        self.bin_dir = str(tmp_path / "bin")
        self.base_dir = str(tmp_path / "dengjen")
        self.ja_dir = str(tmp_path / "dengjen" / "dictionaries" / "naist-jdic")
        self.app_dir = str(tmp_path / "nvda")
        self.exe = os.path.join(self.bin_dir, EXE_NAME)
        self.log_path = os.path.join(self.base_dir, "logs", "dengjen-tts-grpc.log")
        self.engine_loop = None
        self._loop_thread = None
        self.globalVars = None
        self.aio = None

    # -- loop
    def start_loop(self):
        loop = asyncio.new_event_loop()
        started = threading.Event()

        def run():
            asyncio.set_event_loop(loop)
            loop.call_soon(started.set)
            loop.run_forever()

        self._loop_thread = threading.Thread(target=run, daemon=True)
        self._loop_thread.start()
        started.wait(5)
        self.engine_loop = loop
        return loop

    def stop_loop(self):
        loop = self.engine_loop
        if loop is not None and self._loop_thread is not None:
            loop.call_soon_threadsafe(loop.stop)
            self._loop_thread.join(5)
            loop.close()

    # -- builders
    def build_modules(self):
        world = self
        module = types.ModuleType

        gv = module("globalVars")
        gv.appDir = self.app_dir
        gv.appArgs = types.SimpleNamespace(configPath=str(self.tmp))
        self.globalVars = gv

        log_handler = module("logHandler")
        log_handler.log = self.log

        wx = module("wx")
        wx.ICON_ERROR = 0x200

        def call_after(func, *args, **kwargs):
            if world.call_after_error is not None:
                raise world.call_after_error
            world.call_after.append((func, args, kwargs))

        wx.CallAfter = call_after
        gui = module("gui")
        gui.messageBox = lambda *a, **k: None
        gui.mainFrame = object()

        aio = module(f"{PKG}.aio")
        aio.ENGINE = types.SimpleNamespace(event_loop=self.engine_loop)
        self.aio = aio

        def terminate():
            world.events.append("aio.terminate")
            world.aio_terminate_calls += 1
            if world.aio_terminate_error is not None:
                raise world.aio_terminate_error

        def to_future(func):
            @functools.wraps(func)
            def wrapper(*args, **kwargs):
                return asyncio.run_coroutine_threadsafe(
                    func(*args, **kwargs), world.engine_loop
                )

            return wrapper

        async def run_in_executor(func, *args):
            world.executor_calls.append((func, args))
            return func(*args)

        aio.terminate = terminate
        aio.asyncio_coroutine_to_concurrent_future = to_future
        aio.run_in_executor = run_in_executor

        const = module(f"{PKG}.const")
        const.DENGJEN_VOICES_BASE_DIR = self.base_dir
        const.DENGJEN_JAPANESE_DICTIONARY_DIR = self.ja_dir

        helpers = module(f"{PKG}.helpers")
        helpers.BIN_DIRECTORY = self.bin_dir
        helpers.import_bundled_library = contextlib.nullcontext

        ja = module(f"{PKG}.japanese_dictionary")

        def engine_environment(directory, env):
            world.ja_env_calls.append((directory, dict(env)))
            return {"DENGJEN_FAKE_JA_DICT": directory}

        ja.engine_environment = engine_environment

        backend_port = module(f"{PKG}.ports.tts_backend")
        for cls in (
            SynthOptions,
            LoadedVoice,
            BackendError,
            BackendUnavailableError,
            VoiceLoadError,
            SynthesisError,
            EngineRestartError,
        ):
            setattr(backend_port, cls.__name__, cls)
        ports = module(f"{PKG}.ports")
        ports.__path__ = []
        ports.tts_backend = backend_port

        adapters = module(f"{PKG}.adapters")
        adapters.__path__ = []
        root = module(PKG)
        root.__path__ = []
        root.aio = aio
        root.const = const
        root.helpers = helpers
        root.japanese_dictionary = ja
        root.ports = ports
        root.adapters = adapters

        grpc = module("grpc")
        grpc_aio = module("grpc.aio")
        grpc.aio = grpc_aio

        def secure_channel(target, credentials, interceptors=None, options=None):
            channel = FakeChannel(world, target, credentials, interceptors, options)
            world.channels.append(channel)
            return channel

        grpc.ssl_channel_credentials = ChannelCredentials
        grpc_aio.secure_channel = secure_channel
        grpc_aio.Metadata = Metadata
        for name in (
            "UnaryUnaryClientInterceptor",
            "UnaryStreamClientInterceptor",
            "StreamUnaryClientInterceptor",
            "StreamStreamClientInterceptor",
        ):
            setattr(grpc_aio, name, type(name, (), {}))

        protos = module(f"{MODULE_NAME}.grpc_protos")
        protos.__path__ = []
        pb2 = module(f"{MODULE_NAME}.grpc_protos.dengjen_grpc_pb2")
        for name in MESSAGE_NAMES:
            setattr(pb2, name, _msg(name))
        pb2_grpc = module(f"{MODULE_NAME}.grpc_protos.dengjen_grpc_pb2_grpc")
        pb2_grpc.DengjenGrpcStub = lambda channel: FakeService(world, channel)
        protos.dengjen_grpc_pb2 = pb2
        protos.dengjen_grpc_pb2_grpc = pb2_grpc

        psutil = module("psutil")

        def process_iter(attrs=None):
            world.psutil_calls.append(("process_iter", attrs))
            if world.psutil_iter_error is not None:
                raise world.psutil_iter_error
            return list(world.psutil_procs)

        def wait_procs(procs, timeout=None):
            world.psutil_calls.append(("wait_procs", list(procs), timeout))
            alive = [p for p in procs if p in world.psutil_stubborn]
            return [p for p in procs if p not in alive], alive

        psutil.process_iter = process_iter
        psutil.wait_procs = wait_procs

        return {
            "globalVars": gv,
            "logHandler": log_handler,
            "wx": wx,
            "gui": gui,
            "grpc": grpc,
            "grpc.aio": grpc_aio,
            "psutil": psutil,
            PKG: root,
            f"{PKG}.adapters": adapters,
            f"{PKG}.aio": aio,
            f"{PKG}.const": const,
            f"{PKG}.helpers": helpers,
            f"{PKG}.japanese_dictionary": ja,
            f"{PKG}.ports": ports,
            f"{PKG}.ports.tts_backend": backend_port,
            f"{MODULE_NAME}.grpc_protos": protos,
            f"{MODULE_NAME}.grpc_protos.dengjen_grpc_pb2": pb2,
            f"{MODULE_NAME}.grpc_protos.dengjen_grpc_pb2_grpc": pb2_grpc,
        }

    def windll(self, name):
        self.windll_calls.append(name)
        if self.vcruntime_missing:
            raise OSError("cannot load library")
        return object()

    def token_urlsafe(self, nbytes=None):
        self.token_calls.append(nbytes)
        return (
            self.tokens.pop(0)
            if self.tokens
            else f"fake-token-{len(self.token_calls):04d}"
        )


def load_module(source):
    """Load the file under test as <dnv>.adapters.dengjen_grpc so its relative imports resolve."""
    spec = importlib.util.spec_from_file_location(
        MODULE_NAME, source, submodule_search_locations=[str(Path(source).parent)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


def drain(async_iterator):
    async def collect():
        return [item async for item in async_iterator]

    return asyncio.run(collect())


def run_synthesize(backend, **overrides):
    args = {
        "backend_voice_id": "fake-voice",
        "text": "hello",
        "rate": None,
        "volume": None,
        "pitch": None,
        "sentence_silence_ms": None,
        "streaming": False,
    }
    args.update(overrides)
    return drain(backend.synthesize(**args))
