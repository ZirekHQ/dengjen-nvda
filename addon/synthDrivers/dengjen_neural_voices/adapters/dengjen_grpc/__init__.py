"""TTSBackend adapter over the detached dengjen-tts-grpc helper process."""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import ctypes
import os
import re
import subprocess
import sys
import threading
import time
import types
from dataclasses import dataclass, field
from pathlib import Path

import globalVars
from logHandler import log

from ...const import DENGJEN_JAPANESE_DICTIONARY_DIR, DENGJEN_VOICES_BASE_DIR
from ...helpers import BIN_DIRECTORY, import_bundled_library
from ...japanese_dictionary import engine_environment as japanese_dictionary_environment
from ...ports.tts_backend import (
    BackendUnavailableError,
    EngineRestartError,
    LoadedVoice,
    SynthesisError,
    SynthOptions,
    VoiceLoadError,
)

with import_bundled_library():
    import grpc

    from ... import aio
    from .auth import TOKEN_ENVIRONMENT_VARIABLE, client_interceptors, new_token
    from .grpc_protos import dengjen_grpc_pb2 as msgs
    from .grpc_protos.dengjen_grpc_pb2_grpc import DengjenGrpcStub
    from .tls import (
        CERTIFICATE_FILE_ENVIRONMENT_VARIABLES,
        EPHEMERAL_ENVIRONMENT_VARIABLE,
        printed_certificate,
    )
    from .voice_roots import VOICE_ROOTS_ENVIRONMENT_VARIABLE, voice_roots_environment

VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
SERVER_CHECK_TIMEOUT = 15
STARTUP_TIMEOUT = SERVER_CHECK_TIMEOUT + 5
CALL_TIMEOUT = 10
CHANNEL_CLOSE_TIMEOUT = 5
PORT_HANDSHAKE_TIMEOUT = 10
PROCESS_EXIT_TIMEOUT = 3

STATUS_ILLEGAL_INSTRUCTION = 0xC000001D
ESPEAK_INIT_FAILURE = "Failed to initialize eSpeak-ng"
# Only a complete line counts: a half-flushed line can hold a truncated port.
_LISTENING_LINE_RE = re.compile(r"DENGJEN_GRPC_LISTENING port=(\d+)\r?\n")
_EXIT_CODE_HINTS = {
    STATUS_ILLEGAL_INSTRUCTION: (
        "the CPU lacks an instruction set the engine requires"
        " (STATUS_ILLEGAL_INSTRUCTION)"
    ),
}
_RETRY_WARNING = (
    "Dengjen GRPC server was not ready on the first attempt "
    "(it did not report a port or answer the version handshake); "
    "retrying once with a fresh subprocess."
)
_SAVED_NAMES = (
    "DENGJEN_GRPC_SERVER_PORT",
    "GRPC_SERVER_PROCESS",
    "DENGJEN_GRPC_AUTH_TOKEN",
    "DENGJEN_GRPC_TLS_CERT",
)


@dataclass(slots=True)
class _RememberedVoice:
    """A loaded voice and the options set on it, replayed after a restart (RULE-049).

    ``loaded`` is false while the current helper lacks the voice. ``reload`` is
    the reload in flight, which every use of the voice joins.
    """

    path: str
    options: dict = field(default_factory=dict)
    loaded: bool = True
    reload: asyncio.Task | None = None


@dataclass(slots=True)
class _EngineState:
    """Sole owner of the helper process and its channel (RULE-043, 046, 050).

    ``generation`` counts the helpers this add-on has published, each once its
    port is known. ``shutdowns`` counts shutdowns; a launch publishes its helper
    only if none happened since it began. ``lock`` makes shutdown and publishing
    mutually exclusive.
    """

    process: subprocess.Popen | None = None
    port: int | None = None
    token: str | None = None
    certificate: bytes | None = None
    log_handle: object | None = None
    channel: object | None = None
    channel_port: int | None = None
    channel_token: str | None = None
    service: object | None = None
    closing: bool = False
    voices: dict = field(default_factory=dict)
    relaunch: asyncio.Task | None = None
    generation: int = 0
    shutdowns: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def close_log(self):
        handle, self.log_handle = self.log_handle, None
        if handle is not None:
            handle.close()


