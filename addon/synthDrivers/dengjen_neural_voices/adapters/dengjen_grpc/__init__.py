import asyncio
import atexit
import contextlib
import ctypes
import os
import re
import subprocess
import time
from pathlib import Path

import globalVars
from logHandler import log

VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"


def _vcruntime_missing():
    """Return True if vcruntime140_1.dll cannot be loaded.

    dengjen-tts-grpc.exe is built with MSVC and needs the Visual C++ 2015-2022
    Redistributable (x64). On fresh Windows installs without it, Popen
    succeeds but the child process exits immediately with a missing-DLL
    dialog the user never sees from inside NVDA; the addon then logs the
    misleading 'Connection refused' from the failing gRPC channel.

    Use ctypes.WinDLL to ask Windows directly — it respects the standard
    DLL search path, so this is more reliable than checking a fixed
    System32 location.
    """
    try:
        ctypes.WinDLL("vcruntime140_1.dll")
        return False
    except (OSError, AttributeError):
        return True


def _show_vcruntime_warning():
    """Defer a user-facing wx messageBox about the missing VC++ redistributable.

    Imports of wx and gui are local so this module stays importable from
    contexts (tests, headless tooling) where the NVDA GUI isn't available.
    """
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


from ...const import DENGJEN_JAPANESE_DICTIONARY_DIR, DENGJEN_VOICES_BASE_DIR
from ...helpers import BIN_DIRECTORY, import_bundled_library
from ...japanese_dictionary import engine_environment as japanese_dictionary_environment
from ...ports.tts_backend import (
    BackendUnavailableError,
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


DENGJEN_GRPC_SERVER_PORT = None
DENGJEN_GRPC_AUTH_TOKEN = None
GRPC_SERVER_PROCESS = None
SERVER_LOG_HANDLE = None
CHANNEL = None
CHANNEL_PORT = None
CHANNEL_AUTH_TOKEN = None
DENGJEN_GRPC_SERVICE = None
LOADED_VOICES = {}
RELAUNCH_TASK = None
SERVER_CHECK_TIMEOUT = 15


STARTUP_TIMEOUT = SERVER_CHECK_TIMEOUT + 5
CALL_TIMEOUT = 10
CHANNEL_CLOSE_TIMEOUT = 5
PORT_HANDSHAKE_TIMEOUT = 10
PROCESS_EXIT_TIMEOUT = 3


_LISTENING_LINE_RE = re.compile(r"DENGJEN_GRPC_LISTENING port=(\d+)\r?\n")

STATUS_ILLEGAL_INSTRUCTION = 0xC000001D
_EXIT_CODE_HINTS = {
    STATUS_ILLEGAL_INSTRUCTION: (
        "the CPU lacks an instruction set the engine requires"
        " (STATUS_ILLEGAL_INSTRUCTION)"
    ),
}


def _describe_exit_code(exit_code):
    """Return the exit code, with a cause when it maps to a known NT status."""
    hint = _EXIT_CODE_HINTS.get(exit_code & 0xFFFFFFFF)
    return f"{exit_code}; {hint}" if hint else str(exit_code)


def _wait_for_listening_port(process, log_path, timeout=None, poll_interval=0.05):
    """Poll the server's log file for its handshake line and return the port.

    Requires the trailing newline in the match so a line still being
    flushed mid-write can't be read as a complete, truncated port number.
    """
    if timeout is None:
        timeout = PORT_HANDSHAKE_TIMEOUT
    deadline = time.monotonic() + timeout
    while True:
        try:
            with open(log_path, "rb") as log_file:
                content = log_file.read().decode(errors="replace")
        except OSError:
            content = ""
        match = _LISTENING_LINE_RE.search(content)
        if match:
            return int(match.group(1))
        exit_code = process.poll()
        if exit_code is not None:
            raise RuntimeError(
                "dengjen-tts-grpc.exe exited before reporting its listening "
                f"port (exit code: {_describe_exit_code(exit_code)})"
            )
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"dengjen-tts-grpc.exe did not report its listening port "
                f"within {timeout}s"
            )
        time.sleep(poll_interval)


