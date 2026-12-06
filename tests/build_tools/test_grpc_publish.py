import os
import re
import subprocess
from pathlib import Path

import pytest

import update_grpc_protos as protos
from tests.build_tools.grpc_support import (
    GRPC,
    NEW_OUTPUTS,
    NEW_PROTO,
    OLD_FILES,
    PB2,
    PROTO,
    PYI,
    RELATIVIZED,
    option,
    snapshot,
)

PUBLISHED = (PROTO, PB2, PYI, GRPC)
UNRELATED = {"notes.txt": b"mine\n", "nested/data.bin": b"\x00\x01"}


class Abort(BaseException):
    pass


def arrange(repo, existing=PUBLISHED):
    for name in set(PUBLISHED) - set(existing):
        (repo.proto_dir / name).unlink()
    (repo.proto_dir / "nested").mkdir()
    for name, content in UNRELATED.items():
        (repo.proto_dir / name).write_bytes(content)
    return snapshot(repo.root)


def break_swap(repo, monkeypatch, name, error, after=False):
    real, destination = Path.replace, (repo.proto_dir / name).resolve()
    pending = [error]

    def replace(self, target):
        if not pending or Path(target).resolve() != destination:
            return real(self, target)
        if after:
            real(self, target)
        raise pending.pop()

    monkeypatch.setattr(Path, "replace", replace)


def assert_rolled_back(repo, capsys, before, error):
    with pytest.raises(type(error)) as raised:
        protos.main()
    assert raised.value is error
    assert snapshot(repo.root) == before
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "existing",
    [PUBLISHED, (), (PROTO, PYI), (PB2, GRPC)],
    ids=["all_exist", "first_run", "proto_and_pyi_exist", "pb2_and_grpc_exist"],
)
@pytest.mark.parametrize("failing", PUBLISHED)
def test_rule077_failed_swap_changes_nothing(
    repo, monkeypatch, capsys, failing, existing
):
    before = arrange(repo, existing)
    error = OSError("disk full")
    break_swap(repo, monkeypatch, failing, error)
    assert_rolled_back(repo, capsys, before, error)


@pytest.mark.parametrize("kind", [KeyboardInterrupt, SystemExit, Abort])
@pytest.mark.parametrize("failing", PUBLISHED)
def test_rule077_interrupted_publish_changes_nothing(
    repo, monkeypatch, capsys, failing, kind
):
    before = arrange(repo)
    error = kind("stop")
    break_swap(repo, monkeypatch, failing, error)
    assert_rolled_back(repo, capsys, before, error)


@pytest.mark.parametrize("existing", [PUBLISHED, ()], ids=["all_exist", "first_run"])
@pytest.mark.parametrize("failing", PUBLISHED)
def test_rule077_interrupt_just_after_a_swap_also_restores_that_file(
    repo, monkeypatch, capsys, failing, existing
):
    before = arrange(repo, existing)
    error = KeyboardInterrupt()
    break_swap(repo, monkeypatch, failing, error, after=True)
    assert_rolled_back(repo, capsys, before, error)


def test_rule077_directory_in_place_of_a_stub_changes_nothing(repo, capsys):
    (repo.proto_dir / PYI).unlink()
    (repo.proto_dir / PYI).mkdir()
    (repo.proto_dir / PYI / "inside.txt").write_bytes(b"inside\n")
    before = snapshot(repo.root)
    with pytest.raises(OSError):
        protos.main()
    assert snapshot(repo.root) == before
    assert capsys.readouterr().out == ""


def test_rule077_success_replaces_all_four_and_nothing_else(repo):
    before = arrange(repo)
    protos.main()
    published = {
        PROTO: NEW_PROTO,
        PB2: NEW_OUTPUTS[PB2],
        PYI: NEW_OUTPUTS[PYI],
        GRPC: RELATIVIZED.replace("\n", os.linesep).encode(),
    }
    prefix = repo.proto_dir.relative_to(repo.root).as_posix()
    changed = {f"{prefix}/{name}": data for name, data in published.items()}
    assert snapshot(repo.root) == {**before, **changed}


