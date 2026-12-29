import signal
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from scripts.winvm import commands
from scripts.winvm.__main__ import main
from scripts.winvm.commands import Context, destroy, down, rebuild, up
from scripts.winvm.commands import test as run_suite
from scripts.winvm.container import Mode
from scripts.winvm.manifest import WinvmError, fingerprint, load
from scripts.winvm.store import BaseInfo, Store, promote, read_base

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="winvm needs a Linux host"
)

TODAY = date(2027, 3, 1)


class FakeGuest:
    """Docker and Windows in one: it answers jobs in the share like the real runner."""

    def __init__(self, store):
        self.store = store
        self.mode = None
        self.started = []
        self.start_args = []
        self.scripts = []
        self.exit_code = 0
        self.check_code = 0
        self.provision = "OK"
        self.provision_log = "provision details"
        self.crashes = False
        self.start_error = None
        self.power_off_error = None
        self.leaves_marker = True
        self.dead_container = False

    def start(self, args):
        if self.mode or self.dead_container:
            raise WinvmError("the container name is already in use")
        self.dead_container = bool(self.start_error or self.crashes)
        if self.start_error:
            raise WinvmError(self.start_error)
        self.mode = Mode(
            next(arg for arg in args if arg.startswith("dengjen-winvm.mode=")).split(
                "="
            )[1]
        )
        self.started.append(self.mode)
        self.start_args.append(args)
        if any(arg.endswith(":/custom.iso:ro") for arg in args):
            self._install()
        elif self.crashes:
            self.mode = None
        else:
            self._work()

    def _install(self):
        assert list(self.store.building.iterdir()) == []
        (self.store.building / "data.qcow2").write_bytes(b"new")
        if self.leaves_marker:
            (self.store.building / "windows.boot").touch()
        (self.store.share / "provision.log").write_text(self.provision_log)
        (self.store.share / "provision.result").write_text(self.provision)

    def _work(self):
        job = (self.store.share / "job.id").read_text()
        self.scripts.append((self.store.share / "job.cmd").read_text())
        code = self.check_code if self.mode is Mode.BUILD else self.exit_code
        (self.store.share / f"job.{job}.log").write_bytes(b"guest output\r\n")
        (self.store.share / f"exit.{job}").write_text(str(code))

    def running_mode(self):
        return self.mode

    def is_running(self):
        return self.mode is not None

    def kill(self):
        self.mode = None
        self.dead_container = False

    def await_power_off(self, _timeout_s):
        if self.power_off_error:
            raise WinvmError(self.power_off_error)
        self.mode = None


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "winvm")


@pytest.fixture
def ctx(store, tmp_path):
    return Context(
        manifest=load(),
        fingerprint=fingerprint(),
        store=store,
        repo=tmp_path / "repo",
        today=TODAY,
    )


@pytest.fixture
def guest(store, monkeypatch, tmp_path):
    fake = FakeGuest(store)
    for name in ("start", "running_mode", "is_running", "kill", "await_power_off"):
        monkeypatch.setattr(commands.container, name, getattr(fake, name))

    def fetch(download, dest):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / download.name).write_bytes(b"download")
        return dest / download.name

    def fetch_wheels(_lock, dest):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "one.whl").write_bytes(b"wheel")

    def prepare_run(target):
        target.run.mkdir()

    bundle = tmp_path / "repo" / "a.nvda-addon"
    bundle.parent.mkdir()
    bundle.write_bytes(b"bundle")
    monkeypatch.setattr(commands.downloads, "fetch", fetch)
    monkeypatch.setattr(commands.downloads, "fetch_wheels", fetch_wheels)
    monkeypatch.setattr(commands, "prepare_run", prepare_run)
    monkeypatch.setattr(commands.preflight, "check_host", lambda *_args: None)
    monkeypatch.setattr(commands.preflight, "check_cpu_pressure", lambda: None)
    monkeypatch.setattr(commands.suites, "build_bundle", lambda _repo: bundle)
    monkeypatch.setattr(commands.suites, "source_files", lambda _repo, built: [built])
    return fake


def _install_base(store, *, days_old=0, print_=None, disk=b"old"):
    store.building.mkdir(parents=True)
    (store.building / "data.qcow2").write_bytes(disk)
    (store.building / "windows.boot").touch()
    promote(store, BaseInfo(print_ or fingerprint(), TODAY - timedelta(days=days_old)))


@pytest.fixture
def base(store):
    _install_base(store)


def test_up_twice_starts_one_guest(ctx, guest, base):
    up(ctx)
    up(ctx)

    assert guest.started == [Mode.UP]
    assert guest.mode is Mode.UP


def test_up_builds_a_missing_base(ctx, guest):
    up(ctx)

    assert guest.started == [Mode.BUILD, Mode.BUILD, Mode.UP]
    assert read_base(ctx.store) == BaseInfo(fingerprint(), TODAY)


