"""RULE-066 as the code behaves: stage, swap, restore, recover."""

import json
import re
import shutil
from pathlib import Path

import pytest
import support
from dengjen_neural_voices.domain import voice_metadata

STAGING = re.compile(r"\.kokoro-install-[0-9a-f]{32}")
INSTALLED_FILES = sorted(["config.json", "voice.json", *support.RESULT_KEYS])
OLD = {"model.onnx": b"old", "stale.bin": b"old", "config.json": b"{}"}


def _install(env, result):
    return env.mod.KokoroVoiceDownloader(lambda: None)._install(result)


def _folder(path, files):
    path.mkdir(parents=True)
    for name, data in files.items():
        (path / name).write_bytes(data)
    return path


def _work_root(env):
    return sorted(p.name for p in env.voices.iterdir() if p.name != ".downloads")


def _fail(message):
    def raiser(*_args, **_kwargs):
        raise OSError(message)

    return raiser


def _fail_rename(monkeypatch, when):
    real = Path.rename

    def rename(path, target):
        message = when(path, Path(target))
        if message:
            raise OSError(message)
        return real(path, target)

    monkeypatch.setattr(Path, "rename", rename)


def _fail_rmtree(monkeypatch, name):
    real = shutil.rmtree

    def rmtree(path, *args, **kwargs):
        if Path(path).name == name:
            raise PermissionError("in use")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", rmtree)


def _fail_at(monkeypatch, step):
    real_write_text = Path.write_text

    def write_text(path, *args, **kwargs):
        if path.name == "config.json":
            raise OSError("disk full")
        return real_write_text(path, *args, **kwargs)

    targets = {
        "copy": (shutil, "copy", _fail("disk full")),
        "metadata": (voice_metadata, "write", _fail("disk full")),
        "config": (Path, "write_text", write_text),
    }
    monkeypatch.setattr(*targets[step])


STEPS = ["copy", "metadata", "config"]


def test_rule066_installed_layout_and_contents(kk, downloaded):
    assert _install(kk, downloaded) is None

    files = support.snapshot(kk.install_dir)
    assert sorted(files) == INSTALLED_FILES
    for key in support.RESULT_KEYS:
        assert files[key] == f"new:{key}".encode()
        assert downloaded[key].is_file()
    assert files["config.json"] == json.dumps(
        {
            "model_type": "kokoro",
            "model_path": "model.onnx",
            "voices_dir": "voices",
            "vocab_path": "tokenizer.json",
            "sample_rate": 24000,
            "voices": support.PRESETS,
        }
    ).encode("utf-8")
    assert json.loads(files["voice.json"]) == {
        "model_type": "kokoro",
        "name": "Kokoro Multilingual",
        "language": "en",
        "description": (
            "Kokoro-82M neural voice, 54 presets across multiple "
            "languages -- pick one via the Speaker setting."
        ),
    }
    assert _work_root(kk) == ["kokoro"]
    assert [p.name for p in kk.kokoro_dir.iterdir()] == ["kokoro-multilingual"]
    assert support.LOG.at("warning") == []


def test_rule066_writes_files_then_voice_json_then_config_json_in_staging(
    kk, downloaded, monkeypatch
):
    events = []
    real_copy, real_write_text = shutil.copy, Path.write_text

    def record(target):
        target = Path(target)
        staged = next(p for p in (target, *target.parents) if STAGING.fullmatch(p.name))
        assert staged.parent == kk.voices
        assert not kk.install_dir.exists()
        events.append(target.relative_to(staged).as_posix())

    def copy(source, target, *args, **kwargs):
        record(target)
        return real_copy(source, target, *args, **kwargs)

    def write_text(path, *args, **kwargs):
        record(path)
        return real_write_text(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "copy", copy)
    monkeypatch.setattr(Path, "write_text", write_text)
    _install(kk, downloaded)

    assert events == [*support.RESULT_KEYS, "voice.json", "config.json"]


def test_rule066_reinstall_replaces_the_whole_folder(kk, downloaded):
    _folder(kk.install_dir, OLD)
    _install(kk, downloaded)
    assert sorted(support.snapshot(kk.install_dir)) == INSTALLED_FILES
    assert _work_root(kk) == ["kokoro"]
    assert support.LOG.at("warning") == []