_STATE = _EngineState()
_STATE_ALIASES = {
    "DENGJEN_GRPC_SERVER_PORT": "port",
    "DENGJEN_GRPC_AUTH_TOKEN": "token",
    "GRPC_SERVER_PROCESS": "process",
    "SERVER_LOG_HANDLE": "log_handle",
    "CHANNEL": "channel",
    "CHANNEL_PORT": "channel_port",
    "CHANNEL_AUTH_TOKEN": "channel_token",
    "DENGJEN_GRPC_SERVICE": "service",
}


def _alias(field):
    return property(
        lambda _module: getattr(_STATE, field),
        lambda _module, value: setattr(_STATE, field, value),
    )


class _AliasedModule(types.ModuleType):
    """Keeps the legacy module-level state names as views of _STATE."""


for _name, _field in _STATE_ALIASES.items():
    setattr(_AliasedModule, _name, _alias(_field))
sys.modules[__name__].__class__ = _AliasedModule


# --- RULE-042: Visual C++ runtime ---------------------------------------------


def _vcruntime_missing():
    try:
        ctypes.WinDLL("vcruntime140_1.dll")
        return False
    except (OSError, AttributeError):
        return True


def _show_vcruntime_warning():
    try:
        import gui
        import wx

        wx.CallAfter(
            gui.messageBox,
            (
                "Dengjen Neural Voices could not start because the "
                "Microsoft Visual C++ 2015-2022 Redistributable (x64) "
                f"is not installed.\n\nDownload and install it from:\n{VC_REDIST_URL}\n\n"
                "Then restart NVDA."
            ),
            "Dengjen: missing dependency",
            style=wx.ICON_ERROR,
            parent=gui.mainFrame,
        )
    except Exception:
        log.exception(
            "Failed to show VC++ redistributable warning dialog", exc_info=True
        )


def _report_missing_vcruntime():
    log.error(
        "Dengjen GRPC server cannot start: vcruntime140_1.dll not found. "
        "The Microsoft Visual C++ 2015-2022 Redistributable (x64) is required. "
        f"Download and install it from {VC_REDIST_URL} then restart NVDA."
    )
    _show_vcruntime_warning()


# --- RULE-044: port handshake --------------------------------------------------


def _describe_exit_code(exit_code):
    hint = _EXIT_CODE_HINTS.get(exit_code & 0xFFFFFFFF)
    return f"{exit_code}; {hint}" if hint else str(exit_code)


def _listening_port(log_path):
    try:
        content = Path(log_path).read_bytes().decode(errors="replace")
    except OSError:
        return None
    match = _LISTENING_LINE_RE.search(content)
    return int(match.group(1)) if match else None


def _raise_if_not_ready(process, deadline, limit):
    exit_code = process.poll()
    if exit_code is not None:
        raise RuntimeError(
            "dengjen-tts-grpc.exe exited before reporting its listening "
            f"port (exit code: {_describe_exit_code(exit_code)})"
        )
    if time.monotonic() >= deadline:
        raise TimeoutError(
            f"dengjen-tts-grpc.exe did not report its listening port within {limit}s"
        )


def _wait_for_listening_port(process, log_path, timeout=None, poll_interval=0.05):
    limit = PORT_HANDSHAKE_TIMEOUT if timeout is None else timeout
    deadline = time.monotonic() + limit
    while (port := _listening_port(log_path)) is None:
        _raise_if_not_ready(process, deadline, limit)
        time.sleep(poll_interval)
    return port


# --- RULE-047: abandoned engine cleanup ---------------------------------------


def _clear_saved_server_state():
    for name in _SAVED_NAMES:
        if hasattr(globalVars, name):
            delattr(globalVars, name)


