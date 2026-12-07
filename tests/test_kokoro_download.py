"""
Tests for kokoro_download.py: generates the exact config.json dengjen-tts's
kokoro::config::load_config expects, and drives the download/install via the
existing BaseVoiceDownloader machinery. Network is never exercised here --
_do_download_file/stream_to_file are exercised by voice_download.py's own
tests already; these tests cover kokoro_download.py's own logic only.
"""

import hashlib
import io
import json
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.conftest import GLOBAL_PLUGIN_PKG_DIR, load_module_from_path

kokoro_download = load_module_from_path(
    "dengjen_tts_global_plugin._kokoro_download_under_test",
    os.path.join(GLOBAL_PLUGIN_PKG_DIR, "kokoro_download.py"),
    package="dengjen_tts_global_plugin",
)

build_kokoro_config = kokoro_download.build_kokoro_config
KOKORO_PRESET_NAMES = kokoro_download.KOKORO_PRESET_NAMES
KokoroVoiceDownloader = kokoro_download.KokoroVoiceDownloader
KokoroCatalog = kokoro_download.KokoroCatalog


class TestBuildKokoroConfig:
    def test_matches_the_engine_schema_exactly(self):
        config = build_kokoro_config(["af_heart", "am_adam"])

        assert config == {
            "model_type": "kokoro",
            "model_path": "model.onnx",
            "voices_dir": "voices",
            "vocab_path": "tokenizer.json",
            "sample_rate": 24000,
            "voices": ["af_heart", "am_adam"],
        }

    def test_preset_list_has_fifty_four_unique_names(self):
        assert len(KOKORO_PRESET_NAMES) == 54
        assert len(set(KOKORO_PRESET_NAMES)) == 54
        assert "af_heart" in KOKORO_PRESET_NAMES
        assert "zm_yunyang" in KOKORO_PRESET_NAMES

    def test_preset_names_start_with_language_then_gender(self):
        language_by_letter = {
            "a": "American English",
            "b": "British English",
            "e": "Spanish",
            "f": "French",
            "h": "Hindi",
            "i": "Italian",
            "j": "Japanese",
            "p": "Brazilian Portuguese",
            "z": "Mandarin",
        }
        prefixes = [name.split("_")[0] for name in KOKORO_PRESET_NAMES]

        assert {language for language, _gender in prefixes} == set(language_by_letter)
        assert {gender for _language, gender in prefixes} == {"f", "m"}

    def test_downloads_the_full_precision_model(self):
        assert kokoro_download.KOKORO_FULL_PRECISION_MODEL_FILE == "onnx/model.onnx", (
            "quantized variants crash dengjen-tts-grpc.exe"
        )


def _serve(monkeypatch, body, content_length=None):
    """Answer every request with `body`; return the list of requested URLs."""
    seen = []

    @contextmanager
    def follow_redirects(url, label, headers=None, **_kwargs):
        seen.append(url)
        response = MagicMock(status=200)
        response.read = io.BytesIO(body).read
        response.getheader.return_value = str(
            len(body) if content_length is None else content_length
        )
        yield response

    monkeypatch.setattr(kokoro_download, "follow_redirects", follow_redirects)
    return seen


def _pin(monkeypatch, relative_path, content):
    monkeypatch.setitem(
        kokoro_download.KOKORO_SHA256,
        relative_path,
        hashlib.sha256(content).hexdigest(),
    )


class TestPins:
    def test_default_prefix_names_a_commit_not_a_branch(self):
        assert re.fullmatch(r"[0-9a-f]{40}", kokoro_download.KOKORO_REVISION)
        assert kokoro_download.DEFAULT_KOKORO_DOWNLOAD_PREFIX.endswith(
            f"/resolve/{kokoro_download.KOKORO_REVISION}"
        )

    def test_every_downloaded_file_has_a_sha256_and_nothing_else_does(self):
        expected = {"onnx/model.onnx", "tokenizer.json"} | {
            f"voices/{name}.bin" for name in KOKORO_PRESET_NAMES
        }

        assert set(kokoro_download.KOKORO_SHA256) == expected
        for digest in kokoro_download.KOKORO_SHA256.values():
            assert re.fullmatch(r"[0-9a-f]{64}", digest)