@pytest.mark.parametrize("previous", [False, True], ids=["first-install", "reinstall"])
def test_rule066_swap_is_done_by_renames(kk, downloaded, monkeypatch, previous):
    if previous:
        _folder(kk.install_dir, OLD)
    renames = []
    real = Path.rename

    def rename(path, target):
        renames.append((path, Path(target)))
        return real(path, target)

    monkeypatch.setattr(Path, "rename", rename)
    _install(kk, downloaded)

    *first, (staged, target) = renames
    assert first == ([(kk.install_dir, kk.backup_dir)] if previous else [])
    assert staged.parent == kk.voices and STAGING.fullmatch(staged.name)
    assert target == kk.install_dir


@pytest.mark.parametrize("step", STEPS)
def test_rule066_failed_first_install_leaves_nothing(kk, downloaded, monkeypatch, step):
    _fail_at(monkeypatch, step)
    with pytest.raises(kk.mod.VoiceInstallError) as raised:
        _install(kk, downloaded)
    assert str(raised.value.__cause__) == "disk full"
    assert _work_root(kk) == ["kokoro"]
    assert support.tree(kk.kokoro_dir) == []
    assert [(r[1], r[2]) for r in support.LOG.at("exception")] == [
        ("Failed to install the Kokoro voice", {"exc_info": True})
    ]


@pytest.mark.parametrize("step", STEPS)
def test_rule066_failed_reinstall_keeps_the_previous_voice(
    kk, downloaded, monkeypatch, step
):
    _folder(kk.install_dir, OLD)
    _fail_at(monkeypatch, step)
    with pytest.raises(kk.mod.VoiceInstallError):
        _install(kk, downloaded)
    assert support.snapshot(kk.install_dir) == OLD
    assert _work_root(kk) == ["kokoro"]


def test_rule066_missing_downloaded_file_is_an_install_error(kk, downloaded):
    downloaded["voices/af_sky.bin"].unlink()
    with pytest.raises(kk.mod.VoiceInstallError) as raised:
        _install(kk, downloaded)
    assert isinstance(raised.value.__cause__, FileNotFoundError)
    assert _work_root(kk) == ["kokoro"]
    assert not kk.install_dir.exists()


def test_rule066_missing_result_key_is_not_wrapped(kk, downloaded):
    _folder(kk.install_dir, OLD)
    del downloaded["voices/af_sky.bin"]
    with pytest.raises(KeyError):
        _install(kk, downloaded)
    assert support.snapshot(kk.install_dir) == OLD
    assert _work_root(kk) == ["kokoro"]


def test_rule066_non_os_error_is_not_wrapped_and_staging_is_removed(
    kk, downloaded, monkeypatch
):
    def broken(*_args):
        raise ValueError("boom")

    monkeypatch.setattr(voice_metadata, "write", broken)
    with pytest.raises(ValueError, match="boom"):
        _install(kk, downloaded)
    assert _work_root(kk) == ["kokoro"]


def test_rule066_unusable_voices_dir_is_an_install_error(kk, downloaded):
    kk.kokoro_dir.write_bytes(b"a file where the folder belongs")
    with pytest.raises(kk.mod.VoiceInstallError):
        _install(kk, downloaded)
    assert kk.kokoro_dir.read_bytes() == b"a file where the folder belongs"


def test_rule066_failed_backup_rename_leaves_the_previous_voice(
    kk, downloaded, monkeypatch
):
    _folder(kk.install_dir, OLD)
    _fail_rename(monkeypatch, lambda _s, target: target == kk.backup_dir and "locked")
    with pytest.raises(kk.mod.VoiceInstallError):
        _install(kk, downloaded)
    assert support.snapshot(kk.install_dir) == OLD
    assert _work_root(kk) == ["kokoro"]


@pytest.mark.parametrize("previous", [False, True], ids=["first-install", "reinstall"])
def test_rule066_failed_swap_restores_what_was_there(
    kk, downloaded, monkeypatch, previous
):
    if previous:
        _folder(kk.install_dir, OLD)
    _fail_rename(
        monkeypatch, lambda source, _t: STAGING.fullmatch(source.name) and "swap failed"
    )
    with pytest.raises(kk.mod.VoiceInstallError) as raised:
        _install(kk, downloaded)
    assert str(raised.value.__cause__) == "swap failed"
    assert support.snapshot(kk.kokoro_dir) == (
        {f"kokoro-multilingual/{k}": v for k, v in OLD.items()} if previous else {}
    )
    assert _work_root(kk) == ["kokoro"]