def _lookup(call):
    try:
        return call()
    except Exception:
        return None


def _matches_grpc_exe(proc, grpc_server_exe):
    name = _lookup(proc.name)
    if not name or "dengjen-tts-grpc" not in name.lower():
        return False
    exe = _lookup(proc.exe)
    if not exe:
        return False
    try:
        return os.path.samefile(exe, grpc_server_exe)
    except (OSError, TypeError):
        return False


def _owned_by_this_process(proc):
    # An in-process NVDA restart keeps the pid but loses globalVars, so our helper is
    # one we failed to reconnect to; another live NVDA (the secure desktop) owns its own.
    parent = _lookup(proc.parent)
    return parent is not None and parent.pid == os.getpid()


def _find_stale_grpc_helpers(psutil, grpc_server_exe):
    return [
        proc
        for proc in psutil.process_iter(attrs=["name", "exe"])
        if _matches_grpc_exe(proc, grpc_server_exe) and _owned_by_this_process(proc)
    ]


def _terminate_stale_grpc_helpers(psutil, processes):
    if not processes:
        return
    for proc in processes:
        try:
            proc.terminate()
        except Exception:
            log.debug(
                "Could not terminate an abandoned Dengjen GRPC helper", exc_info=True
            )
    _, alive = psutil.wait_procs(processes, timeout=PROCESS_EXIT_TIMEOUT)
    if removed := len(processes) - len(alive):
        log.info(f"Removed {removed} abandoned Dengjen GRPC helper process(es)")
    if alive:
        log.warning(
            f"Could not remove {len(alive)} abandoned Dengjen GRPC helper process(es)"
        )


def _reap_stale_grpc_servers(grpc_server_exe):
    try:
        with import_bundled_library():
            import psutil
    except ImportError:
        log.debug(
            "psutil unavailable; skipping abandoned-helper cleanup", exc_info=True
        )
        return
    try:
        stale = _find_stale_grpc_helpers(psutil, grpc_server_exe)
        _terminate_stale_grpc_helpers(psutil, stale)
    except Exception:
        log.exception("Failed while checking for abandoned Dengjen GRPC helpers")


def _saved_server_is_alive():
    # A helper saved by an add-on version without TLS has no certificate to trust.
    if not all(
        hasattr(globalVars, name)
        for name in ("DENGJEN_GRPC_SERVER_PORT", "DENGJEN_GRPC_TLS_CERT")
    ):
        return False
    saved = getattr(globalVars, "GRPC_SERVER_PROCESS", None)
    try:
        return saved is not None and saved.poll() is None
    except OSError:
        log.debug("Could not inspect the saved Dengjen GRPC helper", exc_info=True)
        return False


def _reap_if_needed(grpc_server_exe):
    if _saved_server_is_alive():
        return
    _clear_saved_server_state()
    _reap_stale_grpc_servers(grpc_server_exe)


# --- RULE-043: reuse or launch -------------------------------------------------


def _release_previous_server():
    _STATE.close_log()
    if _STATE.process is not None:
        with contextlib.suppress(subprocess.TimeoutExpired):
            _STATE.process.wait(timeout=0)
        _STATE.process = None


def _nvda_espeak_data_dir():
    return os.path.join(globalVars.appDir, "synthDrivers")


def _with_espeak_hint(message):
    if ESPEAK_INIT_FAILURE not in message:
        return message
    data_dir = os.path.join(_nvda_espeak_data_dir(), "espeak-ng-data")
    return (
        f"{message} NVDA's eSpeak data at {data_dir} may not match "
        "the engine's eSpeak library; update NVDA and this add-on together."
    )


def _server_exe():
    return os.path.join(BIN_DIRECTORY, "dengjen-tts-grpc.exe")