def _clear_saved_server_state():
    for name in (
        "DENGJEN_GRPC_SERVER_PORT",
        "GRPC_SERVER_PROCESS",
        "DENGJEN_GRPC_AUTH_TOKEN",
    ):
        if hasattr(globalVars, name):
            delattr(globalVars, name)


def _matches_grpc_exe(proc, grpc_server_exe):
    """Best-effort match: a process can exit or become inaccessible between
    enumeration and inspection, so any lookup failure here just means "not
    a match" rather than aborting the scan."""
    try:
        name = proc.name()
    except Exception:
        return False
    if not name or "dengjen-tts-grpc" not in name.lower():
        return False
    try:
        exe = proc.exe()
    except Exception:
        return False
    if not exe:
        return False
    try:
        return os.path.samefile(exe, grpc_server_exe)
    except (OSError, TypeError):
        return False


def _owned_by_this_process(proc):
    """DETACHED_PROCESS keeps the Windows parent-process link. An NVDA
    in-process restart reuses the OS pid but drops this module's
    globalVars-backed state, so a same-path helper still parented by our
    own pid is one start_grpc_server() failed to reconnect to; one parented
    by another still-live NVDA process (e.g. the secure desktop instance)
    must be left alone.
    """
    try:
        parent = proc.parent()
    except Exception:
        return False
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
    removed_count = len(processes) - len(alive)
    if removed_count:
        log.info(f"Removed {removed_count} abandoned Dengjen GRPC helper process(es)")
    if alive:
        # On Windows, terminate() and kill() both call TerminateProcess. A
        # second attempt cannot improve the result, so report and continue.
        log.warning(
            f"Could not remove {len(alive)} abandoned Dengjen GRPC helper process(es)"
        )


def _reap_stale_grpc_servers(grpc_server_exe):
    """Recovery for a helper left running after a failed local shutdown --
    most commonly an NVDA in-process restart, which reuses the OS pid but
    drops this module's globalVars-backed state. Must never make the
    synthesizer unavailable in an otherwise healthy NVDA session, so any
    failure here -- including psutil being unavailable -- is logged and
    swallowed rather than raised.
    """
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
    if not hasattr(globalVars, "DENGJEN_GRPC_SERVER_PORT"):
        return False
    saved_process = getattr(globalVars, "GRPC_SERVER_PROCESS", None)
    try:
        return saved_process is not None and saved_process.poll() is None
    except OSError:
        log.debug("Could not inspect the saved Dengjen GRPC helper", exc_info=True)
        return False


def _reap_if_needed(grpc_server_exe):
    """Run off the aio loop thread by initialize(), before start_grpc_server()
    decides whether to reuse the saved helper or spawn a replacement.

    Skipped entirely when the saved helper is still alive -- there is
    nothing stale to look for, and it avoids running the system-wide
    psutil scan on every single call.
    """
    if _saved_server_is_alive():
        return
    _clear_saved_server_state()
    _reap_stale_grpc_servers(grpc_server_exe)


def _release_previous_server():
    global GRPC_SERVER_PROCESS, SERVER_LOG_HANDLE
    if SERVER_LOG_HANDLE is not None:
        SERVER_LOG_HANDLE.close()
        SERVER_LOG_HANDLE = None
    if GRPC_SERVER_PROCESS is not None:
        with contextlib.suppress(subprocess.TimeoutExpired):
            GRPC_SERVER_PROCESS.wait(timeout=0)
        GRPC_SERVER_PROCESS = None


ESPEAK_INIT_FAILURE = "Failed to initialize eSpeak-ng"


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