def test_rule066_failed_restore_keeps_the_only_copy_and_the_next_try_recovers_it(
    kk, downloaded, monkeypatch
):
    _folder(kk.install_dir, OLD)
    with monkeypatch.context() as patched:
        _fail_rename(
            patched,
            lambda source, target: (
                target == kk.install_dir
                and ("restore failed" if source == kk.backup_dir else "swap failed")
            ),
        )
        with pytest.raises(kk.mod.VoiceInstallError) as raised:
            _install(kk, downloaded)
    assert str(raised.value.__cause__) == "restore failed"
    assert support.snapshot(kk.backup_dir) == OLD
    assert _work_root(kk) == [".kokoro-previous", "kokoro"]
    assert not kk.install_dir.exists()

    _fail_at(monkeypatch, "copy")
    with pytest.raises(kk.mod.VoiceInstallError):
        _install(kk, downloaded)
    assert support.snapshot(kk.install_dir) == OLD
    assert _work_root(kk) == ["kokoro"]


def test_rule066_crash_between_renames_is_recovered_before_staging(
    kk, downloaded, monkeypatch
):
    _folder(kk.backup_dir, OLD)
    seen = []

    def copy(*_args, **_kwargs):
        seen.append((support.snapshot(kk.install_dir), kk.backup_dir.exists()))
        raise OSError("disk full")

    monkeypatch.setattr(shutil, "copy", copy)
    with pytest.raises(kk.mod.VoiceInstallError):
        _install(kk, downloaded)
    assert seen == [(OLD, False)]
    assert support.snapshot(kk.install_dir) == OLD


def test_rule066_stale_backup_beside_a_voice_is_dropped(kk, downloaded, monkeypatch):
    _folder(kk.install_dir, OLD)
    _folder(kk.backup_dir, {"model.onnx": b"older"})
    _fail_at(monkeypatch, "copy")
    with pytest.raises(kk.mod.VoiceInstallError):
        _install(kk, downloaded)
    assert support.snapshot(kk.install_dir) == OLD
    assert not kk.backup_dir.exists()


def test_rule066_leftover_staging_folders_are_removed_even_if_install_fails(
    kk, downloaded, monkeypatch
):
    for name in (
        ".kokoro-install-dead",
        ".kokoro-install-beef",
        ".kokoro-installer",
        "other",
    ):
        _folder(kk.voices / name, {"model.onnx": b"x"})
    _fail_at(monkeypatch, "copy")
    with pytest.raises(kk.mod.VoiceInstallError):
        _install(kk, downloaded)
    assert _work_root(kk) == [".kokoro-installer", "kokoro", "other"]


def test_rule066_failed_recovery_rename_stops_the_install(kk, downloaded, monkeypatch):
    _folder(kk.backup_dir, OLD)
    _fail_rename(monkeypatch, lambda source, _t: source == kk.backup_dir and "locked")
    with pytest.raises(kk.mod.VoiceInstallError):
        _install(kk, downloaded)
    assert support.snapshot(kk.backup_dir) == OLD
    assert _work_root(kk) == [".kokoro-previous", "kokoro"]
    assert not kk.install_dir.exists()


def test_rule066_stale_backup_that_cannot_be_removed_stops_the_install(
    kk, downloaded, monkeypatch
):
    _folder(kk.install_dir, OLD)
    _folder(kk.backup_dir, {"model.onnx": b"older"})
    _fail_rmtree(monkeypatch, ".kokoro-previous")
    with pytest.raises(kk.mod.VoiceInstallError):
        _install(kk, downloaded)
    assert support.snapshot(kk.install_dir) == OLD
    assert _work_root(kk) == [".kokoro-previous", "kokoro"]


def test_rule066_stuck_leftover_staging_only_warns(kk, downloaded, monkeypatch):
    stuck = _folder(kk.voices / ".kokoro-install-stuck", {"model.onnx": b"x"})
    _fail_rmtree(monkeypatch, stuck.name)
    _install(kk, downloaded)
    assert sorted(support.snapshot(kk.install_dir)) == INSTALLED_FILES
    assert [(r[1], r[2]) for r in support.LOG.at("warning")] == [
        (f"Could not remove {stuck}", {"exc_info": True})
    ]


def test_rule066_backup_that_cannot_be_removed_after_the_swap_only_warns(
    kk, downloaded, monkeypatch
):
    _folder(kk.install_dir, OLD)
    _fail_rmtree(monkeypatch, ".kokoro-previous")
    _install(kk, downloaded)
    assert sorted(support.snapshot(kk.install_dir)) == INSTALLED_FILES
    assert support.snapshot(kk.backup_dir) == OLD
    assert [r[1] for r in support.LOG.at("warning")] == [
        f"Could not remove {kk.backup_dir}"
    ]
