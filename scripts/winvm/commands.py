"""The commands of the disposable Windows guest."""

import re
import shutil
import signal
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from scripts.winvm import container, downloads, jobs, preflight, suites
from scripts.winvm.container import Mode
from scripts.winvm.manifest import (
    WINVM_DIR,
    Age,
    Manifest,
    WinvmError,
    age,
    fingerprint,
)
from scripts.winvm.store import (
    BaseInfo,
    Store,
    delete_base,
    delete_building,
    delete_iso,
    delete_run,
    delete_share,
    prepare_run,
    promote,
    read_base,
    recover,
    reset_dir,
    session_lock,
)

READY_S = 300
INSTALL_S = 3600
CHECK_S = 600
POWER_OFF_S = 300
READY_SCRIPT = "@exit /b 0\n"
CHECK_SCRIPT = r"""@echo off
reg query HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System /v EnableLUA | findstr 0x1 || exit /b 11
whoami /groups | findstr S-1-16-8192 || exit /b 12
query session | findstr console | findstr Active || exit /b 13
C:\venv\Scripts\python.exe -c "import wx, pytest, nvda_testkit" || exit /b 14
reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v EditionID | findstr Eval || exit /b 15
shutdown /s /t 120 || exit /b 16
exit /b 0
"""


@dataclass(frozen=True)
class Context:
    manifest: Manifest
    fingerprint: str
    store: Store
    repo: Path
    today: date
    cpu: str = ""


def up(ctx: Context) -> None:
    with _session(ctx):
        if container.running_mode() is Mode.UP:
            _say("the guest already runs")
            return
        _discard_run(ctx)
        if read_base(ctx.store) is None:
            _build(ctx)
        _check_base(ctx)
        preflight.check_host(ctx.store, Mode.UP)
        try:
            code = _run_job(ctx, Mode.UP, READY_SCRIPT, (), READY_S)
            if code:
                raise WinvmError(f"the guest's first job ended with code {code}")
        except BaseException:
            _discard_run(ctx)
            raise
        _say("the guest is ready: http://127.0.0.1:8006")


def test(ctx: Context, suite_name: str, extra: Sequence[str]) -> int:
    suite = suites.SUITES[suite_name]
    with _session(ctx):
        _clear_orphan(ctx)
        if read_base(ctx.store) is None:
            raise WinvmError("there is no base; run `rebuild` first")
        _check_base(ctx)
        preflight.check_host(ctx.store, Mode.TEST)
        if suite.latency:
            preflight.check_cpu_pressure()
        files = _pack_source(ctx, suite, extra)
        try:
            code = _run_job(ctx, Mode.TEST, suites.JOB_SCRIPT, files, suite.timeout_s)
        finally:
            _discard_run(ctx)
    if code in suites.SETUP_CODES:
        raise WinvmError(f"the guest could not prepare the tests (code {code})")
    return code if 0 <= code <= 255 else 1


def down(ctx: Context) -> None:
    with _session(ctx):
        _discard_run(ctx)


def rebuild(ctx: Context) -> None:
    with _session(ctx):
        _clear_orphan(ctx)
        _build(ctx)


def destroy(ctx: Context, iso: bool) -> None:
    with _session(ctx):
        _discard_run(ctx)
        delete_share(ctx.store)
        delete_base(ctx.store)
        _log_path(ctx).unlink(missing_ok=True)
        if iso:
            delete_iso(ctx.store)


@contextmanager
def _session(ctx: Context) -> Iterator[None]:
    with session_lock(ctx.store):
        recover(ctx.store)
        yield


def _clear_orphan(ctx: Context) -> None:
    """Remove a dead session's guest, but refuse an `up` guest; a live session would hold the lock."""
    if container.running_mode() is Mode.UP:
        raise WinvmError("a guest started with `up` is running; run `down` first")
    _discard_run(ctx)


def _discard_run(ctx: Context) -> None:
    """Remove the guest and every disk except the base."""
    with _stop_signals_deferred():
        container.kill()
        delete_run(ctx.store)
        delete_building(ctx.store)


@contextmanager
def _stop_signals_deferred() -> Iterator[None]:
    """Let the body finish, then deliver the first stop signal that arrived meanwhile."""
    received: list[int] = []
    active = _active_stop_handlers()
    for number in active:
        signal.signal(number, lambda arrived, _frame: received.append(arrived))
    try:
        yield
    except (WinvmError, OSError) as error:
        if received:
            _say(f"the cleanup failed: {error}")
        raise
    finally:
        for number, handler in active.items():
            signal.signal(number, handler)
        if received:
            signal.raise_signal(received[0])


def _active_stop_handlers() -> dict[int, Any]:
    numbers = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    handlers = {number: signal.getsignal(number) for number in numbers}
    # A recorded SIGHUP that `nohup` ignores would hide a later SIGTERM.
    return {n: found for n, found in handlers.items() if found != signal.SIG_IGN}