def _engine_environment(token):
    env = os.environ.copy()
    # Inherited values would stop the helper's startup or change which voices it loads.
    for name in (
        *CERTIFICATE_FILE_ENVIRONMENT_VARIABLES,
        "DENGJEN_GRPC_VOICES_DIR",
        "DENGJEN_GRPC_VOICES_CATALOGUE_URL",
        "DENGJEN_GRPC_VOICES_FILES_BASE_URL",
        "DENGJEN_GRPC_VOICES_MODEL_TYPE",
        VOICE_ROOTS_ENVIRONMENT_VARIABLE,
    ):
        env.pop(name, None)
    voices_dir = os.path.join(DENGJEN_VOICES_BASE_DIR, "voices")
    env.update(voice_roots_environment(voices_dir))
    env.update(
        {
            "DENGJEN_VOICES_DIR": voices_dir,
            TOKEN_ENVIRONMENT_VARIABLE: token,
            EPHEMERAL_ENVIRONMENT_VARIABLE: "1",
            "DENGJEN_GRPC_SERVER_PORT": "0",
            "DENGJEN_ESPEAKNG_DATA_DIRECTORY": os.fspath(_nvda_espeak_data_dir()),
            "DENGJEN_GRPC": "info",
        }
    )
    env.update(japanese_dictionary_environment(DENGJEN_JAPANESE_DICTIONARY_DIR, env))
    return env


def _open_for_handover(path):
    with contextlib.ExitStack() as stack:
        handle = stack.enter_context(Path(path).open("wb"))
        stack.pop_all()
        return handle


def _open_server_log():
    path = os.path.join(DENGJEN_VOICES_BASE_DIR, "logs", "dengjen-tts-grpc.log")
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        _STATE.log_handle = _open_for_handover(path)
    except OSError:
        log.exception(
            "Failed to open server log file for writing; cannot confirm the "
            "Dengjen GRPC server's listening port without it.",
            exc_info=True,
        )
        return None
    return path


def _spawn_server(env):
    flags = (
        subprocess.DETACHED_PROCESS
        | subprocess.CREATE_NEW_PROCESS_GROUP
        | subprocess.ABOVE_NORMAL_PRIORITY_CLASS
    )
    try:
        return subprocess.Popen(
            args=_server_exe(),
            cwd=os.fspath(BIN_DIRECTORY),
            env=env,
            creationflags=flags,
            stdout=_STATE.log_handle,
            stderr=subprocess.STDOUT,
        )
    except Exception:
        log.exception(
            "Failed to start Dengjen GRPC server. The synth will not be available.",
            exc_info=True,
        )
        _STATE.close_log()
        return None


def _abandon_unready_server(process):
    try:
        process.kill()
    except Exception:
        log.debug("Failed to kill an unready GRPC server process", exc_info=True)
    if _STATE.process is process:
        _STATE.process = None
        _STATE.port = None
    _STATE.close_log()


def _launch_is_current(shutdowns):
    return not _STATE.closing and _STATE.shutdowns == shutdowns


def _publish_process(process, shutdowns):
    with _STATE.lock:
        if not _launch_is_current(shutdowns):
            return False
        _STATE.process = process
        return True


def _publish_server(process, port, token, certificate, shutdowns):
    with _STATE.lock:
        if not _launch_is_current(shutdowns):
            return False
        _STATE.port = port
        _STATE.token = token
        _STATE.certificate = certificate
        _STATE.generation += 1
        globalVars.DENGJEN_GRPC_SERVER_PORT = port
        globalVars.GRPC_SERVER_PROCESS = process
        globalVars.DENGJEN_GRPC_AUTH_TOKEN = token
        globalVars.DENGJEN_GRPC_TLS_CERT = certificate
        return True


def _await_handshake(process, log_path, token, shutdowns):
    try:
        port = _wait_for_listening_port(process, log_path)
        certificate = printed_certificate(log_path)
    except Exception:
        log.exception(
            "Dengjen GRPC server did not report a listening port; killing it.",
        )
        _abandon_unready_server(process)
        return False
    if _publish_server(process, port, token, certificate, shutdowns):
        return True
    log.info("The add-on shut down while the GRPC server started; killing it.")
    _abandon_unready_server(process)
    return False


