import json
import os

import support

REVISION = "1939ad2a8e416c0acfeecc08a694d14ef25f2231"


def test_rule065_public_constants(kk):
    mod = kk.mod
    assert mod.DEFAULT_KOKORO_DOWNLOAD_PREFIX == (
        f"https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/resolve/{REVISION}"
    )
    assert mod.KOKORO_REVISION == REVISION
    assert mod.KOKORO_MODEL_FILE == "onnx/model.onnx"
    assert mod.KOKORO_LOCAL_MODEL_FILENAME == "model.onnx"
    assert mod.KOKORO_VOCAB_FILE == "tokenizer.json"
    assert mod.KOKORO_VOICE_KEY == "kokoro-multilingual"
    assert mod.KOKORO_SAMPLE_RATE == 24000


def test_public_callables_and_shared_error_type(kk):
    for name in (
        "KokoroCatalog",
        "KokoroVoiceDownloader",
        "build_kokoro_config",
        "_download_to_file",
    ):
        assert callable(getattr(kk.mod, name))
    assert kk.mod.VoiceInstallError is kk.infra.VoiceInstallError
    assert issubclass(kk.mod.KokoroVoiceDownloader, kk.infra.BaseVoiceDownloader)


def test_rule066_preset_names_and_order(kk):
    assert list(kk.mod.KOKORO_PRESET_NAMES) == support.PRESETS
    assert len(support.PRESETS) == 54


def test_rule065_pin_table(kk):
    table = kk.mod.KOKORO_SHA256
    assert table is kk.pins.KOKORO_SHA256
    assert kk.pins.KOKORO_REVISION == REVISION
    assert sorted(table) == sorted(support.PATHS)
    assert (
        table["onnx/model.onnx"]
        == "8fbea51ea711f2af382e88c833d9e288c6dc82ce5e98421ea61c058ce21a34cb"
    )
    assert (
        table["tokenizer.json"]
        == "77a02c8e164413299b4b4c403b14f8e0e1c1b727db4d46a09d6327b861060a34"
    )
    canonical = json.dumps(table, sort_keys=True, separators=(",", ":")).encode()
    assert support.sha256_hex(canonical) == (
        "1068ee994c017169fcc8cd95d3f0c0b044a1b426aed2e31c1fd24d8c0b067d51"
    )


def test_rule066_build_config(kk):
    config = kk.mod.build_kokoro_config(["af_heart", "am_adam"])
    assert list(config.items()) == [
        ("model_type", "kokoro"),
        ("model_path", "model.onnx"),
        ("voices_dir", "voices"),
        ("vocab_path", "tokenizer.json"),
        ("sample_rate", 24000),
        ("voices", ["af_heart", "am_adam"]),
    ]


def test_rule066_build_config_copies_any_iterable(kk):
    names = ["b", "a"]
    config = kk.mod.build_kokoro_config(names)
    names.append("c")
    assert config["voices"] == ["b", "a"]
    assert kk.mod.build_kokoro_config(iter(("x",)))["voices"] == ["x"]
    assert kk.mod.build_kokoro_config([])["voices"] == []


def test_rule066_catalog_model_type(kk):
    assert kk.mod.KokoroCatalog.model_type == "kokoro"


def test_rule066_not_installed_without_folder_or_config(kk):
    catalog = kk.mod.KokoroCatalog()
    assert catalog.is_installed() is False
    kk.install_dir.mkdir(parents=True)
    (kk.install_dir / "voice.json").write_text("{}", encoding="utf-8")
    (kk.install_dir / "model.onnx").write_bytes(b"m")
    assert catalog.is_installed() is False


def test_rule066_installed_once_config_exists_even_if_empty(kk):
    kk.install_dir.mkdir(parents=True)
    (kk.install_dir / "config.json").write_bytes(b"")
    assert kk.mod.KokoroCatalog().is_installed() is True


def test_rule066_installed_check_reads_the_voices_dir_at_call_time(
    kk, tmp_path, monkeypatch
):
    other = tmp_path / "other"
    (other / "kokoro-multilingual").mkdir(parents=True)
    (other / "kokoro-multilingual" / "config.json").write_bytes(b"{}")
    catalog = kk.mod.KokoroCatalog()
    monkeypatch.setattr(kk.mod, "DENGJEN_KOKORO_VOICES_DIR", os.fspath(other))
    assert catalog.is_installed() is True