def test_up_that_never_becomes_ready_leaves_nothing_behind(ctx, guest, base):
    guest.crashes = True

    with pytest.raises(WinvmError):
        up(ctx)

    assert not ctx.store.run.exists()


def test_a_suite_runs_on_the_chosen_processor_model(ctx, guest, base):
    run_suite(replace(ctx, cpu="Nehalem"), "unit", [])

    assert "CPU_MODEL=Nehalem" in guest.start_args[-1]


def test_test_refuses_a_missing_base(ctx, guest):
    with pytest.raises(WinvmError, match="rebuild"):
        run_suite(ctx, "unit", [])

    assert guest.started == []


@pytest.mark.parametrize(
    ("days", "print_"), [(85, None), (0, "other")], ids=["expired", "changed-inputs"]
)
@pytest.mark.parametrize(
    "command", [up, lambda ctx: run_suite(ctx, "unit", [])], ids=["up", "test"]
)
def test_run_refuses_an_outdated_base_and_deletes_nothing(
    ctx, guest, days, print_, command
):
    _install_base(ctx.store, days_old=days, print_=print_)

    with pytest.raises(WinvmError, match="rebuild"):
        command(ctx)

    assert guest.started == []
    assert (ctx.store.base / "data.qcow2").read_bytes() == b"old"


def test_ageing_base_warns_and_runs(ctx, guest, capsys):
    _install_base(ctx.store, days_old=75)

    assert run_suite(ctx, "unit", []) == 0
    assert "75 days" in capsys.readouterr().err


def test_test_refuses_while_an_up_guest_runs_and_does_not_stop_it(ctx, guest, base):
    guest.mode = Mode.UP

    with pytest.raises(WinvmError, match="down"):
        run_suite(ctx, "unit", [])

    assert guest.mode is Mode.UP


@pytest.mark.parametrize("mode", [Mode.TEST, Mode.BUILD])
def test_test_replaces_the_guest_of_a_dead_session(ctx, guest, base, mode):
    guest.mode = mode

    assert run_suite(ctx, "unit", []) == 0
    assert guest.started == [Mode.TEST]


@pytest.mark.parametrize(
    ("guest_code", "code"), [(0, 0), (1, 1), (5, 5), (256, 1), (-1073741819, 1)]
)
def test_test_returns_the_suite_result_and_cleans_up(
    ctx, guest, base, capsys, guest_code, code
):
    guest.exit_code = guest_code

    assert run_suite(ctx, "unit", ["-k", "x"]) == code
    assert "guest output" in capsys.readouterr().out
    assert guest.mode is None
    assert not ctx.store.run.exists()


def test_guest_gets_the_archive_and_the_arguments(ctx, guest, base):
    run_suite(ctx, "gui", ["-k", "a or b"])

    assert (ctx.store.share / "args.txt").read_text() == "tests_gui/\n-k\na or b\n"
    assert (ctx.store.share / "src.zip").stat().st_size > 0


@pytest.mark.parametrize(
    ("suite", "checked"), [("latency", True), ("contract", True), ("unit", False)]
)
def test_only_latency_suites_need_a_quiet_host(
    ctx, guest, base, monkeypatch, suite, checked
):
    def busy():
        raise WinvmError("busy")

    monkeypatch.setattr(commands.preflight, "check_cpu_pressure", busy)

    if checked:
        with pytest.raises(WinvmError, match="busy"):
            run_suite(ctx, suite, [])
    else:
        assert run_suite(ctx, suite, []) == 0


def test_cleanup_after_a_guest_crash(ctx, guest, base):
    guest.crashes = True

    with pytest.raises(WinvmError, match="stopped"):
        run_suite(ctx, "unit", [])

    assert not guest.dead_container
    assert not ctx.store.run.exists()


@pytest.mark.parametrize("command", [rebuild, lambda ctx: run_suite(ctx, "unit", [])])
def test_unfinished_job_leaves_no_older_log(ctx, guest, base, command):
    (ctx.store.root / "last.log").write_text("2000 passed")
    guest.start_error = "port is already allocated"

    with pytest.raises(WinvmError):
        command(ctx)

    assert not (ctx.store.root / "last.log").exists()


@pytest.mark.parametrize("code", [90, 91, 92, 93])
def test_guest_setup_failure_is_not_a_pytest_result(ctx, guest, base, code):
    guest.exit_code = code

    with pytest.raises(WinvmError, match=f"code {code}"):
        run_suite(ctx, "unit", [])

    assert guest.mode is None


def test_cleanup_after_a_failed_start(ctx, guest, base):
    guest.start_error = "port is already allocated"

    with pytest.raises(WinvmError, match="port is already allocated"):
        run_suite(ctx, "unit", [])

    assert not guest.dead_container
    assert not ctx.store.run.exists()


