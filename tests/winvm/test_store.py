import signal
import stat
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from scripts.winvm import store as store_module
from scripts.winvm.manifest import WinvmError
from scripts.winvm.store import (
    BaseInfo,
    Store,
    delete_base,
    delete_iso,
    delete_run,
    prepare_run,
    promote,
    read_base,
    recover,
    reset_dir,
    session_lock,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="winvm needs a Linux host"
)

REPO = Path(__file__).resolve().parents[2]
INFO = BaseInfo(fingerprint="new", installed=date(2027, 1, 2))


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "winvm")


@pytest.fixture
def qemu_img(monkeypatch):
    calls = []

    def run(argv, *, cwd, **_kwargs):
        calls.append((argv, Path(cwd)))
        (Path(cwd) / "data.qcow2").write_bytes(b"overlay")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(store_module.subprocess, "run", run)
    return calls


def _fill(directory, disk, *, marker=True):
    directory.mkdir(parents=True)
    (directory / "data.qcow2").write_bytes(disk)
    (directory / "windows.vars").write_bytes(b"vars")
    (directory / "windows.mac").write_bytes(b"mac")
    if marker:
        (directory / "windows.boot").touch()


def test_promote_without_boot_marker_fails_and_keeps_the_old_base(store):
    _fill(store.base, b"old")
    _fill(store.building, b"new", marker=False)

    with pytest.raises(WinvmError, match=r"windows\.boot"):
        promote(store, INFO)

    assert (store.base / "data.qcow2").read_bytes() == b"old"


def test_promote_replaces_base_and_leaves_the_disk_read_only(store):
    _fill(store.base, b"old")
    _fill(store.building, b"new")

    promote(store, INFO)

    disk = store.base / "data.qcow2"
    assert disk.read_bytes() == b"new"
    assert stat.S_IMODE(disk.stat().st_mode) == 0o444
    assert read_base(store) == INFO
    assert sorted(path.name for path in store.root.iterdir()) == ["base"]


def test_read_base_is_none_without_a_base(store):
    assert read_base(store) is None


@pytest.mark.parametrize(
    "record",
    [
        "",
        "[]",
        '{"installed": "2026-12-28"}',
        '{"fingerprint": "a", "installed": "x"}',
    ],
    ids=["empty", "not-an-object", "missing-field", "bad-date"],
)
def test_a_damaged_base_record_names_the_repair(store, record):
    store.base.mkdir(parents=True)
    (store.base / "winvm-base.json").write_text(record, encoding="utf-8")

    with pytest.raises(WinvmError, match="winvm-base.json is damaged.*rebuild"):
        read_base(store)


def test_recover_restores_base_after_a_kill_between_the_two_renames(store):
    _fill(store.root / "base.old", b"old")

    recover(store)

    assert (store.base / "data.qcow2").read_bytes() == b"old"
    assert not (store.root / "base.old").exists()


def test_recover_drops_the_old_base_beside_a_new_one(store):
    _fill(store.root / "base.old", b"old")
    _fill(store.base, b"new")

    recover(store)

    assert (store.base / "data.qcow2").read_bytes() == b"new"
    assert not (store.root / "base.old").exists()


def test_prepare_run_copies_state_but_not_disk_or_setup_image(store, qemu_img):
    _fill(store.base, b"base")
    (store.base / "setup.img").write_bytes(b"setup")

    prepare_run(store)

    assert (store.run / "data.qcow2").read_bytes() == b"overlay"
    assert (store.run / "windows.vars").read_bytes() == b"vars"
    assert (store.run / "windows.mac").read_bytes() == b"mac"
    assert (store.run / "windows.boot").exists()
    assert not (store.run / "setup.img").exists()
    assert qemu_img == [
        (
            [
                "qemu-img",
                "create",
                "-q",
                "-f",
                "qcow2",
                "-F",
                "qcow2",
                "-b",
                "../base/data.qcow2",
                "data.qcow2",
            ],
            store.run,
        )
    ]


def test_prepare_run_removes_leftovers_of_an_earlier_run(store, qemu_img):
    _fill(store.base, b"base")
    store.run.mkdir()
    (store.run / "leftover").touch()

    prepare_run(store)

    assert not (store.run / "leftover").exists()


def test_failed_overlay_reports_the_reason(store, monkeypatch):
    _fill(store.base, b"base")
    failed = subprocess.CompletedProcess([], 1, "", "no space left")
    monkeypatch.setattr(
        store_module.subprocess, "run", lambda *_args, **_kwargs: failed
    )

    with pytest.raises(WinvmError, match="no space left"):
        prepare_run(store)


def test_second_lock_is_refused_and_released_after_the_holder_dies(store):
    code = (
        "import sys, time; from pathlib import Path; from scripts.winvm.store import Store, session_lock\n"
        "with session_lock(Store(Path(sys.argv[1]))): print('held', flush=True); time.sleep(60)"
    )
    argv = [sys.executable, "-c", code, str(store.root)]
    with subprocess.Popen(argv, cwd=REPO, stdout=subprocess.PIPE, text=True) as holder:
        assert holder.stdout.readline() == "held\n"
        with pytest.raises(WinvmError, match="another session"), session_lock(store):
            pass
        holder.send_signal(signal.SIGKILL)

    with session_lock(store):
        pass


def test_lock_is_released_after_an_error(store):
    with pytest.raises(RuntimeError), session_lock(store):
        raise RuntimeError

    with session_lock(store):
        pass


def test_reset_dir_empties_a_directory(store):
    _fill(store.building, b"half")

    reset_dir(store.building)

    assert list(store.building.iterdir()) == []


def test_delete_base_keeps_iso_and_cache(store):
    for directory in (
        store.base,
        store.building,
        store.root / "base.old",
        store.iso,
        store.cache,
    ):
        _fill(directory, b"x")

    delete_base(store)

    assert sorted(path.name for path in store.root.iterdir()) == ["cache", "iso"]


def test_deletes_succeed_twice(store):
    _fill(store.run, b"x")
    _fill(store.iso, b"x")

    for _ in range(2):
        delete_run(store)
        delete_iso(store)
        delete_base(store)

    assert list(store.root.iterdir()) == []
