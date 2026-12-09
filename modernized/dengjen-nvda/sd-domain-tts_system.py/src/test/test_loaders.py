from pathlib import Path

import pytest
from support import (
    ORIGINAL_KOKORO_DIR,
    ORIGINAL_MIGRATE,
    ORIGINAL_VOICES_DIR,
    const,
    make_dir,
    migration,
    read_sidecar,
    sidecar,
    tts,
)

System = tts.DengjenTextToSpeechSystem
LOADERS = (
    "load_piper_voices_from_nvda_config_dir",
    "load_all_voices_from_nvda_config_dir",
)


def keys(voices):
    return [voice.key for voice in voices]


def test_module_exposes_the_directory_constants_and_migration():
    assert ORIGINAL_VOICES_DIR == const.DENGJEN_VOICES_DIR
    assert ORIGINAL_KOKORO_DIR == const.DENGJEN_KOKORO_VOICES_DIR
    assert ORIGINAL_MIGRATE is migration.migrate_voices_directory


def test_rule034_directory_listing_skips_files_and_invalid_folders(tmp_path, backend):
    make_dir(tmp_path, "en_US-amy-low")
    make_dir(tmp_path, "voice-custom", sidecar(model_type="melotts"))
    make_dir(tmp_path, "invalid")
    make_dir(tmp_path, "also-invalid")
    (tmp_path / "de_DE-file-low").write_text("not a folder", encoding="utf-8")

    voices = System.load_voices_from_directory(tmp_path, backend)

    assert sorted(keys(voices)) == ["en_US-amy-low", "voice-custom"]
    assert all(voice.backend is backend for voice in voices)
    assert backend.load_calls == []


def test_rule034_directory_listing_accepts_a_string_path(tmp_path, backend):
    make_dir(tmp_path, "en_US-amy-low")

    voices = System.load_voices_from_directory(str(tmp_path), backend)

    assert keys(voices) == ["en_US-amy-low"]
    assert voices[0].location == tmp_path / "en_US-amy-low"


def test_rule034_missing_directory_raises(tmp_path, backend):
    with pytest.raises(FileNotFoundError):
        System.load_voices_from_directory(tmp_path / "absent", backend)


@pytest.mark.intended_change
def test_rule034_directory_name_prefix_argument_is_gone(tmp_path, backend):
    with pytest.raises(TypeError):
        System.load_voices_from_directory(
            tmp_path, backend, directory_name_prefix="voice-"
        )


@pytest.mark.parametrize("loader", LOADERS)
def test_rule034_loaders_migrate_before_creating_folders(
    loader, config_dirs, backend, monkeypatch
):
    seen = []

    def migrate():
        seen.append((config_dirs.piper.exists(), config_dirs.kokoro.exists()))
        make_dir(config_dirs.piper, "en_US-moved-low")

    monkeypatch.setattr(tts, "migrate_voices_directory", migrate)

    voices = getattr(System, loader)(backend)

    assert seen == [(False, False)]
    assert keys(voices) == ["en_US-moved-low"]


def test_rule034_piper_loader_creates_and_reads_only_the_piper_folder(
    config_dirs, backend
):
    assert System.load_piper_voices_from_nvda_config_dir(backend) == []

    assert config_dirs.piper.is_dir()
    assert not config_dirs.kokoro.exists()
    assert config_dirs.migrations == [((), {})]


def test_rule034_all_loader_creates_both_folders(config_dirs, backend):
    assert System.load_all_voices_from_nvda_config_dir(backend) == []

    assert config_dirs.piper.is_dir()
    assert config_dirs.kokoro.is_dir()
    assert config_dirs.migrations == [((), {})]


def test_rule034_piper_loader_sorts_by_key_and_ignores_kokoro(config_dirs, backend):
    for name in ("fr_FR-c-low", "de_DE-a-low", "en_US-b-low", "invalid"):
        make_dir(config_dirs.piper, name)
    make_dir(config_dirs.kokoro, "af", sidecar(model_type="kokoro", language="en"))

    voices = System.load_piper_voices_from_nvda_config_dir(backend)

    assert keys(voices) == ["de_DE-a-low", "en_US-b-low", "fr_FR-c-low"]


def test_rule034_all_loader_merges_both_folders_sorted_by_key(config_dirs, backend):
    make_dir(config_dirs.piper, "fr_FR-c-low")
    make_dir(config_dirs.piper, "de_DE-a-low")
    kokoro = sidecar(model_type="kokoro", language="en")
    make_dir(config_dirs.kokoro, "ef", kokoro)
    make_dir(config_dirs.kokoro, "Zed", kokoro)

    voices = System.load_all_voices_from_nvda_config_dir(backend)

    assert keys(voices) == ["Zed", "de_DE-a-low", "ef", "fr_FR-c-low"]
    assert backend.load_calls == []


@pytest.mark.parametrize("name", ["en_US-amy.importing-low", "en_US-importing-low"])
def test_rule071_only_the_staging_suffix_marks_a_staging_folder(
    name, tmp_path, backend
):
    make_dir(tmp_path, name)

    assert keys(System.load_voices_from_directory(tmp_path, backend)) == [name]


@pytest.mark.intended_change
def test_rule071_directory_listing_skips_staging_folder(tmp_path, backend):
    make_dir(tmp_path, "en_US-amy-low")
    staging = make_dir(tmp_path, "en_US-bob-low.importing")

    voices = System.load_voices_from_directory(tmp_path, backend)

    assert keys(voices) == ["en_US-amy-low"]
    assert list(Path(staging).iterdir()) == []


@pytest.mark.intended_change
@pytest.mark.parametrize("loader", LOADERS)
def test_rule071_config_loaders_skip_piper_staging_folder(loader, config_dirs, backend):
    make_dir(config_dirs.piper, "en_US-amy-low")
    staging = make_dir(config_dirs.piper, "en_US-bob-low.importing")

    voices = getattr(System, loader)(backend)

    assert keys(voices) == ["en_US-amy-low"]
    assert list(staging.iterdir()) == []


@pytest.mark.intended_change
def test_rule071_all_loader_skips_kokoro_staging_folder(config_dirs, backend):
    data = sidecar(model_type="kokoro", language="en")
    make_dir(config_dirs.kokoro, "af", data)
    staging = make_dir(config_dirs.kokoro, "bf.importing", data)

    voices = System.load_all_voices_from_nvda_config_dir(backend)

    assert keys(voices) == ["af"]
    assert read_sidecar(staging) == data


@pytest.mark.intended_change
def test_rule071_staging_folder_with_bad_sidecar_is_not_rewritten(tmp_path, backend):
    staging = make_dir(tmp_path, "en_US-bob-low.importing", "half-copied")

    assert System.load_voices_from_directory(tmp_path, backend) == []
    assert (staging / "voice.json").read_text(encoding="utf-8") == "half-copied"
