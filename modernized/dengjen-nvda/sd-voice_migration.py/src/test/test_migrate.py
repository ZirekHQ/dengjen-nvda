import os
import sys

import pytest
from support import (
    OLD_ADDON,
    SKIPPED_MESSAGE,
    addon,
    fail_every_rename,
    fail_rename,
    failed_message,
    left_in_place_message,
    make_dangling_link,
    migrated_message,
    new_piper,
    old_piper,
    tree,
    write,
    write_voice,
)


def migrate(vm, nvda):
    return vm.migrate_voices_directory(str(nvda.config), addons=[])


def test_rule070_moves_everything_when_the_new_folder_is_absent(vm, nvda):
    write_voice(old_piper(nvda.config), "amy", b"\x00amy\r\n")
    write(nvda.config / "sonata" / "notes.txt", b"notes")
    (nvda.config / "sonata" / "empty").mkdir()

    assert migrate(vm, nvda) is True

    assert tree(nvda.config) == {
        "dengjen": None,
        "dengjen/empty": None,
        "dengjen/notes.txt": b"notes",
        "dengjen/voices": None,
        "dengjen/voices/piper": None,
        "dengjen/voices/piper/amy": None,
        "dengjen/voices/piper/amy/model.onnx": b"\x00amy\r\n",
    }
    assert nvda.log.calls == [("info", (migrated_message(nvda.config),), {})]


def test_rule070_content_is_renamed_not_copied(vm, nvda):
    voice = write_voice(old_piper(nvda.config), "amy")
    inode = os.stat(voice / "model.onnx").st_ino

    migrate(vm, nvda)

    moved = new_piper(nvda.config) / "amy" / "model.onnx"
    assert os.stat(moved).st_ino == inode


def test_rule070_empty_old_folder_counts_as_migrated(vm, nvda):
    (nvda.config / "sonata").mkdir()

    assert migrate(vm, nvda) is True

    assert tree(nvda.config) == {"dengjen": None}
    assert nvda.log.calls == [("info", (migrated_message(nvda.config),), {})]


@pytest.mark.parametrize("old_is_a_file", [False, True])
def test_rule070_without_an_old_folder_nothing_happens(vm, nvda, old_is_a_file):
    if old_is_a_file:
        write(nvda.config / "sonata", b"file")
    before = tree(nvda.config)

    assert vm.migrate_voices_directory(str(nvda.config)) is False

    assert tree(nvda.config) == before
    assert nvda.addon_queries == 0
    assert nvda.log.calls == []