def _launch_server():
    shutdowns = _STATE.shutdowns
    token = new_token()
    env = _engine_environment(token)
    log_path = _open_server_log()
    process = None if log_path is None else _spawn_server(env)
    if process is None:
        return False
    if not _publish_process(process, shutdowns):
        log.info("The add-on shut down while the GRPC server spawned; killing it.")
        _abandon_unready_server(process)
        return False
    return _await_handshake(process, log_path, token, shutdowns)


def _adopt_saved_server():
    _STATE.port = globalVars.DENGJEN_GRPC_SERVER_PORT
    _STATE.process = globalVars.GRPC_SERVER_PROCESS
    _STATE.token = getattr(globalVars, "DENGJEN_GRPC_AUTH_TOKEN", None)
    _STATE.certificate = globalVars.DENGJEN_GRPC_TLS_CERT


def start_grpc_server():
    if _saved_server_is_alive():
        _adopt_saved_server()
        return True
    _clear_saved_server_state()
    _release_previous_server()
    if _vcruntime_missing():
        _report_missing_vcruntime()
        return False
    return _launch_server()


# --- RULE-045, 046: channel ----------------------------------------------------


def _channel_interceptors():
    return None if _STATE.token is None else client_interceptors(_STATE.token)


def _channel_is_current(port):
    if _STATE.channel is None:
        return False
    try:
        loop = aio.ENGINE.event_loop
        return (
            getattr(_STATE.channel, "_loop", None) is loop
            and loop.is_running()
            and _STATE.channel_port == port
            and _STATE.channel_token == _STATE.token
        )
    except Exception:
        log.debug("Failed to inspect the existing GRPC channel", exc_info=True)
        return False


async def _close_channel_quietly(channel):
    try:
        await channel.close()
    except Exception:
        log.debug("Failed to close the stale GRPC channel", exc_info=True)


async def _discard_channel():
    channel, _STATE.channel = _STATE.channel, None
    _STATE.channel_port = None
    _STATE.service = None
    if channel is not None:
        await _close_channel_quietly(channel)


def _open_channel(port):
    # The helper binds IPv4 loopback only, and its token must not go through a proxy.
    _STATE.channel = grpc.aio.secure_channel(
        f"127.0.0.1:{port}",
        grpc.ssl_channel_credentials(root_certificates=_STATE.certificate),
        interceptors=_channel_interceptors(),
        options=(("grpc.enable_http_proxy", 0),),
    )
    _STATE.channel_port = port
    _STATE.channel_token = _STATE.token
    _STATE.service = DengjenGrpcStub(_STATE.channel)


def _reopen():
    with _STATE.lock:
        _STATE.closing = False


async def _initialize():
    _reopen()
    await _ensure_engine()


async def _ensure_engine():
    # The loop's default pool, not the aio executor: a blocked option read can hold
    # that executor's only worker while it waits for this recovery.
    await asyncio.get_running_loop().run_in_executor(
        None, _reap_if_needed, _server_exe()
    )
    if not start_grpc_server():
        raise RuntimeError("Failed to start the Dengjen GRPC server")
    if _channel_is_current(_STATE.port):
        return
    await _discard_channel()
    _open_channel(_STATE.port)


initialize = aio.asyncio_coroutine_to_concurrent_future(_initialize)


def close_channel():
    channel, _STATE.channel = _STATE.channel, None
    _STATE.channel_port = None
    _STATE.service = None
    if channel is None:
        return
    loop = aio.ENGINE.event_loop
    if loop is None or not loop.is_running():
        log.debug("Discarding the GRPC channel: its event loop is gone")
        # A grpc.aio channel closes only on its own running loop; drop the coroutine.
        channel.close().close()
        return
    try:
        asyncio.run_coroutine_threadsafe(channel.close(), loop).result(
            timeout=CHANNEL_CLOSE_TIMEOUT
        )
    except Exception:
        log.debug("Failed to close the GRPC channel cleanly", exc_info=True)