class TestDownloadToFile:
    @pytest.mark.parametrize(
        ("body", "content_length"),
        [(b"other", None), (b"short", 10), (b"other", 0)],
        ids=["same-length", "truncated", "no-content-length"],
    )
    def test_rejects_and_deletes_content_that_differs_from_the_pin(
        self, tmp_path, monkeypatch, body, content_length
    ):
        _pin(monkeypatch, "onnx/model.onnx", b"exact")
        _serve(monkeypatch, body, content_length)
        target = tmp_path / "model.onnx"

        with pytest.raises(RuntimeError):
            kokoro_download._download_to_file("onnx/model.onnx", target)

        assert not target.exists()

    def test_keeps_content_that_matches_the_pin(self, tmp_path, monkeypatch):
        _pin(monkeypatch, "onnx/model.onnx", b"exact")
        _serve(monkeypatch, b"exact")
        target = tmp_path / "model.onnx"

        kokoro_download._download_to_file("onnx/model.onnx", target)

        assert target.read_bytes() == b"exact"

    def test_a_mirror_is_held_to_the_same_pin(
        self, tmp_path, monkeypatch, hosting_overrides
    ):
        hosting_overrides["kokoro_download_prefix"] = "https://mirror.example/kokoro"
        _serve(monkeypatch, b"mirror copy")

        with pytest.raises(RuntimeError):
            kokoro_download._download_to_file("tokenizer.json", tmp_path / "t.json")

    def test_a_tampered_file_stops_the_download_work(self, tmp_path, monkeypatch):
        monkeypatch.setattr(kokoro_download, "DENGJEN_KOKORO_VOICES_DIR", str(tmp_path))
        _serve(monkeypatch, b"tampered")
        downloader = KokoroVoiceDownloader(success_callback=lambda: None)
        downloader.download_dir = str(tmp_path / "downloads")
        downloader.progress_dialog = MagicMock()

        with ThreadPoolExecutor() as pool:
            future = pool.submit(downloader._download_work)
        downloader._install = MagicMock()
        downloader._done_callback_wrapper(downloader.done_callback, future)

        assert isinstance(future.exception(), RuntimeError)
        downloader._install.assert_not_called()


class TestDownloadToFileHosting:
    def _capture_url(self, monkeypatch):
        _pin(monkeypatch, "tokenizer.json", b"x")
        _pin(monkeypatch, "voices/af_heart.bin", b"x")
        return _serve(monkeypatch, b"x")

    def test_uses_the_default_prefix_when_unset(
        self, tmp_path, monkeypatch, hosting_overrides
    ):
        seen = self._capture_url(monkeypatch)

        kokoro_download._download_to_file("tokenizer.json", tmp_path / "t.json")

        assert seen == [
            f"{kokoro_download.DEFAULT_KOKORO_DOWNLOAD_PREFIX}/tokenizer.json"
        ]

    def test_uses_the_configured_prefix(self, tmp_path, monkeypatch, hosting_overrides):
        hosting_overrides["kokoro_download_prefix"] = "https://mirror.example/kokoro"
        seen = self._capture_url(monkeypatch)

        kokoro_download._download_to_file("voices/af_heart.bin", tmp_path / "v.bin")

        assert seen == ["https://mirror.example/kokoro/voices/af_heart.bin"]