def start_grpc_server():
    global GRPC_SERVER_PROCESS, DENGJEN_GRPC_SERVER_PORT, SERVER_LOG_HANDLE
    global DENGJEN_GRPC_AUTH_TOKEN
    if _saved_server_is_alive():
        DENGJEN_GRPC_SERVER_PORT = globalVars.DENGJEN_GRPC_SERVER_PORT
        GRPC_SERVER_PROCESS = globalVars.GRPC_SERVER_PROCESS
        DENGJEN_GRPC_AUTH_TOKEN = getattr(globalVars, "DENGJEN_GRPC_AUTH_TOKEN", None)
        return True
    _clear_saved_server_state()
    _release_previous_server()
    if _vcruntime_missing():
        log.error(
            "Dengjen GRPC server cannot start: vcruntime140_1.dll not found. "
            "The Microsoft Visual C++ 2015-2022 Redistributable (x64) is required. "
            f"Download and install it from {VC_REDIST_URL} then restart NVDA."
        )
        _show_vcruntime_warning()
        return False
    grpc_server_exe = os.path.join(BIN_DIRECTORY, "dengjen-tts-grpc.exe")
    nvda_espeak_dir = _nvda_espeak_data_dir()
    token = new_token()
    env = os.environ.copy()
    env.update(
        {
            TOKEN_ENVIRONMENT_VARIABLE: token,
            "DENGJEN_GRPC_SERVER_PORT": "0",
            "DENGJEN_ESPEAKNG_DATA_DIRECTORY": os.fspath(nvda_espeak_dir),
            "DENGJEN_GRPC": "info",
        }
    )
    env.update(japanese_dictionary_environment(DENGJEN_JAPANESE_DICTIONARY_DIR, env))
    creationflags = (
        subprocess.DETACHED_PROCESS
        | subprocess.CREATE_NEW_PROCESS_GROUP
        | subprocess.ABOVE_NORMAL_PRIORITY_CLASS
    )
    try:
        server_log_file = os.path.join(
            DENGJEN_VOICES_BASE_DIR, "logs", "dengjen-tts-grpc.log"
        )
        Path(server_log_file).parent.mkdir(parents=True, exist_ok=True)
        server_stdout = SERVER_LOG_HANDLE = open(server_log_file, "wb")  # noqa: SIM115
    except OSError:
        log.exception(
            "Failed to open server log file for writing; cannot confirm the "
            "Dengjen GRPC server's listening port without it.",
            exc_info=True,
        )
        return False
    try:
        GRPC_SERVER_PROCESS = subprocess.Popen(
            args=grpc_server_exe,
            cwd=os.fspath(BIN_DIRECTORY),
            env=env,
            creationflags=creationflags,
            stdout=server_stdout,
            stderr=subprocess.STDOUT,
        )
    except Exception:
        log.exception(
            "Failed to start Dengjen GRPC server. The synth will not be available.",
            exc_info=True,
        )
        if SERVER_LOG_HANDLE is not None:
            SERVER_LOG_HANDLE.close()
            SERVER_LOG_HANDLE = None
        return False
    try:
        DENGJEN_GRPC_SERVER_PORT = _wait_for_listening_port(
            GRPC_SERVER_PROCESS, server_log_file
        )
    except Exception:
        log.exception(
            "Dengjen GRPC server did not report a listening port; killing it.",
        )
        try:
            GRPC_SERVER_PROCESS.kill()
        except Exception:
            log.debug("Failed to kill an unready GRPC server process", exc_info=True)
        GRPC_SERVER_PROCESS = None
        DENGJEN_GRPC_SERVER_PORT = None
        if SERVER_LOG_HANDLE is not None:
            SERVER_LOG_HANDLE.close()
            SERVER_LOG_HANDLE = None
        return False
    DENGJEN_GRPC_AUTH_TOKEN = token
    globalVars.DENGJEN_GRPC_SERVER_PORT = DENGJEN_GRPC_SERVER_PORT
    globalVars.GRPC_SERVER_PROCESS = GRPC_SERVER_PROCESS
    globalVars.DENGJEN_GRPC_AUTH_TOKEN = token
    return True


