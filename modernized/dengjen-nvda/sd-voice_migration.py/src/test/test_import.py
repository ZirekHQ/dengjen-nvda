import os
import shutil
import stat

import pytest
from support import (
    addon,
    copied_message,
    fail_copy,
    fail_import_of,
    new_piper,
    old_piper,
    tree,
    write,
    write_voice,
)

STEPS = ["copytree", "rename"]


def listed(vm, nvda):
    return vm.importable_voice_keys(str(nvda.config))


def copy(vm, nvda):
    return vm.copy_voices_from_old_dir(str(nvda.config))


def three_voices(nvda):
    for key in ("amy", "bob", "cat"):
        write_voice(old_piper(nvda.config), key, key.encode())


@pytest.mark.parametrize(
    "file",
    [
        None,
        "sonata",
        "sonata/voices/other/amy/model.onnx",
        "sonata/voices/piper",
    ],
    ids=["nothing", "sonata-is-file", "no-piper", "piper-is-file"],
)
def test_rule071_without_an_old_piper_folder_there_is_nothing_to_import(vm, nvda, file):
    if file:
        write(nvda.config / file)
    before = tree(nvda.config)

    assert listed(vm, nvda) == []
    assert copy(vm, nvda) == []

    assert tree(nvda.config) == before
    assert nvda.log.calls == []


def test_rule071_lists_old_folders_sorted_by_code_point(vm, nvda):
    for key in ("beta", "Zed", "alpha", ".downloads"):
        (old_piper(nvda.config) / key).mkdir(parents=True)
    write(old_piper(nvda.config) / "loose.onnx")
    write_voice(nvda.config / "sonata" / "voices" / "kokoro", "pack")
    before = tree(nvda.config)

    assert listed(vm, nvda) == [".downloads", "Zed", "alpha", "beta"]

    assert tree(nvda.config) == before
    assert nvda.log.calls == []