def break_restore(monkeypatch, name, error):
    real = Path.replace

    def replace(self, target):
        if self.name == name and "previous" in (self.name, self.parent.name):
            raise error
        return real(self, target)

    monkeypatch.setattr(Path, "replace", replace)


def break_cleanup(monkeypatch):
    real = os.rmdir

    def rmdir(path, *args, **kwargs):
        if Path(path).name.startswith(".staging-"):
            raise PermissionError("locked")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "rmdir", rmdir)


def test_rule077_a_failed_restore_still_restores_the_rest_and_keeps_the_error(
    repo, monkeypatch
):
    arrange(repo)
    error = KeyboardInterrupt()
    break_swap(repo, monkeypatch, GRPC, error)
    break_restore(monkeypatch, PROTO, PermissionError("locked"))
    with pytest.raises(KeyboardInterrupt) as raised:
        protos.main()
    assert raised.value is error
    failure_note, kept_note = error.__notes__
    assert PROTO in failure_note
    assert "locked" in failure_note
    assert (repo.proto_dir / PROTO).read_bytes() == NEW_PROTO
    for name in (PB2, PYI, GRPC):
        assert (repo.proto_dir / name).read_bytes() == OLD_FILES[name]
    [kept] = repo.root.glob(".staging-*")
    assert kept.name in kept_note
    assert (kept / PROTO).read_bytes() == OLD_FILES[PROTO]


def test_rule077_backups_that_cannot_be_kept_do_not_replace_the_publish_error(
    repo, monkeypatch
):
    arrange(repo)
    error = KeyboardInterrupt()
    break_swap(repo, monkeypatch, GRPC, error)
    break_restore(monkeypatch, PROTO, PermissionError("locked"))
    break_restore(monkeypatch, "previous", PermissionError("held"))
    with pytest.raises(KeyboardInterrupt) as raised:
        protos.main()
    assert raised.value is error
    assert "held" in error.__notes__[-1]
    [backup] = repo.root.glob(".staging-*/previous")
    assert str(backup.relative_to(repo.root)) in error.__notes__[-1]
    assert (backup / PROTO).read_bytes() == OLD_FILES[PROTO]


def test_rule077_cleanup_failure_after_a_publish_is_reported_not_raised(
    repo, monkeypatch, capsys
):
    break_cleanup(monkeypatch)
    protos.main()
    assert (repo.proto_dir / PROTO).read_bytes() == NEW_PROTO
    assert ".staging-" in capsys.readouterr().err


def test_rule077_cleanup_failure_does_not_replace_the_publish_error(repo, monkeypatch):
    error = KeyboardInterrupt()
    break_swap(repo, monkeypatch, GRPC, error)
    break_cleanup(monkeypatch)
    with pytest.raises(KeyboardInterrupt) as raised:
        protos.main()
    assert raised.value is error


def assert_staged_in_root(repo):
    [call] = repo.calls
    passed = Path(option(call["argv"], "-I"))
    assert not passed.is_absolute()
    assert re.fullmatch(r"\.staging-[0-9a-f]+", str(passed))
    assert call["include"].parent == repo.root.resolve()
    assert call["proto_dir"] == OLD_FILES
    assert not call["include"].exists()


def test_rule077_staging_is_in_the_repository_root_and_removed_after_success(repo):
    protos.main()
    assert_staged_in_root(repo)


def test_rule077_staging_is_in_the_repository_root_and_removed_after_protoc_fails(
    repo,
):
    repo.protoc(returncode=1)
    with pytest.raises(subprocess.CalledProcessError):
        protos.main()
    assert_staged_in_root(repo)


def test_rule077_staging_is_in_the_repository_root_and_removed_after_publish_fails(
    repo, monkeypatch
):
    break_swap(repo, monkeypatch, GRPC, OSError("disk full"))
    with pytest.raises(OSError):
        protos.main()
    assert_staged_in_root(repo)