def _channel_interceptors():
    if DENGJEN_GRPC_AUTH_TOKEN is None:
        return None
    return client_interceptors(DENGJEN_GRPC_AUTH_TOKEN)


async def _ensure_engine():
    global CHANNEL, CHANNEL_PORT, CHANNEL_AUTH_TOKEN, DENGJEN_GRPC_SERVICE
    grpc_server_exe = os.path.join(BIN_DIRECTORY, "dengjen-tts-grpc.exe")
    await aio.run_in_executor(_reap_if_needed, grpc_server_exe)
    if not start_grpc_server():
        raise RuntimeError("Failed to start the Dengjen GRPC server")
    port = DENGJEN_GRPC_SERVER_PORT
    if CHANNEL is not None:
        try:
            # grpc.aio binds a channel to the loop that created it, so a channel
            # outliving its loop has to be replaced rather than reused. A new
            # helper has a new token, and the OS may reuse its port number, so the
            # token decides whether the channel still belongs to this helper.
            channel_loop = getattr(CHANNEL, "_loop", None)
            if (
                channel_loop is aio.ENGINE.event_loop
                and aio.ENGINE.event_loop.is_running()
                and CHANNEL_PORT == port
                and CHANNEL_AUTH_TOKEN == DENGJEN_GRPC_AUTH_TOKEN
            ):
                return
        except Exception:
            log.debug("Failed to inspect the existing GRPC channel", exc_info=True)
        try:
            await CHANNEL.close()
        except Exception:
            log.debug("Failed to close the stale GRPC channel", exc_info=True)
        CHANNEL = None
        CHANNEL_PORT = None
        DENGJEN_GRPC_SERVICE = None
    # The helper binds IPv4 loopback only, and its token must not go through a proxy.
    CHANNEL = grpc.aio.insecure_channel(
        f"127.0.0.1:{port}",
        interceptors=_channel_interceptors(),
        options=(("grpc.enable_http_proxy", 0),),
    )
    CHANNEL_PORT = port
    CHANNEL_AUTH_TOKEN = DENGJEN_GRPC_AUTH_TOKEN
    DENGJEN_GRPC_SERVICE = DengjenGrpcStub(CHANNEL)


initialize = aio.asyncio_coroutine_to_concurrent_future(_ensure_engine)


def close_channel():
    """Close the aio channel on the loop that owns it.

    Channel.close() is a coroutine whose internals walk the running loop's
    task set, so it cannot be driven from another thread or a stopped loop.
    """
    global CHANNEL, CHANNEL_PORT, DENGJEN_GRPC_SERVICE
    if CHANNEL is None:
        CHANNEL_PORT = None
        DENGJEN_GRPC_SERVICE = None
        return
    channel, CHANNEL = CHANNEL, None
    CHANNEL_PORT = None
    DENGJEN_GRPC_SERVICE = None
    loop = aio.ENGINE.event_loop
    if loop is None or not loop.is_running():
        log.debug("Discarding the GRPC channel: its event loop is gone")
        channel.close().close()
        return
    try:
        asyncio.run_coroutine_threadsafe(channel.close(), loop).result(
            timeout=CHANNEL_CLOSE_TIMEOUT
        )
    except Exception:
        log.debug("Failed to close the GRPC channel cleanly", exc_info=True)