class TestKokoroVoiceDownloaderInstall:
    def _write_temp(self, tmp_path, name, data):
        path = tmp_path / "downloaded" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_install_writes_config_and_sidecar_and_all_downloaded_files(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(kokoro_download, "DENGJEN_KOKORO_VOICES_DIR", str(tmp_path))
        downloader = KokoroVoiceDownloader(success_callback=lambda: None)
        model_bytes = b"\x00" * 16
        vocab_bytes = b'{"model": {"vocab": {"$": 0}}}'
        voice_bytes = {
            name: bytes([i % 256]) * 4 for i, name in enumerate(KOKORO_PRESET_NAMES)
        }
        # _install now takes file paths (streamed to disk by _download_work),
        # not in-memory bytes -- write the fake downloads to a temp dir first.
        result = {
            "model.onnx": self._write_temp(tmp_path, "model.onnx", model_bytes),
            "tokenizer.json": self._write_temp(tmp_path, "tokenizer.json", vocab_bytes),
            **{
                f"voices/{name}.bin": self._write_temp(
                    tmp_path, f"voices/{name}.bin", data
                )
                for name, data in voice_bytes.items()
            },
        }

        downloader._install(result)

        install_dir = tmp_path / "kokoro-multilingual"
        assert (install_dir / "model.onnx").read_bytes() == model_bytes
        assert (install_dir / "tokenizer.json").read_bytes() == vocab_bytes
        for name, data in voice_bytes.items():
            assert (install_dir / "voices" / f"{name}.bin").read_bytes() == data
        config = json.loads((install_dir / "config.json").read_text())
        assert config["voices"] == KOKORO_PRESET_NAMES
        sidecar = json.loads((install_dir / "voice.json").read_text())
        assert sidecar["model_type"] == "kokoro"

    def test_config_json_is_written_last_so_a_metadata_failure_leaves_nothing_installed(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(kokoro_download, "DENGJEN_KOKORO_VOICES_DIR", str(tmp_path))
        monkeypatch.setattr(
            kokoro_download.voice_metadata,
            "write",
            lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")),
        )
        downloader = KokoroVoiceDownloader(success_callback=lambda: None)
        result = {
            "model.onnx": self._write_temp(tmp_path, "model.onnx", b"\x00"),
            "tokenizer.json": self._write_temp(tmp_path, "tokenizer.json", b"{}"),
            **{
                f"voices/{name}.bin": self._write_temp(
                    tmp_path, f"voices/{name}.bin", b""
                )
                for name in KOKORO_PRESET_NAMES
            },
        }

        with pytest.raises(kokoro_download.VoiceInstallError):
            downloader._install(result)

        install_dir = tmp_path / "kokoro-multilingual"
        assert not (install_dir / "config.json").exists()


def _fake_download(tmp_path):
    names = ["model.onnx", "tokenizer.json"] + [
        f"voices/{name}.bin" for name in KOKORO_PRESET_NAMES
    ]
    result = {}
    for name in names:
        path = tmp_path / "downloaded" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"new")
        result[name] = path
    return result


def _disk_full(*args, **kwargs):
    raise OSError("disk full")


class TestStagedInstall:
    @pytest.fixture
    def voices_dir(self, tmp_path, monkeypatch):
        directory = tmp_path / "voices" / "kokoro"
        monkeypatch.setattr(
            kokoro_download, "DENGJEN_KOKORO_VOICES_DIR", str(directory)
        )
        return directory

    def _install(self, tmp_path):
        KokoroVoiceDownloader(success_callback=lambda: None)._install(
            _fake_download(tmp_path)
        )

    def _previous_install(self, voices_dir):
        install_dir = voices_dir / "kokoro-multilingual"
        install_dir.mkdir(parents=True)
        (install_dir / "model.onnx").write_bytes(b"old")
        (install_dir / "stale.bin").write_bytes(b"old")
        return install_dir

    def _fail_at(self, monkeypatch, step):
        real_write_text = Path.write_text

        def write_text(path, *args, **kwargs):
            if path.name == "config.json":
                _disk_full()
            return real_write_text(path, *args, **kwargs)

        targets = {
            "copy": (shutil, "copy", _disk_full),
            "metadata": (kokoro_download.voice_metadata, "write", _disk_full),
            "config": (Path, "write_text", write_text),
        }
        monkeypatch.setattr(*targets[step])

    @pytest.mark.parametrize("step", ["copy", "metadata", "config"])
    def test_a_failed_step_leaves_no_voice_folder(
        self, tmp_path, monkeypatch, voices_dir, step
    ):
        self._fail_at(monkeypatch, step)

        with pytest.raises(kokoro_download.VoiceInstallError):
            self._install(tmp_path)

        assert [p for p in voices_dir.parent.rglob("*") if p.is_file()] == []
        assert not (voices_dir / "kokoro-multilingual").exists()

    def test_a_failed_reinstall_keeps_the_previous_voice(
        self, tmp_path, monkeypatch, voices_dir
    ):
        install_dir = self._previous_install(voices_dir)
        self._fail_at(monkeypatch, "config")

        with pytest.raises(kokoro_download.VoiceInstallError):
            self._install(tmp_path)

        assert (install_dir / "model.onnx").read_bytes() == b"old"

    def test_a_failed_swap_restores_the_previous_voice(
        self, tmp_path, monkeypatch, voices_dir
    ):
        install_dir = self._previous_install(voices_dir)
        real_rename = Path.rename

        def rename(path, target):
            if path.name.startswith(".kokoro-install-"):
                _disk_full()
            return real_rename(path, target)

        monkeypatch.setattr(Path, "rename", rename)

        with pytest.raises(kokoro_download.VoiceInstallError):
            self._install(tmp_path)

        assert (install_dir / "model.onnx").read_bytes() == b"old"

    def test_a_failed_restore_keeps_the_only_copy(
        self, tmp_path, monkeypatch, voices_dir
    ):
        install_dir = self._previous_install(voices_dir)
        real_rename = Path.rename

        def rename(path, target):
            if Path(target) == install_dir:
                _disk_full()
            return real_rename(path, target)

        monkeypatch.setattr(Path, "rename", rename)

        with pytest.raises(kokoro_download.VoiceInstallError):
            self._install(tmp_path)

        backup = voices_dir.parent / ".kokoro-previous"
        assert (backup / "model.onnx").read_bytes() == b"old"

    def test_a_retry_restores_a_voice_stranded_by_a_crash(
        self, tmp_path, monkeypatch, voices_dir
    ):
        install_dir = self._previous_install(voices_dir)
        install_dir.rename(voices_dir.parent / ".kokoro-previous")
        self._fail_at(monkeypatch, "copy")

        with pytest.raises(kokoro_download.VoiceInstallError):
            self._install(tmp_path)

        assert (install_dir / "model.onnx").read_bytes() == b"old"

    def test_leftovers_of_an_interrupted_install_are_removed(
        self, tmp_path, voices_dir
    ):
        self._previous_install(voices_dir)
        for name in (".kokoro-install-dead", ".kokoro-previous"):
            leftover = voices_dir.parent / name
            leftover.mkdir()
            (leftover / "model.onnx").write_bytes(b"dead")

        self._install(tmp_path)

        assert [p.name for p in voices_dir.parent.iterdir()] == ["kokoro"]

    def test_a_reinstall_replaces_the_previous_voice_and_cleans_up(
        self, tmp_path, voices_dir
    ):
        install_dir = self._previous_install(voices_dir)

        self._install(tmp_path)

        assert (install_dir / "model.onnx").read_bytes() == b"new"
        assert not (install_dir / "stale.bin").exists()
        assert [p.name for p in voices_dir.parent.iterdir()] == ["kokoro"]
        assert [p.name for p in voices_dir.iterdir()] == ["kokoro-multilingual"]


class TestKokoroCatalog:
    def test_model_type_is_kokoro(self):
        assert KokoroCatalog().model_type == "kokoro"

    def test_is_installed_false_when_directory_absent(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            kokoro_download, "DENGJEN_KOKORO_VOICES_DIR", str(tmp_path / "absent")
        )
        assert KokoroCatalog().is_installed() is False

    def test_is_installed_true_once_config_exists(self, tmp_path, monkeypatch):
        monkeypatch.setattr(kokoro_download, "DENGJEN_KOKORO_VOICES_DIR", str(tmp_path))
        install_dir = tmp_path / "kokoro-multilingual"
        install_dir.mkdir()
        (install_dir / "config.json").write_text("{}")
        assert KokoroCatalog().is_installed() is True