def _check_base(ctx: Context) -> None:
    info = read_base(ctx.store)
    if info is None or info.fingerprint != fingerprint():
        raise WinvmError("the base was built from other inputs; run `rebuild`")
    state = age(info.installed, ctx.today, ctx.manifest)
    days = (ctx.today - info.installed).days
    if state is Age.EXPIRED:
        raise WinvmError(
            f"the base is {days} days old and its evaluation period ends; run `rebuild`"
        )
    if state is Age.WARN:
        _say(
            f"the base is {days} days old and stops working on day {ctx.manifest.refuse_day}; run `rebuild` soon"
        )


def _run_job(
    ctx: Context, mode: Mode, script: str, files: Sequence[Path], timeout_s: float
) -> int:
    if mode is not Mode.BUILD:
        prepare_run(ctx.store)
    _log_path(ctx).unlink(missing_ok=True)
    job_id = jobs.submit(ctx.store, script, files)
    container.start(
        container.run_args(ctx.manifest, ctx.store, mode, install=False, cpu=ctx.cpu)
    )
    code = jobs.wait(ctx.store, job_id, timeout_s, container.is_running)
    jobs.copy_log(ctx.store, job_id, _log_path(ctx))
    if mode is Mode.TEST or code:
        print(_log_path(ctx).read_text(encoding="utf-8", errors="replace"), flush=True)
    return code


def _pack_source(ctx: Context, suite: suites.Suite, extra: Sequence[str]) -> list[Path]:
    outbox = ctx.store.cache / "outbox"
    reset_dir(outbox)
    archive, arguments = outbox / "src.zip", outbox / "args.txt"
    bundle = suites.build_bundle(ctx.repo)
    suites.write_archive(ctx.repo, suites.source_files(ctx.repo, bundle), archive)
    arguments.write_text(suites.pytest_args(suite, extra), encoding="utf-8")
    return [archive, arguments]


def _build(ctx: Context) -> None:
    preflight.check_host(ctx.store, Mode.BUILD)
    _collect_inputs(ctx)
    if fingerprint() != ctx.fingerprint:
        raise WinvmError("a tracked input changed during the build; run it again")
    try:
        _install(ctx)
        _verify(ctx)
        promote(ctx.store, BaseInfo(ctx.fingerprint, ctx.today))
    finally:
        _discard_run(ctx)
    _say("the base is ready")


def _collect_inputs(ctx: Context) -> None:
    _say("checking downloads")
    downloads.fetch(ctx.manifest.iso, ctx.store.iso)
    installers = [
        downloads.fetch(item, ctx.store.cache / "installers")
        for item in ctx.manifest.installers
    ]
    wheels = ctx.store.cache / "wheels"
    downloads.fetch_wheels(WINVM_DIR / "guest" / "requirements.lock", wheels)
    oem = ctx.store.cache / "oem"
    reset_dir(oem)
    for path in (*(WINVM_DIR / "guest").iterdir(), *installers):
        shutil.copy(path, oem)
    shutil.copytree(wheels, oem / "wheels")
    # cmd.exe can miss a `goto` label in a file with Unix line endings.
    script = (oem / "install.bat").read_bytes().replace(b"\r\n", b"\n")
    (oem / "install.bat").write_bytes(script.replace(b"\n", b"\r\n"))


def _install(ctx: Context) -> None:
    _say("installing Windows; this takes about 15 minutes")
    reset_dir(ctx.store.building)
    _log_path(ctx).unlink(missing_ok=True)
    jobs.clear_share(ctx.store)
    container.start(
        container.run_args(ctx.manifest, ctx.store, Mode.BUILD, install=True)
    )
    result = ctx.store.share / "provision.result"
    jobs.wait_for(result, INSTALL_S, container.is_running)
    log = jobs.read_result(ctx.store.share / "provision.log", jobs.LOG_LIMIT)
    _log_path(ctx).write_bytes(log)
    outcome = jobs.read_result(result, 64).decode(errors="replace").strip()
    if outcome != "OK":
        raise WinvmError(f"provisioning ended with {outcome!r}; see {_log_path(ctx)}")
    _warn_missing_certificates(log.decode(errors="replace"))
    container.await_power_off(POWER_OFF_S)


def _warn_missing_certificates(log: str) -> None:
    hosts = re.findall(r"^NO CONTACT (\S+)", log, re.MULTILINE)
    if hosts:
        _say(
            f"the base is without root certificates for {', '.join(hosts)}; tests that download may fail until a `rebuild` with a network"
        )


def _verify(ctx: Context) -> None:
    _say("checking the new base")
    code = _run_job(ctx, Mode.BUILD, CHECK_SCRIPT, (), CHECK_S)
    if code:
        raise WinvmError(f"the new base failed its check with code {code}")
    container.await_power_off(POWER_OFF_S)


def _log_path(ctx: Context) -> Path:
    return ctx.store.root / "last.log"


def _say(message: str) -> None:
    print(f"winvm: {message}", file=sys.stderr, flush=True)