@atexit.register
def terminate():
    global GRPC_SERVER_PROCESS, DENGJEN_GRPC_SERVER_PORT, SERVER_LOG_HANDLE
    DENGJEN_GRPC_SERVER_PORT = None
    LOADED_VOICES.clear()
    try:
        # Isolated from the process-kill below: a failure here must not skip
        # it and leave the helper running with its state already cleared --
        # the exact abandoned-helper condition this module reaps for.
        try:
            _cancel_relaunch()
            close_channel()
            aio.terminate()
        except Exception:
            log.debug("Failed to tear down the GRPC channel or aio loop", exc_info=True)
        if GRPC_SERVER_PROCESS is not None and GRPC_SERVER_PROCESS.poll() is None:
            GRPC_SERVER_PROCESS.terminate()
            try:
                GRPC_SERVER_PROCESS.wait(timeout=PROCESS_EXIT_TIMEOUT)
            except subprocess.TimeoutExpired:
                log.warning("Dengjen GRPC helper did not exit during shutdown")
    finally:
        GRPC_SERVER_PROCESS = None
        _clear_saved_server_state()
        if SERVER_LOG_HANDLE is not None:
            SERVER_LOG_HANDLE.close()
            SERVER_LOG_HANDLE = None


async def _clear_stale_server_state():
    """Drop cached server/port/channel state after a failed readiness check.

    start_grpc_server() caches the confirmed process and port in
    globalVars once the server has bound and reported its port -- but a
    server that was healthy at that point can still crash or hang later.
    Without this, every later start_grpc_server() call would keep reusing
    that same now-dead process and port forever, since its cache check
    only looks at presence, not health.

    Also clears CHANNEL/CHANNEL_PORT/DENGJEN_GRPC_SERVICE: initialize()
    reuses a cached CHANNEL outright when its loop and CHANNEL_PORT both
    still match -- leaving those set would have every later RPC call
    reconnect to the dead port's channel even after a fresh subprocess
    starts on a new one.

    Called from check_grpc_server() -- the one place that actually
    confirms the server is alive -- whenever that confirmation fails, so
    the next initialize() call opens a fresh channel to a freshly spawned
    subprocess instead. Awaits the channel's own close() directly (rather
    than close_channel()'s thread-hop) because this always runs on the aio
    loop already -- close_channel()'s run_coroutine_threadsafe().result()
    would deadlock waiting on the very loop it's called from.
    """
    global \
        GRPC_SERVER_PROCESS, \
        DENGJEN_GRPC_SERVER_PORT, \
        SERVER_LOG_HANDLE, \
        CHANNEL, \
        CHANNEL_PORT, \
        DENGJEN_GRPC_SERVICE
    process, GRPC_SERVER_PROCESS = GRPC_SERVER_PROCESS, None
    DENGJEN_GRPC_SERVER_PORT = None
    CHANNEL_PORT = None
    DENGJEN_GRPC_SERVICE = None
    channel, CHANNEL = CHANNEL, None
    if channel is not None:
        try:
            await channel.close()
        except Exception:
            log.debug("Failed to close the stale GRPC channel", exc_info=True)
    if hasattr(globalVars, "DENGJEN_GRPC_SERVER_PORT"):
        del globalVars.DENGJEN_GRPC_SERVER_PORT
    if hasattr(globalVars, "GRPC_SERVER_PROCESS"):
        del globalVars.GRPC_SERVER_PROCESS
    if process is not None:
        try:
            process.kill()
        except Exception:
            log.debug("Failed to kill an unready GRPC server process", exc_info=True)
    if SERVER_LOG_HANDLE is not None:
        SERVER_LOG_HANDLE.close()
        SERVER_LOG_HANDLE = None


@aio.asyncio_coroutine_to_concurrent_future
async def check_grpc_server() -> str:
    try:
        async with asyncio.timeout(SERVER_CHECK_TIMEOUT):
            return await get_dengjen_version()
    except Exception:
        await _clear_stale_server_state()
        raise


async def get_dengjen_version():
    resp = await DENGJEN_GRPC_SERVICE.GetDengjenVersion(msgs.Empty())
    return resp.version


@aio.asyncio_coroutine_to_concurrent_future
async def load_voice(config_path):
    req = msgs.VoiceConfigLocation(path=config_path)
    return await DENGJEN_GRPC_SERVICE.LoadVoice(req)