def test_rule071_any_new_folder_of_the_same_name_hides_the_voice(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    write_voice(old_piper(nvda.config), "bob")
    (new_piper(nvda.config) / "amy").mkdir(parents=True)

    assert listed(vm, nvda) == ["bob"]


def test_rule071_a_new_file_of_the_same_name_does_not_hide_the_voice(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    write(new_piper(nvda.config) / "amy")

    assert listed(vm, nvda) == ["amy"]


@pytest.mark.parametrize(
    "name",
    [
        "amy.importing.bak",
        "amy.importing2",
        "amyimporting",
        "importing",
        "amy.IMPORTING",
    ],
)
def test_rule071_names_not_ending_in_the_suffix_are_voices(vm, nvda, name):
    write_voice(old_piper(nvda.config), name)

    assert listed(vm, nvda) == [name]
    assert copy(vm, nvda) == [name]


@pytest.mark.intended_change
@pytest.mark.parametrize(
    "name", ["bob.importing", ".importing", "bob.importing.importing"]
)
def test_rule071_old_staging_folder_is_not_importable(vm, nvda, name):
    write_voice(old_piper(nvda.config), "amy")
    write_voice(old_piper(nvda.config), name)

    assert listed(vm, nvda) == ["amy"]


@pytest.mark.intended_change
def test_rule071_old_staging_folder_is_not_copied(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    write_voice(old_piper(nvda.config), "amy.importing", b"half")

    assert copy(vm, nvda) == ["amy"]

    assert tree(new_piper(nvda.config)) == {
        "amy": None,
        "amy/model.onnx": b"model",
    }
    assert nvda.log.calls == [("info", (copied_message(nvda.config, 1),), {})]


@pytest.mark.intended_change
def test_rule071_only_old_staging_folders_means_nothing_to_copy(vm, nvda):
    write_voice(old_piper(nvda.config), "amy.importing")

    assert copy(vm, nvda) == []

    assert not (nvda.config / "dengjen").exists()
    assert nvda.log.calls == []


def test_rule071_default_config_path(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")

    assert vm.importable_voice_keys() == ["amy"]
    assert vm.copy_voices_from_old_dir() == ["amy"]

    assert (new_piper(nvda.config) / "amy" / "model.onnx").read_bytes() == b"model"
    assert nvda.log.calls == [("info", (copied_message(nvda.config, 1),), {})]


def test_rule071_copies_whole_folders_and_keeps_the_originals(vm, nvda):
    voice = write_voice(old_piper(nvda.config), "amy", b"\x00amy\r\n")
    write(voice / "sub" / "deep" / "tokens.txt", b"tokens")
    (voice / "empty").mkdir()
    write_voice(old_piper(nvda.config), "bob", b"bob")
    originals = tree(nvda.config / "sonata")

    assert copy(vm, nvda) == ["amy", "bob"]

    assert tree(nvda.config / "sonata") == originals
    assert tree(new_piper(nvda.config)) == {
        "amy": None,
        "amy/empty": None,
        "amy/model.onnx": b"\x00amy\r\n",
        "amy/sub": None,
        "amy/sub/deep": None,
        "amy/sub/deep/tokens.txt": b"tokens",
        "bob": None,
        "bob/model.onnx": b"bob",
    }
    assert nvda.log.calls == [("info", (copied_message(nvda.config, 2),), {})]


def test_rule071_copy_keeps_the_modification_time(vm, nvda):
    voice = write_voice(old_piper(nvda.config), "amy")
    os.utime(voice / "model.onnx", (1_000_000_000, 1_000_000_000))

    copy(vm, nvda)

    copied = new_piper(nvda.config) / "amy" / "model.onnx"
    assert abs(copied.stat().st_mtime - 1_000_000_000) < 2


def test_rule071_copy_ignores_whether_the_old_addon_is_installed(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    nvda.addons = [addon()]

    assert copy(vm, nvda) == ["amy"]
    assert nvda.addon_queries == 0


def test_rule071_second_copy_does_nothing_and_overwrites_nothing(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    copy(vm, nvda)
    write(new_piper(nvda.config) / "amy" / "model.onnx", b"newer")

    assert copy(vm, nvda) == []

    assert (new_piper(nvda.config) / "amy" / "model.onnx").read_bytes() == b"newer"
    assert nvda.log.calls == [("info", (copied_message(nvda.config, 1),), {})]


def test_rule071_each_voice_is_staged_then_renamed(vm, nvda, monkeypatch):
    write_voice(old_piper(nvda.config), "amy")
    write_voice(old_piper(nvda.config), "bob")
    real = os.rename
    seen = []

    def rename(src, dst, *args, **kwargs):
        staged = os.path.isfile(os.path.join(src, "model.onnx"))
        seen.append((os.fspath(src), os.fspath(dst), staged, os.path.exists(dst)))
        real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "rename", rename)

    copy(vm, nvda)

    new = os.path.join(str(nvda.config), "dengjen", "voices", "piper")
    amy, bob = os.path.join(new, "amy"), os.path.join(new, "bob")
    assert seen == [
        (f"{amy}.importing", amy, True, False),
        (f"{bob}.importing", bob, True, False),
    ]


def test_rule071_stale_staging_folder_is_discarded_before_copying(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    write(new_piper(nvda.config) / "amy.importing" / "stale.bin", b"stale")

    assert copy(vm, nvda) == ["amy"]

    assert tree(new_piper(nvda.config)) == {
        "amy": None,
        "amy/model.onnx": b"model",
    }


def test_rule071_unrelated_staging_folders_are_left_alone(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    write_voice(old_piper(nvda.config), "bob")
    write_voice(new_piper(nvda.config), "amy")
    write(new_piper(nvda.config) / "amy.importing" / "stale.bin", b"a")
    write(new_piper(nvda.config) / "zed.importing" / "stale.bin", b"z")

    assert copy(vm, nvda) == ["bob"]

    new = new_piper(nvda.config)
    assert (new / "amy.importing" / "stale.bin").read_bytes() == b"a"
    assert (new / "zed.importing" / "stale.bin").read_bytes() == b"z"


def test_rule071_staging_path_being_a_file_raises_and_stops(vm, nvda):
    three_voices(nvda)
    blocker = write(new_piper(nvda.config) / "bob.importing", b"blocker")

    with pytest.raises(FileExistsError):
        copy(vm, nvda)

    assert blocker.read_bytes() == b"blocker"
    assert (new_piper(nvda.config) / "amy" / "model.onnx").read_bytes() == b"amy"
    assert not (new_piper(nvda.config) / "bob").exists()
    assert not (new_piper(nvda.config) / "cat").exists()
    assert nvda.log.calls == []


def test_rule071_destination_being_a_file_raises_and_keeps_it(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    blocker = write(new_piper(nvda.config) / "amy", b"blocker")

    with pytest.raises(OSError):
        copy(vm, nvda)

    assert blocker.read_bytes() == b"blocker"
    assert (old_piper(nvda.config) / "amy" / "model.onnx").read_bytes() == b"model"
    assert nvda.log.calls == []


@pytest.mark.intended_change
def test_rule071_staging_is_removed_when_the_destination_is_a_file(vm, nvda):
    write_voice(old_piper(nvda.config), "amy")
    write(new_piper(nvda.config) / "amy", b"blocker")

    with pytest.raises(OSError):
        copy(vm, nvda)

    assert tree(new_piper(nvda.config)) == {"amy": b"blocker"}


@pytest.mark.parametrize("step", STEPS)
def test_rule071_failure_keeps_earlier_voices_and_stops(vm, nvda, monkeypatch, step):
    three_voices(nvda)
    originals = tree(nvda.config / "sonata")
    error = PermissionError("file in use")
    fail_import_of(monkeypatch, step, "bob", error)

    with pytest.raises(PermissionError) as raised:
        copy(vm, nvda)

    new = new_piper(nvda.config)
    assert raised.value is error
    assert (new / "amy" / "model.onnx").read_bytes() == b"amy"
    assert not (new / "bob").exists()
    assert not (new / "cat").exists()
    assert not (new / "cat.importing").exists()
    assert tree(nvda.config / "sonata") == originals
    assert nvda.log.calls == []


@pytest.mark.parametrize("step", STEPS)
def test_rule071_retry_after_a_failure_finishes_the_import(vm, nvda, monkeypatch, step):
    three_voices(nvda)
    with monkeypatch.context() as broken:
        fail_import_of(broken, step, "bob", OSError("disk full"))
        with pytest.raises(OSError):
            copy(vm, nvda)

    assert listed(vm, nvda) == ["bob", "cat"]
    assert copy(vm, nvda) == ["bob", "cat"]

    assert tree(new_piper(nvda.config)) == {
        "amy": None,
        "amy/model.onnx": b"amy",
        "bob": None,
        "bob/model.onnx": b"bob",
        "cat": None,
        "cat/model.onnx": b"cat",
    }
    assert nvda.log.calls == [("info", (copied_message(nvda.config, 2),), {})]


@pytest.mark.intended_change
@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize(
    "error",
    [
        PermissionError("file in use"),
        OSError(28, "No space left on device"),
        shutil.Error([("src", "dst", "unreadable")]),
    ],
    ids=["permission", "disk-full", "shutil-error"],
)
def test_rule071_failure_removes_that_voices_staging_folder(
    vm, nvda, monkeypatch, step, error
):
    three_voices(nvda)
    write(new_piper(nvda.config) / "zed.importing" / "stale.bin", b"z")
    fail_import_of(monkeypatch, step, "bob", error)

    with pytest.raises(OSError) as raised:
        copy(vm, nvda)

    assert raised.value is error
    assert tree(new_piper(nvda.config)) == {
        "amy": None,
        "amy/model.onnx": b"amy",
        "zed.importing": None,
        "zed.importing/stale.bin": b"z",
    }
    assert nvda.log.calls == []


@pytest.mark.intended_change
@pytest.mark.parametrize("step", STEPS)
def test_rule071_failed_cleanup_still_raises_the_original_error(
    vm, nvda, monkeypatch, step
):
    write_voice(old_piper(nvda.config), "bob")
    error = OSError("copy failed")
    fail_import_of(monkeypatch, step, "bob", error)
    real = shutil.rmtree
    removals = []

    def rmtree(path, ignore_errors=False, *args, **kwargs):
        staging = os.path.basename(os.fspath(path)) == "bob.importing"
        if not (staging and os.path.isdir(path)):
            return real(path, ignore_errors, *args, **kwargs)
        removals.append(os.fspath(path))
        if not ignore_errors:
            raise PermissionError("staging locked")

    monkeypatch.setattr(shutil, "rmtree", rmtree)

    with pytest.raises(OSError) as raised:
        copy(vm, nvda)

    assert raised.value is error
    assert removals == [
        os.path.join(str(nvda.config), "dengjen", "voices", "piper", "bob.importing")
    ]


@pytest.mark.intended_change
def test_rule071_staging_with_a_read_only_file_is_removed(vm, nvda, monkeypatch):
    write_voice(old_piper(nvda.config), "bob")
    os.chmod(old_piper(nvda.config) / "bob" / "model.onnx", stat.S_IREAD)
    fail_import_of(monkeypatch, "rename", "bob", OSError("rename failed"))

    with pytest.raises(OSError, match="rename failed"):
        copy(vm, nvda)

    assert tree(new_piper(nvda.config)) == {}


@pytest.mark.intended_change
def test_rule071_stale_read_only_staging_does_not_block_the_import(vm, nvda):
    write_voice(old_piper(nvda.config), "bob", b"bob")
    stale = new_piper(nvda.config) / "bob.importing" / "stale.bin"
    write(stale, b"z")
    os.chmod(stale, stat.S_IREAD)

    assert copy(vm, nvda) == ["bob"]
    assert tree(new_piper(nvda.config)) == {"bob": None, "bob/model.onnx": b"bob"}


@pytest.mark.parametrize("error_type", [RuntimeError, KeyboardInterrupt])
def test_rule071_non_os_error_propagates_and_leaves_staging(
    vm, nvda, monkeypatch, error_type
):
    write_voice(old_piper(nvda.config), "amy")
    error = error_type("boom")
    fail_copy(monkeypatch, "amy", error)

    with pytest.raises(error_type) as raised:
        copy(vm, nvda)

    assert raised.value is error
    assert tree(new_piper(nvda.config)) == {
        "amy.importing": None,
        "amy.importing/partial.bin": b"half",
    }
    assert nvda.log.calls == []