def test_unreachable_docker_leaves_no_run_directory(ctx, guest, base, monkeypatch):
    def unreachable():
        raise WinvmError("cannot connect to the Docker daemon")

    monkeypatch.setattr(commands.container, "running_mode", unreachable)

    with pytest.raises(WinvmError, match="daemon"):
        run_suite(ctx, "unit", [])

    assert not ctx.store.run.exists()


def test_rebuild_replaces_the_base(ctx, guest, base):
    rebuild(ctx)

    assert (ctx.store.base / "data.qcow2").read_bytes() == b"new"
    assert guest.mode is None


def test_inputs_edited_during_the_install_do_not_change_the_stamp(
    ctx, guest, monkeypatch
):
    def start(args):
        monkeypatch.setattr(commands, "fingerprint", lambda: "edited")
        guest.start(args)

    monkeypatch.setattr(commands.container, "start", start)

    rebuild(ctx)

    assert read_base(ctx.store).fingerprint == ctx.fingerprint


def test_inputs_edited_before_the_install_stop_the_rebuild(
    ctx, guest, base, monkeypatch
):
    monkeypatch.setattr(commands, "fingerprint", lambda: "edited")

    with pytest.raises(WinvmError, match="changed"):
        rebuild(ctx)

    assert guest.started == []
    assert (ctx.store.base / "data.qcow2").read_bytes() == b"old"


def test_guest_scripts_reach_windows_with_windows_line_endings(ctx, guest):
    rebuild(ctx)

    oem = ctx.store.cache / "oem"
    script = (oem / "install.bat").read_bytes()
    assert script.count(b"\n") == script.count(b"\r\n") > 0
    assert {path.name for path in oem.iterdir()} == {
        "install.bat",
        "runner.ps1",
        "requirements.lock",
        "python-setup.exe",
        "vc_redist.x64.exe",
        "wheels",
    }


@pytest.mark.parametrize(
    ("problem", "value"),
    [
        ("provision", "FAIL venv"),
        ("check_code", 12),
        ("leaves_marker", False),
        ("power_off_error", "not clean"),
        ("start_error", "no image"),
    ],
)
def test_failed_rebuild_keeps_the_old_base(ctx, guest, base, problem, value):
    setattr(guest, problem, value)

    with pytest.raises(WinvmError):
        rebuild(ctx)

    assert (ctx.store.base / "data.qcow2").read_bytes() == b"old"
    assert not ctx.store.building.exists()
    assert guest.mode is None


@pytest.mark.parametrize("command", [up, down, lambda ctx: run_suite(ctx, "unit", [])])
def test_next_command_deletes_the_disk_of_a_killed_rebuild(ctx, guest, base, command):
    ctx.store.building.mkdir()
    guest.mode = Mode.BUILD

    command(ctx)

    assert not ctx.store.building.exists()


def test_failed_download_keeps_the_old_base(ctx, guest, base, monkeypatch):
    def fail(download, _dest):
        raise WinvmError(f"{download.name}: wrong checksum")

    monkeypatch.setattr(commands.downloads, "fetch", fail)

    with pytest.raises(WinvmError, match="checksum"):
        rebuild(ctx)

    assert guest.started == []
    assert (ctx.store.base / "data.qcow2").read_bytes() == b"old"


def test_failed_provisioning_names_the_step_and_keeps_the_log(ctx, guest):
    guest.provision = "FAIL venv"

    with pytest.raises(WinvmError, match="FAIL venv"):
        rebuild(ctx)

    assert (ctx.store.root / "last.log").read_text() == "provision details"


@pytest.mark.parametrize(
    ("log", "warned"),
    [
        ("contacted github.com\r\nNO CONTACT pypi.org timed out\r\n", True),
        ("contacted github.com\r\ncontacted pypi.org\r\n", False),
    ],
)
def test_base_built_offline_warns_about_certificates(ctx, guest, capsys, log, warned):
    guest.provision_log = log

    rebuild(ctx)

    message = "without root certificates for pypi.org"
    assert (message in capsys.readouterr().err) is warned


def test_interrupted_install_is_not_reused(ctx, guest):
    ctx.store.building.mkdir(parents=True)
    (ctx.store.building / "windows.boot").touch()

    rebuild(ctx)

    assert (ctx.store.base / "data.qcow2").read_bytes() == b"new"


def test_rebuild_refuses_while_an_up_guest_runs(ctx, guest, base):
    guest.mode = Mode.UP

    with pytest.raises(WinvmError, match="down"):
        rebuild(ctx)

    assert guest.mode is Mode.UP


def test_down_twice_stops_the_guest_and_keeps_the_base(ctx, guest, base):
    up(ctx)

    down(ctx)
    down(ctx)

    assert guest.mode is None
    assert not ctx.store.run.exists()
    assert read_base(ctx.store)