@aio.asyncio_coroutine_to_concurrent_future
async def get_synth_options(voice_id):
    req = msgs.VoiceRef(voice_key=voice_id)
    return await DENGJEN_GRPC_SERVICE.GetSynthesisOptions(req)


def _synthesis_settings(speaker, length_scale, noise_scale, noise_w, parameters):
    return msgs.SynthesisSettings(
        speaker=speaker,
        length_scale=length_scale,
        noise_scale=noise_scale,
        noise_w=noise_w,
        parameters=parameters,
    )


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
        synthesis_options=_synthesis_settings(
            speaker, length_scale, noise_scale, noise_w, parameters
        ),
    )


@aio.asyncio_coroutine_to_concurrent_future
async def set_synth_options(voice_id, **options):
    req = _settings_request(voice_id, **options)
    return await DENGJEN_GRPC_SERVICE.SetSynthesisOptions(req)


def _remember_voice(voice_key, config_path):
    LOADED_VOICES[voice_key] = {"path": config_path, "options": {}}


def _remember_options(voice_key, options):
    voice = LOADED_VOICES.get(voice_key)
    if voice is not None:
        voice["options"].update({k: v for k, v in options.items() if v is not None})


def _engine_exited():
    try:
        return (
            GRPC_SERVER_PROCESS is not None and GRPC_SERVER_PROCESS.poll() is not None
        )
    except OSError:
        return False


async def _replay_voice(voice_key, voice):
    info = await DENGJEN_GRPC_SERVICE.LoadVoice(
        msgs.VoiceConfigLocation(path=voice["path"])
    )
    if info.voice_key != voice_key:
        raise RuntimeError(f"voice {voice_key} came back as {info.voice_key}")
    if voice["options"]:
        request = _settings_request(voice_key, **voice["options"])
        await DENGJEN_GRPC_SERVICE.SetSynthesisOptions(request)


async def _replay_voices():
    """Reload each remembered voice; forget the ones that cannot be restored.

    Returns the failure of each voice that could not be restored, by key.
    """
    failures = {}
    for voice_key, voice in dict(LOADED_VOICES).items():
        try:
            await _replay_voice(voice_key, voice)
        except Exception as exc:
            log.warning(f"Could not restore voice {voice_key}: {exc}")
            LOADED_VOICES.pop(voice_key, None)
            failures[voice_key] = exc
    return failures


async def _relaunch():
    await _ensure_engine()
    return await _replay_voices()


def _relaunch_task():
    global RELAUNCH_TASK
    loop = asyncio.get_running_loop()
    task = RELAUNCH_TASK
    if task is None or task.done() or task.get_loop() is not loop:
        RELAUNCH_TASK = loop.create_task(_relaunch())
    return RELAUNCH_TASK


async def _recover(voice_id):
    """Join the running relaunch, or start one.

    A second relaunch started while one runs would reap the first one's helper.
    Shielded so that one cancelled caller cannot cancel the relaunch the others
    share or leave voices unloaded on the new helper.
    Returns the failure of ``voice_id`` itself, or None.
    """
    failures = await asyncio.shield(_relaunch_task())
    return failures.get(voice_id)


def _cancel_relaunch():
    global RELAUNCH_TASK
    task, RELAUNCH_TASK = RELAUNCH_TASK, None
    if task is None or task.done():
        return
    try:
        task.get_loop().call_soon_threadsafe(task.cancel)
    except RuntimeError:
        log.debug("The relaunch loop closed before the relaunch was cancelled")


async def _restart_engine(cause, voice_id):
    """Relaunch the helper and reload the remembered voices onto it."""
    try:
        failure = await _recover(voice_id)
    except Exception as exc:
        failure = exc
    if failure is not None:
        raise SynthesisError(_with_espeak_hint(str(failure))) from cause


