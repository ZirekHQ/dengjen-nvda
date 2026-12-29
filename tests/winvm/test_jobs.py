import os
import sys

import pytest

from scripts.winvm import jobs
from scripts.winvm.jobs import copy_log, submit, wait
from scripts.winvm.manifest import WinvmError
from scripts.winvm.store import Store

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="winvm needs a Linux host"
)

JOB = "0123456789abcdef"


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    store.share.mkdir()
    return store


def _running():
    return True


def test_submit_hands_over_script_and_files_under_a_new_id(store, tmp_path):
    source = tmp_path / "src.zip"
    source.write_bytes(b"zip")

    first = submit(store, "echo one\nexit /b 0\n", [source])
    second = submit(store, "echo two\n")

    assert first != second
    assert (store.share / "job.id").read_text() == second
    assert (store.share / "job.cmd").read_bytes() == b"echo two\r\n"
    assert not (store.share / "src.zip").exists()


def test_id_is_written_after_script_and_files(store, tmp_path, monkeypatch):
    source = tmp_path / "src.zip"
    source.write_bytes(b"zip")
    present = []
    monkeypatch.setattr(
        jobs.secrets,
        "token_hex",
        lambda _size: present.extend(os.listdir(store.share)) or JOB,
    )

    submit(store, "echo\n", [source])

    assert sorted(present) == ["job.cmd", "src.zip"]


def test_submit_keeps_the_mounted_directory(store):
    before = store.share.stat().st_ino

    submit(store, "echo\n")

    assert store.share.stat().st_ino == before


def test_wait_returns_the_guest_exit_code(store):
    (store.share / f"exit.{JOB}").write_bytes(b"7\r\n")

    assert wait(store, JOB, 1, _running) == 7


def test_exit_code_written_just_before_the_guest_stopped_counts(store):
    def stops():
        (store.share / f"exit.{JOB}").write_bytes(b"0\r\n")
        return False

    assert wait(store, JOB, 1, stops) == 0


def test_exit_file_of_another_job_is_ignored(store):
    (store.share / "exit.fedcba9876543210").write_bytes(b"0\r\n")

    with pytest.raises(WinvmError, match="time"):
        wait(store, JOB, 0.1, _running)


def test_guest_that_stops_without_an_exit_file_is_a_failure(store):
    with pytest.raises(WinvmError, match="stopped"):
        wait(store, JOB, 60, lambda: False)


def _link(path):
    target = path.parent / "target"
    target.write_bytes(b"0")
    path.symlink_to(target)


@pytest.mark.parametrize(
    "create",
    [
        _link,
        lambda path: path.mkdir(),
        lambda path: os.mkfifo(path),
        lambda path: path.write_bytes(b"0" * 100),
        lambda path: path.write_bytes(b"ok"),
        lambda path: path.write_bytes(b""),
    ],
    ids=["link", "directory", "pipe", "oversized", "text", "empty"],
)
def test_untrusted_exit_file_is_a_failure(store, create):
    create(store.share / f"exit.{JOB}")

    with pytest.raises(WinvmError, match="exit"):
        wait(store, JOB, 1, _running)


def test_copy_log_refuses_a_link(store, tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("private")
    (store.share / f"job.{JOB}.log").symlink_to(secret)

    with pytest.raises(WinvmError, match="log"):
        copy_log(store, JOB, tmp_path / "out.log")

    assert not (tmp_path / "out.log").exists()


def test_copy_log_keeps_the_guest_bytes(store, tmp_path):
    (store.share / f"job.{JOB}.log").write_bytes(b"line\r\n\xff")

    copy_log(store, JOB, tmp_path / "out.log")

    assert (tmp_path / "out.log").read_bytes() == b"line\r\n\xff"