# --- RULE-050: shutdown --------------------------------------------------------


def _teardown_transport():
    try:
        close_channel()
        aio.terminate()
    except Exception:
        log.debug("Failed to tear down the GRPC channel or aio loop", exc_info=True)


def _stop_process():
    process = _STATE.process
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=PROCESS_EXIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        log.warning("Dengjen GRPC helper did not exit during shutdown")


def terminate():
    with _STATE.lock:
        _STATE.closing = True
        _STATE.shutdowns += 1
        _STATE.port = None
    try:
        _cancel_relaunch()
        _teardown_transport()
        _stop_process()
    finally:
        _STATE.process = None
        _STATE.voices.clear()
        _clear_saved_server_state()
        _STATE.close_log()


atexit.register(terminate)


# --- RULE-048: readiness check -------------------------------------------------


async def _clear_stale_server_state():
    process, _STATE.process = _STATE.process, None
    _STATE.port = None
    await _discard_channel()
    _clear_saved_server_state()
    if process is not None:
        try:
            process.kill()
        except Exception:
            log.debug("Failed to kill an unready GRPC server process", exc_info=True)
    _STATE.close_log()


async def _check_grpc_server() -> str:
    try:
        async with asyncio.timeout(SERVER_CHECK_TIMEOUT):
            return await get_dengjen_version()
    except Exception:
        await _clear_stale_server_state()
        raise


check_grpc_server = aio.asyncio_coroutine_to_concurrent_future(_check_grpc_server)


async def get_dengjen_version():
    return (await _STATE.service.GetDengjenVersion(msgs.Empty())).version


# --- gRPC calls ----------------------------------------------------------------


async def load_voice(config_path):
    return await _STATE.service.LoadVoice(msgs.VoiceConfigLocation(path=config_path))


async def get_synth_options(voice_id):
    return await _STATE.service.GetSynthesisOptions(msgs.VoiceRef(voice_key=voice_id))


def _to_synth_options(settings):
    return SynthOptions(
        speaker=settings.speaker,
        length_scale=settings.length_scale,
        noise_scale=settings.noise_scale,
        noise_w=settings.noise_w,
        parameters=dict(settings.parameters),
    )


def _settings_request(
    voice_id,
    speaker=None,
    length_scale=None,
    noise_scale=None,
    noise_w=None,
    parameters=None,
):
    return msgs.VoiceSynthesisSettings(
        voice_key=voice_id,
        synthesis_options=msgs.SynthesisSettings(
            speaker=speaker,
            length_scale=length_scale,
            noise_scale=noise_scale,
            noise_w=noise_w,
            parameters=parameters,
        ),
    )


async def set_synth_options(voice_id, **options):
    request = _settings_request(voice_id, **options)
    return await _STATE.service.SetSynthesisOptions(request)


def _prosody(rate, volume, pitch, appended_silence_ms):
    values = (rate, volume, pitch, appended_silence_ms)
    if all(value is None for value in values):
        return None
    return msgs.ProsodyControls(
        rate=rate,
        volume=volume,
        pitch=pitch,
        appended_silence_ms=appended_silence_ms,
    )


async def speak(
    voice_id,
    text,
    rate=None,
    volume=None,
    pitch=None,
    appended_silence_ms=None,
    streaming=False,
):
    request = msgs.SynthesisRequest(
        voice_key=voice_id,
        text=text,
        prosody=_prosody(rate, volume, pitch, appended_silence_ms),
    )
    service = _STATE.service
    stream = (
        service.SynthesizeUtteranceRealtime
        if streaming
        else service.SynthesizeUtterance
    )
    async for response in stream(request):
        yield response


# --- RULE-049: one restart after the engine exits mid-session ------------------


def _engine_exited():
    process = _STATE.process
    try:
        return process is not None and process.poll() is not None
    except OSError:
        return False


def _needs_restart(generation):
    """Whether a call that started on helper ``generation`` failed because it is gone."""
    return generation != _STATE.generation or _engine_exited()