@aio.asyncio_coroutine_to_concurrent_future
async def restart_engine():
    await _recover(None)


def _load_voice_restarting_once(config_path):
    try:
        return load_voice(config_path).result(timeout=CALL_TIMEOUT)
    except Exception:
        if not _engine_exited():
            raise
        log.warning("Dengjen GRPC server exited; restarting it to load the voice.")
    restart_engine().result(timeout=STARTUP_TIMEOUT + CALL_TIMEOUT * len(LOADED_VOICES))
    return load_voice(config_path).result(timeout=CALL_TIMEOUT)


async def speak(
    voice_id,
    text,
    rate=None,
    volume=None,
    pitch=None,
    appended_silence_ms=None,
    streaming=False,
):
    speech_args = None
    if any(v is not None for v in (rate, volume, pitch, appended_silence_ms)):
        speech_args = msgs.ProsodyControls(
            rate=rate,
            volume=volume,
            pitch=pitch,
            appended_silence_ms=appended_silence_ms,
        )
    utterance = msgs.SynthesisRequest(
        voice_key=voice_id,
        text=text,
        prosody=speech_args,
    )
    if streaming:
        stream = DENGJEN_GRPC_SERVICE.SynthesizeUtteranceRealtime
    else:
        stream = DENGJEN_GRPC_SERVICE.SynthesizeUtterance
    async for ret in stream(utterance):
        yield ret


async def bench(n=10000):
    initialize()
    t0 = time.perf_counter()
    for _ in range(n):
        await get_dengjen_version()
    return time.perf_counter() - t0


class DengjenGrpcBackend:
    """TTSBackend adapter over this module's process-wide gRPC client state.

    A thin facade: the gRPC channel and dengjen-tts-grpc.exe subprocess are
    genuinely process-wide resources (one subprocess for the whole NVDA
    process, regardless of how many SynthDriver instances come and go), so
    this class delegates to the module-level functions/globals above rather
    than duplicating that state per instance.
    """

    def initialize(self):
        try:
            initialize().result(timeout=STARTUP_TIMEOUT)
        except Exception as exc:
            raise BackendUnavailableError(str(exc)) from exc

    def check_version(self):
        try:
            return check_grpc_server().result(timeout=STARTUP_TIMEOUT)
        except Exception:
            log.warning(
                "Dengjen GRPC server was not ready on the first attempt "
                "(it did not report a port or answer the version handshake); "
                "retrying once with a fresh subprocess.",
                exc_info=True,
            )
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
        try:
            info = _load_voice_restarting_once(config_path)
        except Exception as exc:
            raise VoiceLoadError(str(exc)) from exc
        _remember_voice(info.voice_key, config_path)
        return LoadedVoice(
            backend_voice_id=info.voice_key,
            supports_streaming_output=info.supports_streaming_output,
            sample_rate=info.audio.sample_rate,
            speakers=dict(info.speakers),
            defaults=_to_synth_options(info.synthesis_options),
        )

    def get_synth_options(self, backend_voice_id):
        try:
            opts = get_synth_options(backend_voice_id).result(timeout=CALL_TIMEOUT)
        except Exception as exc:
            raise VoiceLoadError(str(exc)) from exc
        return _to_synth_options(opts)

    def set_synth_options(self, backend_voice_id, **kwargs):
        try:
            set_synth_options(backend_voice_id, **kwargs).result(timeout=CALL_TIMEOUT)
        except Exception as exc:
            raise VoiceLoadError(str(exc)) from exc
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
        delivered = restarted = False
        while True:
            try:
                async for ret in speak(**request):
                    delivered = True
                    yield ret.audio_bytes
                return
            except Exception as exc:
                if delivered or restarted or not _engine_exited():
                    raise SynthesisError(_with_espeak_hint(str(exc))) from exc
                restarted = True
                await _restart_engine(exc, backend_voice_id)