@pytest.fixture
def stop_handler():
    """Install a stop signal's handler for one test."""
    before = {}

    def install(number, handler):
        before.setdefault(number, signal.getsignal(number))
        signal.signal(number, handler)

    yield install
    for number, handler in before.items():
        signal.signal(number, handler)


def _signal_during_kill(guest, monkeypatch, *numbers):
    def kill():
        for number in numbers:
            signal.raise_signal(number)
        guest.kill()

    monkeypatch.setattr(commands.container, "kill", kill)


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP", "SIGINT"])
def test_stop_signal_during_the_cleanup_takes_effect_after_it(
    ctx, guest, base, monkeypatch, stop_handler, name
):
    number = getattr(signal, name)
    stop_handler(number, lambda received, _frame: sys.exit(128 + received))
    _signal_during_kill(guest, monkeypatch, number)
    ctx.store.run.mkdir()
    guest.mode = Mode.TEST

    with pytest.raises(SystemExit) as stopped:
        down(ctx)

    assert stopped.value.code == 128 + number
    assert guest.mode is None
    assert not ctx.store.run.exists()


def test_closed_terminal_under_nohup_does_not_hide_a_later_stop(
    ctx, guest, base, monkeypatch, stop_handler
):
    stop_handler(signal.SIGHUP, signal.SIG_IGN)
    stop_handler(signal.SIGTERM, lambda received, _frame: sys.exit(128 + received))
    _signal_during_kill(guest, monkeypatch, signal.SIGHUP, signal.SIGTERM)

    with pytest.raises(SystemExit) as stopped:
        down(ctx)

    assert stopped.value.code == 128 + signal.SIGTERM
    assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN


def test_stop_signal_does_not_hide_a_failed_cleanup(
    ctx, base, monkeypatch, stop_handler, capsys
):
    def kill():
        signal.raise_signal(signal.SIGTERM)
        raise WinvmError("docker rm did not answer")

    stop_handler(signal.SIGTERM, lambda received, _frame: sys.exit(128 + received))
    monkeypatch.setattr(commands.container, "kill", kill)

    with pytest.raises(SystemExit) as stopped:
        down(ctx)

    assert stopped.value.code == 128 + signal.SIGTERM
    assert "winvm: the cleanup failed: docker rm did not answer" in (
        capsys.readouterr().err
    )


def test_destroy_reports_a_share_it_cannot_remove(ctx, guest, base, monkeypatch):
    ctx.store.share.mkdir()

    def refuse(path, **options):
        if not options.get("ignore_errors"):
            raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr("shutil.rmtree", refuse)

    with pytest.raises(PermissionError, match=r"/share'$"):
        destroy(ctx, iso=False)


@pytest.mark.parametrize(
    ("iso", "left"), [(False, {"cache", "iso", "lock"}), (True, {"cache", "lock"})]
)
def test_destroy_twice_keeps_the_iso_unless_asked(ctx, guest, iso, left):
    rebuild(ctx)
    run_suite(ctx, "unit", [])

    destroy(ctx, iso)
    destroy(ctx, iso)

    assert {path.name for path in ctx.store.root.iterdir()} == left


def test_expected_errors_exit_2_without_a_traceback(
    guest, monkeypatch, capsys, tmp_path
):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert main(["test", "unit"]) == 2

    error = capsys.readouterr().err
    assert error.startswith("winvm: ")
    assert "Traceback" not in error


@pytest.mark.parametrize(
    ("argv", "code"),
    [(["down"], 0), (["destroy"], 0), (["test", "unit"], 2), (["rebuild"], 2)],
    ids=lambda value: value[0] if isinstance(value, list) else None,
)
def test_only_cleanup_works_without_readable_guest_files(
    guest, monkeypatch, capsys, tmp_path, argv, code
):
    def unreadable():
        raise PermissionError(13, "Permission denied", "install.bat")

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr("scripts.winvm.__main__.fingerprint", unreadable)

    assert main(argv) == code
    assert ("Permission denied" in capsys.readouterr().err) is bool(code)


def test_host_failure_is_not_a_failed_test(monkeypatch, capsys):
    def full_disk(*_args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(commands, "test", full_disk)

    assert main(["test", "unit"]) == 2
    assert "No space left on device" in capsys.readouterr().err


def test_command_line_passes_pytest_options_through(guest, base, monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(
        commands, "test", lambda _ctx, suite, extra: seen.append((suite, extra)) or 5
    )

    assert main(["test", "e2e", "-k", "voice", "-x"]) == 5
    assert seen == [("e2e", ["-k", "voice", "-x"])]


def test_other_commands_reject_unknown_options(guest):
    with pytest.raises(SystemExit) as stopped:
        main(["down", "--iso"])

    assert stopped.value.code == 2