async def _replay_voice(key, voice):
    service = _STATE.service
    info = await service.LoadVoice(msgs.VoiceConfigLocation(path=voice.path))
    if info.voice_key != key:
        raise RuntimeError(f"voice {key} came back as {info.voice_key}")
    if voice.options:
        await service.SetSynthesisOptions(_settings_request(key, **voice.options))
    voice.loaded = True


async def _replay_voice_in_time(key, voice):
    try:
        await asyncio.wait_for(_replay_voice(key, voice), CALL_TIMEOUT)
    except TimeoutError as exc:
        raise TimeoutError(f"Voice {key} did not reload in time") from exc


async def _reload_voice(key, voice):
    loop = asyncio.get_running_loop()
    task = voice.reload
    if task is None or task.done() or task.get_loop() is not loop:
        task = voice.reload = loop.create_task(_replay_voice_in_time(key, voice))
    await asyncio.shield(task)


async def _ensure_voice_loaded(voice_id):
    voice = _STATE.voices.get(voice_id)
    if voice is not None and not voice.loaded:
        await _reload_voice(voice_id, voice)


async def _replay_voices():
    """Reload every remembered voice; one that fails stays remembered, unloaded."""
    for voice in _STATE.voices.values():
        voice.loaded = False
    failures = {}
    for key, voice in dict(_STATE.voices).items():
        try:
            await _reload_voice(key, voice)
        except Exception as exc:
            log.warning(f"Could not restore voice {key}; loading it at next use: {exc}")
            failures[key] = exc
    return failures


async def _relaunch():
    await _ensure_engine()
    return await _replay_voices()


def _relaunch_task(generation):
    """The running relaunch if one is live, else None when ``generation`` is stale."""
    loop = asyncio.get_running_loop()
    task = _STATE.relaunch
    if task is not None and not task.done() and task.get_loop() is loop:
        return task
    if generation != _STATE.generation:
        return None
    task = _STATE.relaunch = loop.create_task(_relaunch())
    return task


def _cancel_relaunch():
    task, _STATE.relaunch = _STATE.relaunch, None
    if task is None or task.done():
        return
    try:
        task.get_loop().call_soon_threadsafe(task.cancel)
    except RuntimeError:
        log.debug("The relaunch loop closed before the relaunch was cancelled")


async def _relaunched(generation):
    """Join the running relaunch, or start one, and return the replay failures by voice.

    Returns no failures when ``generation`` is stale and no relaunch is running.
    Raises ``EngineRestartError`` when no helper could be started.
    """
    try:
        if _STATE.closing:
            raise RuntimeError("the add-on is shutting down")
        task = _relaunch_task(generation)
        # The shield keeps one cancelled caller from cancelling the relaunch the others share.
        return {} if task is None else await asyncio.shield(task)
    except Exception as exc:
        raise EngineRestartError(str(exc)) from exc


async def _recover(voice_id, generation):
    """Serve ``voice_id`` from a helper newer than ``generation``.

    Raises ``EngineRestartError`` when no helper started, and the replay failure
    of ``voice_id`` when the helper could not restore it.
    """
    failures = await _relaunched(generation)
    if voice_id in failures:
        raise failures[voice_id]
    await _ensure_voice_loaded(voice_id)


def _remember_voice(key, config_path):
    _STATE.voices[key] = _RememberedVoice(config_path)


def _remember_options(key, options):
    voice = _STATE.voices.get(key)
    if voice is not None:
        voice.options.update({k: v for k, v in options.items() if v is not None})


async def _restart_engine(cause, voice_id, generation):
    try:
        await _recover(voice_id, generation)
    except EngineRestartError as exc:
        raise EngineRestartError(_with_espeak_hint(str(exc))) from cause
    except Exception as exc:
        raise SynthesisError(_with_espeak_hint(str(exc))) from cause