def test_rule070_installed_old_addon_blocks_the_move(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    before = tree(nvda.config)

    result = vm.migrate_voices_directory(str(nvda.config), addons=[addon()])

    assert result is False
    assert tree(nvda.config) == before
    assert nvda.log.calls == [("debug", (SKIPPED_MESSAGE,), {})]


def test_rule070_old_addon_pending_removal_does_not_block(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")

    result = vm.migrate_voices_directory(
        str(nvda.config), addons=[addon(isPendingRemove=True)]
    )

    assert result is True
    assert not (nvda.config / "sonata").exists()


def test_rule070_default_arguments_use_nvda_config_and_addons(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    nvda.addons = [addon(OLD_ADDON)]

    assert vm.migrate_voices_directory() is False
    nvda.addons = []
    assert vm.migrate_voices_directory() is True

    assert nvda.addon_queries == 2
    assert (new_piper(nvda.config) / "amy" / "model.onnx").read_bytes() == b"model"
    assert nvda.log.calls == [
        ("debug", (SKIPPED_MESSAGE,), {}),
        ("info", (migrated_message(nvda.config),), {}),
    ]


def test_rule070_explicit_empty_addons_does_not_query_nvda(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    nvda.addons = [addon()]

    assert migrate(vm, nvda) is True
    assert nvda.addon_queries == 0


def test_rule070_addon_listing_error_propagates_unlogged(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    before = tree(nvda.config)
    error = OSError("addons unavailable")

    def addons():
        raise error
        yield

    with pytest.raises(OSError) as raised:
        vm.migrate_voices_directory(str(nvda.config), addons=addons())

    assert raised.value is error
    assert tree(nvda.config) == before
    assert nvda.log.calls == []


def test_rule070_merges_two_levels_and_moves_missing_entries(vm, nvda):
    old = nvda.config / "sonata"
    new = nvda.config / "dengjen"
    write_voice(old_piper(nvda.config), "amy", b"old amy")
    write(old_piper(nvda.config) / "loose.json", b"loose")
    write(old / "voices" / "kokoro" / "pack" / "k.bin", b"kokoro")
    write_voice(new_piper(nvda.config), "bob", b"new bob")

    assert migrate(vm, nvda) is True

    assert tree(new) == {
        "voices": None,
        "voices/kokoro": None,
        "voices/kokoro/pack": None,
        "voices/kokoro/pack/k.bin": b"kokoro",
        "voices/piper": None,
        "voices/piper/amy": None,
        "voices/piper/amy/model.onnx": b"old amy",
        "voices/piper/bob": None,
        "voices/piper/bob/model.onnx": b"new bob",
        "voices/piper/loose.json": b"loose",
    }
    assert not old.exists()


@pytest.mark.parametrize("folder", ["voices/piper/amy", "voices/kokoro/pack", "a/b/c"])
def test_rule070_folders_colliding_at_the_third_level_are_not_merged(vm, nvda, folder):
    old = nvda.config / "sonata"
    new = nvda.config / "dengjen"
    write(old / folder / "only_old.bin", b"old")
    write(new / folder / "only_new.bin", b"new")
    old_before, new_before = tree(old), tree(new)

    assert migrate(vm, nvda) is False

    assert tree(old) == old_before
    assert tree(new) == new_before
    assert nvda.log.calls == [("debug", (left_in_place_message(nvda.config),), {})]


def test_rule070_empty_old_voice_folder_that_collides_is_kept(vm, nvda):
    (old_piper(nvda.config) / "amy").mkdir(parents=True)
    write_voice(new_piper(nvda.config), "amy")

    assert migrate(vm, nvda) is False
    assert (old_piper(nvda.config) / "amy").is_dir()


@pytest.mark.parametrize(
    "name", ["config.json", "voices/list.json", "voices/piper/loose.json"]
)
def test_rule070_existing_file_is_never_overwritten(vm, nvda, name):
    old = write(nvda.config / "sonata" / name, b"old")
    new = write(nvda.config / "dengjen" / name, b"new")

    assert migrate(vm, nvda) is False

    assert old.read_bytes() == b"old"
    assert new.read_bytes() == b"new"
    assert nvda.log.calls == [("debug", (left_in_place_message(nvda.config),), {})]


@pytest.mark.parametrize("name", ["entry", "voices/entry", "voices/piper/entry"])
@pytest.mark.parametrize("old_is_folder", [True, False])
def test_rule070_file_and_folder_collisions_leave_both(vm, nvda, name, old_is_folder):
    old = nvda.config / "sonata" / name
    new = nvda.config / "dengjen" / name
    folder, file = (old, new) if old_is_folder else (new, old)
    write(folder / "inner.bin", b"inner")
    write(file, b"file")

    assert migrate(vm, nvda) is False

    assert (folder / "inner.bin").read_bytes() == b"inner"
    assert file.read_bytes() == b"file"
    assert nvda.log.calls == [("debug", (left_in_place_message(nvda.config),), {})]


def test_rule070_dangling_link_at_the_destination_is_not_replaced(vm, nvda, tmp_path):
    old = write(nvda.config / "sonata" / "entry", b"old")
    link = nvda.config / "dengjen" / "entry"
    link.parent.mkdir()
    make_dangling_link(link, tmp_path / "gone")

    assert migrate(vm, nvda) is False

    assert old.read_bytes() == b"old"
    assert os.path.lexists(link)
    assert not os.path.exists(link)
    assert nvda.log.calls == [("debug", (left_in_place_message(nvda.config),), {})]


def test_rule070_moves_what_it_can_and_reports_leftovers(vm, nvda):
    write_voice(old_piper(nvda.config), "amy", b"old amy")
    write_voice(old_piper(nvda.config), "bob", b"old bob")
    write_voice(new_piper(nvda.config), "amy", b"new amy")

    assert migrate(vm, nvda) is False
    assert migrate(vm, nvda) is False

    assert tree(old_piper(nvda.config)) == {
        "amy": None,
        "amy/model.onnx": b"old amy",
    }
    assert tree(new_piper(nvda.config)) == {
        "amy": None,
        "amy/model.onnx": b"new amy",
        "bob": None,
        "bob/model.onnx": b"old bob",
    }
    message = left_in_place_message(nvda.config)
    assert nvda.log.calls == [("debug", (message,), {})] * 2


def test_rule070_staging_folders_are_moved_like_any_other(vm, nvda):
    write_voice(old_piper(nvda.config), "amy.importing")

    assert migrate(vm, nvda) is True
    assert (new_piper(nvda.config) / "amy.importing" / "model.onnx").is_file()


@pytest.mark.parametrize("error_type", [OSError, PermissionError, FileExistsError])
def test_rule070_os_error_is_logged_and_stops_at_the_first_failure(
    vm, nvda, monkeypatch, error_type
):
    write_voice(old_piper(nvda.config), "amy")
    write_voice(old_piper(nvda.config), "bob")
    new_piper(nvda.config).mkdir(parents=True)
    before = tree(nvda.config)
    error = error_type("file in use")
    attempts = fail_every_rename(monkeypatch, error)

    assert migrate(vm, nvda) is False

    assert len(attempts) == 1
    assert tree(nvda.config) == before
    assert nvda.log.calls == [("exception", (failed_message(nvda.config),), {})]
    assert nvda.log.active_errors == [error]
    assert sys.exc_info()[1] is None


def test_rule070_interrupted_move_loses_nothing_and_resumes(vm, nvda, monkeypatch):
    for key in ("amy", "bob", "cat"):
        write_voice(old_piper(nvda.config), key, key.encode())
    new_piper(nvda.config).mkdir(parents=True)

    with monkeypatch.context() as locked:
        fail_rename(locked, "bob", PermissionError("file in use"))
        assert migrate(vm, nvda) is False

    assert (old_piper(nvda.config) / "bob" / "model.onnx").read_bytes() == b"bob"
    assert not (new_piper(nvda.config) / "bob").exists()
    for key in ("amy", "cat"):
        places = (old_piper(nvda.config) / key, new_piper(nvda.config) / key)
        assert [place.exists() for place in places].count(True) == 1

    assert migrate(vm, nvda) is True

    assert tree(new_piper(nvda.config)) == {
        "amy": None,
        "amy/model.onnx": b"amy",
        "bob": None,
        "bob/model.onnx": b"bob",
        "cat": None,
        "cat/model.onnx": b"cat",
    }
    assert not (nvda.config / "sonata").exists()


def test_rule070_new_folder_being_a_file_is_logged(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    write(nvda.config / "dengjen", b"file")
    before = tree(nvda.config)

    assert migrate(vm, nvda) is False

    assert tree(nvda.config) == before
    assert nvda.log.calls == [("exception", (failed_message(nvda.config),), {})]


def test_rule070_non_os_error_propagates_unlogged(vm, nvda, monkeypatch):
    write_voice(old_piper(nvda.config), "amy")
    error = RuntimeError("boom")
    fail_every_rename(monkeypatch, error)

    with pytest.raises(RuntimeError) as raised:
        migrate(vm, nvda)

    assert raised.value is error
    assert nvda.log.calls == []


def test_rule070_unremovable_empty_old_folder_is_reported_as_left(
    vm, nvda, monkeypatch
):
    write_voice(old_piper(nvda.config), "amy")

    def rmdir(path, *args, **kwargs):
        raise PermissionError("folder in use")

    monkeypatch.setattr(os, "rmdir", rmdir)

    assert migrate(vm, nvda) is False

    assert tree(nvda.config / "sonata") == {}
    assert (nvda.config / "sonata").is_dir()
    assert (new_piper(nvda.config) / "amy" / "model.onnx").read_bytes() == b"model"
    assert nvda.log.calls == [("debug", (left_in_place_message(nvda.config),), {})]