@aio.asyncio_coroutine_to_concurrent_future
async def _call_restarting_once(voice_id, call):
    """Run ``call`` with ``voice_id`` loaded; retry it once on a relaunched helper."""
    generation = _STATE.generation
    try:
        await _ensure_voice_loaded(voice_id)
        return await asyncio.wait_for(call(), CALL_TIMEOUT)
    except Exception:
        if not _needs_restart(generation):
            raise
        log.warning("Dengjen GRPC server exited; restarting it to retry the call.")
    await _recover(voice_id, generation)
    return await asyncio.wait_for(call(), CALL_TIMEOUT)


def _recovery_budget():
    # Reaping stale helpers, a launch, the replay of each voice, then a reload,
    # a first try and a retry.
    launch = PROCESS_EXIT_TIMEOUT + STARTUP_TIMEOUT
    return launch + CALL_TIMEOUT * (len(_STATE.voices) + 3)


# --- TTSBackend adapter (RULE-048, 049) ----------------------------------------


def _result(call, error_type, timeout, keep=()):
    try:
        return call().result(timeout=timeout)
    except keep:
        raise
    except Exception as exc:
        raise error_type(str(exc)) from exc


def _call(voice_id, call, error_type, keep=()):
    return _result(
        lambda: _call_restarting_once(voice_id, call),
        error_type,
        _recovery_budget(),
        keep,
    )


class DengjenGrpcBackend:
    """Facade over the process-wide helper: one helper serves every driver instance."""

    def initialize(self):
        _result(initialize, BackendUnavailableError, STARTUP_TIMEOUT)

    def check_version(self):
        try:
            return check_grpc_server().result(timeout=STARTUP_TIMEOUT)
        except Exception:
            log.warning(_RETRY_WARNING, exc_info=True)
        return self._relaunch_and_check()

    def _relaunch_and_check(self):
        try:
            initialize().result(timeout=STARTUP_TIMEOUT)
            return check_grpc_server().result(timeout=STARTUP_TIMEOUT)
        except Exception as exc:
            raise BackendUnavailableError(str(exc)) from exc

    def shutdown(self):
        try:
            terminate()
        except Exception as exc:
            raise BackendUnavailableError(str(exc)) from exc

    def load_voice(self, config_path):
        info = _call(None, lambda: load_voice(config_path), VoiceLoadError)
        _remember_voice(info.voice_key, config_path)
        return LoadedVoice(
            backend_voice_id=info.voice_key,
            supports_streaming_output=info.supports_streaming_output,
            sample_rate=info.audio.sample_rate,
            speakers=dict(info.speakers),
            defaults=_to_synth_options(info.synthesis_options),
        )

    def get_synth_options(self, backend_voice_id):
        options = _call(
            backend_voice_id,
            lambda: get_synth_options(backend_voice_id),
            VoiceLoadError,
            EngineRestartError,
        )
        return _to_synth_options(options)

    def set_synth_options(self, backend_voice_id, **kwargs):
        _call(
            backend_voice_id,
            lambda: set_synth_options(backend_voice_id, **kwargs),
            VoiceLoadError,
            EngineRestartError,
        )
        _remember_options(backend_voice_id, kwargs)

    async def synthesize(
        self,
        backend_voice_id,
        text,
        rate,
        volume,
        pitch,
        sentence_silence_ms,
        streaming,
    ):
        request = {
            "voice_id": backend_voice_id,
            "text": text,
            "rate": rate,
            "volume": volume,
            "pitch": pitch,
            "appended_silence_ms": sentence_silence_ms,
            "streaming": streaming,
        }
        generation = _STATE.generation
        delivered = restarted = False
        while True:
            try:
                await _ensure_voice_loaded(backend_voice_id)
                async for response in speak(**request):
                    delivered = True
                    yield response.audio_bytes
                return
            except Exception as exc:
                if delivered or restarted or not _needs_restart(generation):
                    raise SynthesisError(_with_espeak_hint(str(exc))) from exc
                restarted = True
                await _restart_engine(exc, backend_voice_id, generation)
