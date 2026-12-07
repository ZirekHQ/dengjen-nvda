"""
Tests for piper_plus_download.py: verifies all 6 Piper-Plus languages and all
7 published Piper-Plus voice models, commit/SHA-256 pinning, config enrichment,
verified sibling-model reuse, hard-link/copy installation, multi-language
failure rollback, and hosting overrides.
"""

import hashlib
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.conftest import GLOBAL_PLUGIN_PKG_DIR, load_module_from_path

piper_plus_download = load_module_from_path(
    "dengjen_tts_global_plugin._piper_plus_download_under_test",
    os.path.join(GLOBAL_PLUGIN_PKG_DIR, "piper_plus_download.py"),
    package="dengjen_tts_global_plugin",
)

PIPER_PLUS_LANGUAGES = piper_plus_download.PIPER_PLUS_LANGUAGES
PIPER_PLUS_MODELS = piper_plus_download.PIPER_PLUS_MODELS
PiperPlusVoiceDownloader = piper_plus_download.PiperPlusVoiceDownloader
build_piper_plus_config = piper_plus_download.build_piper_plus_config
get_all_piper_plus_voices = piper_plus_download.get_all_piper_plus_voices
get_available_piper_plus_voices = piper_plus_download.get_available_piper_plus_voices


class TestPiperPlusCatalogDefinitions:
    """Verify catalog definitions, commit/checksum pins, and voice expansion."""

    def test_covers_all_six_piper_plus_languages(self):
        codes = [lang.code for lang in PIPER_PLUS_LANGUAGES]
        assert codes == ["ja_JP", "en_US", "zh_CN", "es_ES", "fr_FR", "pt_BR"]

    def test_covers_all_seven_piper_plus_models_with_commit_and_sha256_pins(self):
        model_ids = [m.model_id for m in PIPER_PLUS_MODELS]
        assert model_ids == [
            "tsukuyomi_chan",
            "tsukuyomi_zs",
            "css10_ja_6lang",
            "mera_multilingual",
            "piper_plus_base",
            "css10_ja",
            "piper_ljspeech",
        ]
        for spec in PIPER_PLUS_MODELS:
            assert re.fullmatch(r"[0-9a-f]{40}", spec.commit)
            assert re.fullmatch(r"[0-9a-f]{64}", spec.onnx_sha256)
            assert re.fullmatch(r"[0-9a-f]{64}", spec.config_sha256)

    def test_expands_thirty_two_language_voice_entries(self, tmp_path):
        voices = get_all_piper_plus_voices(tmp_path)
        assert len(voices) == 32
        keys = {v.key for v in voices}
        assert "ja_JP-tsukuyomi_chan-medium" in keys
        assert "en_US-tsukuyomi_chan-medium" in keys
        assert "zh_CN-tsukuyomi_chan-medium" in keys
        assert "es_ES-tsukuyomi_chan-medium" in keys
        assert "fr_FR-tsukuyomi_chan-medium" in keys
        assert "pt_BR-tsukuyomi_chan-medium" in keys
        assert "ja_JP-css10_ja-medium" in keys
        assert "en_US-piper_ljspeech-medium" in keys

    def test_available_voices_excludes_already_installed_entries(self, tmp_path):
        installed_dir = tmp_path / "ja_JP-tsukuyomi_chan-medium"
        installed_dir.mkdir(parents=True)
        (installed_dir / "ja_JP-tsukuyomi_chan-medium.onnx").write_bytes(b"model")
        (installed_dir / "ja_JP-tsukuyomi_chan-medium.onnx.json").write_text("{}")

        missing_onnx_dir = tmp_path / "en_US-tsukuyomi_chan-medium"
        missing_onnx_dir.mkdir(parents=True)
        (missing_onnx_dir / "en_US-tsukuyomi_chan-medium.onnx.json").write_text("{}")

        available = get_available_piper_plus_voices(tmp_path)
        available_keys = {v.key for v in available}
        assert "ja_JP-tsukuyomi_chan-medium" not in available_keys
        assert "en_US-tsukuyomi_chan-medium" in available_keys
        assert len(available) == 31


class TestBuildPiperPlusConfig:
    """Verify per-language metadata stamping in generated config JSON."""

    def test_stamps_language_and_piper_plus_metadata(self, tmp_path):
        voice = next(
            v
            for v in get_all_piper_plus_voices(tmp_path)
            if v.key == "ja_JP-tsukuyomi_chan-medium"
        )
        raw = {"audio": {"sample_rate": 22050}, "phoneme_type": "multilingual"}
        enriched = build_piper_plus_config(raw, voice)

        assert enriched["dataset"] == "tsukuyomi_chan"
        assert enriched["language"]["code"] == "ja_JP"
        assert enriched["language"]["family"] == "ja"
        assert enriched["piper_plus"] == {
            "repo_id": "ayousanz/piper-plus-tsukuyomi-chan",
            "commit": voice.spec.commit,
            "model_id": "tsukuyomi_chan",
            "phoneme_type": "multilingual",
            "language_code": "ja_JP",
            "language_family": "ja",
            "language_id": 0,
        }

    def test_omits_language_id_for_single_language_models(self, tmp_path):
        """Ensure single-language models without language embeddings omit language_id."""
        voices = {v.key: v for v in get_all_piper_plus_voices(tmp_path)}
        for key in ("ja_JP-css10_ja-medium", "en_US-piper_ljspeech-medium"):
            voice = voices[key]
            assert voice.language_id is None
            enriched = build_piper_plus_config({}, voice)
            assert "language_id" not in enriched["piper_plus"]


class TestDownloadToFileAndCaching:
    """Verify URL pinning, size/SHA-256 checks, progress forwarding, and sibling reuse."""

    def _fake_follow_redirects(self, content_length, seen_urls=None):
        @contextmanager
        def follow_redirects(url, label, headers=None, **_kwargs):
            if seen_urls is not None:
                seen_urls.append(url)
            response = MagicMock()
            response.getheader.return_value = content_length
            yield response

        return follow_redirects

    def test_raises_and_deletes_the_file_when_the_size_does_not_match(
        self, tmp_path, monkeypatch
    ):
        spec = PIPER_PLUS_MODELS[0]
        payload = b"short"
        digest = hashlib.sha256(payload).hexdigest()
        monkeypatch.setattr(
            piper_plus_download, "follow_redirects", self._fake_follow_redirects("10")
        )
        monkeypatch.setattr(
            piper_plus_download,
            "stream_to_file",
            lambda _resp, target_file, _size, _cb, **_kw: Path(target_file).write_bytes(
                payload
            ),
        )
        target = tmp_path / "model.onnx"

        with pytest.raises(RuntimeError, match="size"):
            piper_plus_download._download_to_file(
                spec, spec.onnx_path, digest, target, max_bytes=spec.onnx_size
            )

        assert not target.exists()

    def test_raises_and_deletes_the_file_when_sha256_does_not_match(
        self, tmp_path, monkeypatch
    ):
        """Ensure missing Content-Length still fails if SHA-256 does not match."""
        spec = PIPER_PLUS_MODELS[0]
        monkeypatch.setattr(
            piper_plus_download,
            "follow_redirects",
            self._fake_follow_redirects("not-a-number"),
        )

        def _fake_stream(_resp, target_file, total_size, cb, **_kw):
            assert total_size == 0
            cb(50)
            Path(target_file).write_bytes(b"corrupted")

        monkeypatch.setattr(piper_plus_download, "stream_to_file", _fake_stream)
        progress_seen = []
        target = tmp_path / "model.onnx"

        with pytest.raises(RuntimeError, match="SHA-256"):
            piper_plus_download._download_to_file(
                spec,
                spec.onnx_path,
                "0" * 64,
                target,
                progress_callback=progress_seen.append,
                max_bytes=spec.onnx_size,
            )

        assert progress_seen == [50]
        assert not target.exists()

    def test_uses_hosting_override_and_pinned_commit_sha(
        self, tmp_path, monkeypatch, hosting_overrides
    ):
        hosting_overrides["piper_plus_download_prefix"] = "https://mirror.example/hf"
        spec = PIPER_PLUS_MODELS[0]
        payload = b'{"ok": true}'
        digest = hashlib.sha256(payload).hexdigest()
        seen = []

        monkeypatch.setattr(
            piper_plus_download,
            "follow_redirects",
            self._fake_follow_redirects(str(len(payload)), seen_urls=seen),
        )
        monkeypatch.setattr(
            piper_plus_download,
            "stream_to_file",
            lambda _resp, target_file, _size, cb, **_kw: (
                cb(100),
                Path(target_file).write_bytes(payload),
            ),
        )

        piper_plus_download._download_to_file(
            spec,
            spec.config_path,
            digest,
            tmp_path / "cfg.json",
            max_bytes=spec.config_size,
        )

        assert seen == [
            f"https://mirror.example/hf/{spec.repo_id}/resolve/{spec.commit}/{spec.config_path}"
        ]

    def test_find_cached_sibling_onnx_validates_sha256_and_downloads_pinned_config(
        self, tmp_path, monkeypatch
    ):
        """Ensure sibling reuse verifies `.onnx` SHA-256 and still fetches pinned config."""
        voices_root = tmp_path / "voices"
        dl_dir = tmp_path / "dl"
        dl_dir.mkdir()
        base_spec = PIPER_PLUS_MODELS[0]
        good_bytes = b"verified-onnx"
        good_sha = hashlib.sha256(good_bytes).hexdigest()
        spec = type(base_spec)(**{**base_spec.__dict__, "onnx_sha256": good_sha})

        bad_key = "ja_JP-tsukuyomi_chan-medium"
        bad_dir = voices_root / bad_key
        bad_dir.mkdir(parents=True)
        (bad_dir / f"{bad_key}.onnx").write_bytes(b"truncated")

        assert piper_plus_download._find_cached_sibling_onnx(spec, voices_root) is None

        good_key = "en_US-tsukuyomi_chan-medium"
        good_dir = voices_root / good_key
        good_dir.mkdir()
        (good_dir / f"{good_key}.onnx").write_bytes(good_bytes)
        # Even a modified sibling `.onnx.json` cannot bypass pinned config verification.
        (good_dir / f"{good_key}.onnx.json").write_text("{}")

        cached = piper_plus_download._find_cached_sibling_onnx(spec, voices_root)
        assert cached == good_dir / f"{good_key}.onnx"

        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(voices_root)
        )
        base_voice = next(
            v
            for v in get_all_piper_plus_voices(voices_root)
            if v.key == "zh_CN-tsukuyomi_chan-medium"
        )
        voice = type(base_voice)(**{**base_voice.__dict__, "spec": spec})
        downloader = PiperPlusVoiceDownloader(voice, success_callback=lambda: None)
        downloader.download_dir = str(dl_dir)
        downloader.update_progress = lambda _pct: None
        downloader._report_progress = lambda _pct, _msg: None

        downloaded_paths = []

        def _fake_download(
            _spec, rel_path, sha, target_path, progress_callback=None, **_kw
        ):
            downloaded_paths.append((rel_path, sha))
            progress_callback(100)
            Path(target_path).write_text('{"phoneme_type": "multilingual"}')

        monkeypatch.setattr(piper_plus_download, "_download_to_file", _fake_download)

        out = downloader._download_work()
        assert out["model.onnx"] == good_dir / f"{good_key}.onnx"
        assert out["config.json"] == dl_dir / "config.json"
        assert downloaded_paths == [(spec.config_path, spec.config_sha256)]

    def test_find_cached_sibling_onnx_logs_warning_and_falls_back_on_oserror(
        self, tmp_path, monkeypatch
    ):
        """Ensure sibling `.onnx` read errors are logged before continuing/downloading."""
        voices_root = tmp_path / "voices"
        base_spec = PIPER_PLUS_MODELS[0]
        good_bytes = b"verified-onnx"
        good_sha = hashlib.sha256(good_bytes).hexdigest()
        spec = type(base_spec)(**{**base_spec.__dict__, "onnx_sha256": good_sha})

        unreadable_key = "ja_JP-tsukuyomi_chan-medium"
        unreadable_dir = voices_root / unreadable_key
        unreadable_dir.mkdir(parents=True)
        unreadable_onnx = unreadable_dir / f"{unreadable_key}.onnx"
        unreadable_onnx.write_bytes(good_bytes)

        real_sha256 = piper_plus_download._sha256_file

        def _flaky_sha256(path):
            if path == unreadable_onnx:
                raise OSError("disk read failure")
            return real_sha256(path)

        monkeypatch.setattr(piper_plus_download, "_sha256_file", _flaky_sha256)
        piper_plus_download.log.warning.reset_mock()

        assert piper_plus_download._find_cached_sibling_onnx(spec, voices_root) is None
        assert piper_plus_download.log.warning.call_count == 1
        logged_msg = piper_plus_download.log.warning.call_args[0][0]
        assert str(unreadable_onnx) in logged_msg
        assert piper_plus_download.log.warning.call_args[1].get("exc_info") is True

        good_key = "en_US-tsukuyomi_chan-medium"
        good_dir = voices_root / good_key
        good_dir.mkdir()
        good_onnx = good_dir / f"{good_key}.onnx"
        good_onnx.write_bytes(good_bytes)

        cached = piper_plus_download._find_cached_sibling_onnx(spec, voices_root)
        assert cached == good_onnx


class TestDownloadSizeCaps:
    """A body larger than the pinned asset size stops the download."""

    _CHUNK = 4096

    @pytest.mark.parametrize(
        "asset, pinned_size",
        [("model.onnx", 39_652_717), ("config.json", 6_901)],
    )
    def test_stops_a_body_larger_than_the_pinned_size(
        self, tmp_path, monkeypatch, asset, pinned_size
    ):
        served = []

        def _read(_size):
            if sum(served) > pinned_size + 3 * self._CHUNK:
                return b""
            served.append(self._CHUNK)
            return bytes(self._CHUNK)

        @contextmanager
        def follow_redirects(url, label, headers=None, **_kwargs):
            response = MagicMock(status=200)
            response.getheader.return_value = None
            response.read.side_effect = _read
            yield response

        monkeypatch.setattr(piper_plus_download, "follow_redirects", follow_redirects)
        cached = tmp_path / "cached.onnx" if asset == "config.json" else None
        monkeypatch.setattr(
            piper_plus_download, "_find_cached_sibling_onnx", lambda *_: cached
        )
        voice = get_all_piper_plus_voices(tmp_path)[0]
        downloader = PiperPlusVoiceDownloader(voice, success_callback=lambda: None)
        downloader.download_dir = str(tmp_path / "dl")
        downloader.update_progress = lambda _pct: None
        downloader._report_progress = lambda _pct, _msg: None

        with pytest.raises(RuntimeError, match=f"{pinned_size}-byte limit"):
            downloader._download_work()

        assert not (tmp_path / "dl" / asset).exists()
        assert sum(served) <= pinned_size + self._CHUNK

    def test_accepts_a_body_of_exactly_the_limit(self, tmp_path, monkeypatch):
        payload = b"abcd"
        chunks = iter([payload, b""])

        @contextmanager
        def follow_redirects(url, label, headers=None, **_kwargs):
            response = MagicMock(status=200)
            response.getheader.return_value = str(len(payload))
            response.read.side_effect = lambda _size: next(chunks)
            yield response

        monkeypatch.setattr(piper_plus_download, "follow_redirects", follow_redirects)
        spec = PIPER_PLUS_MODELS[0]
        target = tmp_path / "model.onnx"

        piper_plus_download._download_to_file(
            spec,
            spec.onnx_path,
            hashlib.sha256(payload).hexdigest(),
            target,
            max_bytes=len(payload),
        )

        assert target.read_bytes() == payload

    def test_pins_the_size_of_every_model_asset(self):
        sizes = {m.model_id: (m.onnx_size, m.config_size) for m in PIPER_PLUS_MODELS}

        assert sizes == {
            "tsukuyomi_chan": (39_652_717, 6_901),
            "tsukuyomi_zs": (40_048_610, 6_517),
            "css10_ja_6lang": (39_652_717, 5_912),
            "mera_multilingual": (39_414_322, 5_898),
            "piper_plus_base": (40_777_457, 6_417),
            "css10_ja": (63_360_145, 2_718),
            "piper_ljspeech": (63_516_050, 7_104),
        }


class TestPiperPlusVoiceDownloaderInstall:
    """Verify installation, hard-linking, copy fallback, progress, and rollback."""

    def _write_temp(self, tmp_path, name, data):
        path = tmp_path / "downloaded" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_install_single_language_writes_onnx_sidecar_and_config(
        self, tmp_path, monkeypatch
    ):
        voices_root = tmp_path / "voices"
        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(voices_root)
        )
        voice = next(
            v
            for v in get_all_piper_plus_voices(voices_root)
            if v.key == "ja_JP-tsukuyomi_chan-medium"
        )
        downloader = PiperPlusVoiceDownloader(voice, success_callback=lambda: None)
        result = {
            "model.onnx": self._write_temp(tmp_path, "model.onnx", b"\x00" * 16),
            "config.json": self._write_temp(
                tmp_path,
                "config.json",
                b'{"audio": {"sample_rate": 22050}, "phoneme_type": "multilingual"}',
            ),
        }

        downloader._install(result)

        install_dir = voices_root / "ja_JP-tsukuyomi_chan-medium"
        assert (
            install_dir / "ja_JP-tsukuyomi_chan-medium.onnx"
        ).read_bytes() == b"\x00" * 16
        sidecar = json.loads((install_dir / "voice.json").read_text("utf-8"))
        assert sidecar["model_type"] == "piper-plus"
        assert sidecar["language"] == "ja_JP"
        config = json.loads(
            (install_dir / "ja_JP-tsukuyomi_chan-medium.onnx.json").read_text("utf-8")
        )
        assert config["piper_plus"]["language_id"] == 0

    def test_install_all_languages_hardlinks_shared_onnx_and_falls_back_to_copy(
        self, tmp_path, monkeypatch
    ):
        """Ensure multi-language install hard-links `.onnx` and falls back cleanly."""
        voices_root = tmp_path / "voices"
        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(voices_root)
        )
        voice = next(
            v
            for v in get_all_piper_plus_voices(voices_root)
            if v.key == "ja_JP-tsukuyomi_chan-medium"
        )
        downloader = PiperPlusVoiceDownloader(
            voice, success_callback=lambda: None, install_all_languages=True
        )
        result = {
            "model.onnx": self._write_temp(tmp_path, "model.onnx", b"onnx-bytes"),
            "config.json": self._write_temp(
                tmp_path, "config.json", b'{"phoneme_type": "multilingual"}'
            ),
        }

        downloader._install(result)

        inodes = set()
        for lang_code in ("ja_JP", "en_US", "zh_CN", "es_ES", "fr_FR", "pt_BR"):
            key = f"{lang_code}-tsukuyomi_chan-medium"
            onnx_path = voices_root / key / f"{key}.onnx"
            assert onnx_path.read_bytes() == b"onnx-bytes"
            assert (voices_root / key / f"{key}.onnx.json").is_file()
            inodes.add(onnx_path.stat().st_ino)
        assert len(inodes) == 1

        fallback_root = tmp_path / "fallback_voices"
        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(fallback_root)
        )
        monkeypatch.setattr(
            piper_plus_download.os,
            "link",
            lambda *_args: (_ for _ in ()).throw(OSError("cross-device link")),
        )
        downloader._install(result)
        assert (
            fallback_root
            / "pt_BR-tsukuyomi_chan-medium"
            / "pt_BR-tsukuyomi_chan-medium.onnx"
        ).read_bytes() == b"onnx-bytes"

    def test_multi_language_failure_rolls_back_all_directories_from_run(
        self, tmp_path, monkeypatch
    ):
        """Ensure failing partway through all-languages cleans up newly written dirs."""
        voices_root = tmp_path / "voices"
        preexisting = voices_root / "ja_JP-tsukuyomi_chan-medium"
        preexisting.mkdir(parents=True)
        (preexisting / "ja_JP-tsukuyomi_chan-medium.onnx").write_bytes(b"kept")
        (preexisting / "voice.json").write_text('{"model_type": "piper-plus"}')
        (preexisting / "ja_JP-tsukuyomi_chan-medium.onnx.json").write_text("{}")

        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(voices_root)
        )
        real_write = piper_plus_download.voice_metadata.write
        calls = 0

        def _fail_on_third_language(install_dir, metadata):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("disk full partway through")
            real_write(install_dir, metadata)

        monkeypatch.setattr(
            piper_plus_download.voice_metadata, "write", _fail_on_third_language
        )
        voice = next(
            v
            for v in get_all_piper_plus_voices(voices_root)
            if v.key == "en_US-tsukuyomi_chan-medium"
        )
        downloader = PiperPlusVoiceDownloader(
            voice, success_callback=lambda: None, install_all_languages=True
        )
        result = {
            "model.onnx": self._write_temp(tmp_path, "model.onnx", b"new-bytes"),
            "config.json": self._write_temp(tmp_path, "config.json", b"{}"),
        }

        with pytest.raises(piper_plus_download.VoiceInstallError):
            downloader._install(result)

        remaining = sorted(p.name for p in voices_root.iterdir())
        assert remaining == ["ja_JP-tsukuyomi_chan-medium"]
        assert (
            preexisting / "ja_JP-tsukuyomi_chan-medium.onnx"
        ).read_bytes() == b"kept"
        assert (
            preexisting / "ja_JP-tsukuyomi_chan-medium.onnx.json"
        ).read_text() == "{}"

    def test_atomic_staging_preserves_existing_files_on_copy_or_write_failure(
        self, tmp_path, monkeypatch
    ):
        """Ensure failed copyfile or config write leaves existing destination intact."""
        src = tmp_path / "src.onnx"
        src.write_bytes(b"new-model")
        dst = tmp_path / "dst.onnx"
        dst.write_bytes(b"existing-intact-model")

        monkeypatch.setattr(
            piper_plus_download.os,
            "link",
            lambda *_args: (_ for _ in ()).throw(OSError("no hardlink")),
        )

        def _failing_copy(_src_p, dst_p):
            Path(dst_p).write_bytes(b"half")
            raise OSError("disk full mid-copy")

        monkeypatch.setattr(piper_plus_download.shutil, "copyfile", _failing_copy)

        with pytest.raises(OSError, match="disk full mid-copy"):
            piper_plus_download._link_or_copy_file(src, dst)

        assert dst.read_bytes() == b"existing-intact-model"
        assert sorted(p.name for p in tmp_path.iterdir()) == ["dst.onnx", "src.onnx"]

        cfg = tmp_path / "dst.onnx.json"
        cfg.write_text('{"intact": true}', encoding="utf-8")
        monkeypatch.setattr(
            piper_plus_download.os,
            "replace",
            lambda *_args: (_ for _ in ()).throw(PermissionError("locked")),
        )
        with pytest.raises(PermissionError, match="locked"):
            piper_plus_download._write_text_atomic(cfg, '{"broken": false}')

        assert cfg.read_text(encoding="utf-8") == '{"intact": true}'
        assert sorted(p.name for p in tmp_path.iterdir()) == [
            "dst.onnx",
            "dst.onnx.json",
            "src.onnx",
        ]

    def test_rollback_logs_warning_when_rmtree_fails_and_preserves_install_error(
        self, tmp_path, monkeypatch
    ):
        """Ensure failed rollback cleanup logs a warning without masking VoiceInstallError."""
        voices_root = tmp_path / "voices"
        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(voices_root)
        )

        def _fail_write(_install_dir, _metadata):
            raise OSError("metadata write failed")

        def _fail_rmtree(_path):
            raise PermissionError("file locked on Windows")

        monkeypatch.setattr(piper_plus_download.voice_metadata, "write", _fail_write)
        monkeypatch.setattr(piper_plus_download.shutil, "rmtree", _fail_rmtree)
        piper_plus_download.log.warning.reset_mock()

        voice = get_all_piper_plus_voices(voices_root)[0]
        downloader = PiperPlusVoiceDownloader(voice, success_callback=lambda: None)
        result = {
            "model.onnx": self._write_temp(tmp_path, "model.onnx", b"new-bytes"),
            "config.json": self._write_temp(tmp_path, "config.json", b"{}"),
        }

        with pytest.raises(piper_plus_download.VoiceInstallError) as exc_info:
            downloader._install(result)

        assert isinstance(exc_info.value.__cause__, OSError)
        assert "metadata write failed" in str(exc_info.value.__cause__)
        assert piper_plus_download.log.warning.called

    def test_install_rolls_back_on_unexpected_exception_and_raises_voice_install_error(
        self, tmp_path, monkeypatch
    ):
        """Ensure non-OSError exceptions still roll back directories and wrap cause."""
        voices_root = tmp_path / "voices"
        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(voices_root)
        )

        def _raise_runtime_error(_install_dir, _metadata):
            raise RuntimeError("unexpected metadata bug")

        monkeypatch.setattr(
            piper_plus_download.voice_metadata, "write", _raise_runtime_error
        )
        voice = get_all_piper_plus_voices(voices_root)[0]
        downloader = PiperPlusVoiceDownloader(voice, success_callback=lambda: None)
        result = {
            "model.onnx": self._write_temp(tmp_path, "model.onnx", b"new-bytes"),
            "config.json": self._write_temp(tmp_path, "config.json", b"{}"),
        }

        with pytest.raises(piper_plus_download.VoiceInstallError) as exc_info:
            downloader._install(result)

        assert isinstance(exc_info.value.__cause__, RuntimeError)
        assert "unexpected metadata bug" in str(exc_info.value.__cause__)
        assert not (voices_root / voice.key).exists()

    def test_install_preserves_preexisting_incomplete_directory_on_rollback_and_cleans_backups(
        self, tmp_path, monkeypatch
    ):
        """Ensure repairing an incomplete directory keeps pre-existing files on failure."""
        voices_root = tmp_path / "voices"
        incomplete = voices_root / "ja_JP-tsukuyomi_chan-medium"
        incomplete.mkdir(parents=True)
        (incomplete / "ja_JP-tsukuyomi_chan-medium.onnx.json").write_text(
            '{"preexisting": true}', encoding="utf-8"
        )
        (incomplete / "voice.json").write_text(
            '{"model_type": "custom-old"}', encoding="utf-8"
        )
        (incomplete / "notes.txt").write_text("user note", encoding="utf-8")

        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(voices_root)
        )
        real_write = piper_plus_download.voice_metadata.write
        calls = 0

        def _fail_on_second_language(install_dir, metadata):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("second language failed")
            real_write(install_dir, metadata)

        monkeypatch.setattr(
            piper_plus_download.voice_metadata, "write", _fail_on_second_language
        )
        voice = next(
            v
            for v in get_all_piper_plus_voices(voices_root)
            if v.key == "ja_JP-tsukuyomi_chan-medium"
        )
        downloader = PiperPlusVoiceDownloader(
            voice, success_callback=lambda: None, install_all_languages=True
        )
        result = {
            "model.onnx": self._write_temp(tmp_path, "model.onnx", b"new-onnx"),
            "config.json": self._write_temp(
                tmp_path, "config.json", b'{"phoneme_type": "multilingual"}'
            ),
        }

        with pytest.raises(piper_plus_download.VoiceInstallError):
            downloader._install(result)

        assert sorted(p.name for p in voices_root.iterdir()) == [
            "ja_JP-tsukuyomi_chan-medium"
        ]
        assert sorted(p.name for p in incomplete.iterdir()) == [
            "ja_JP-tsukuyomi_chan-medium.onnx.json",
            "notes.txt",
            "voice.json",
        ]
        assert (incomplete / "ja_JP-tsukuyomi_chan-medium.onnx.json").read_text(
            encoding="utf-8"
        ) == '{"preexisting": true}'
        assert (incomplete / "voice.json").read_text(
            encoding="utf-8"
        ) == '{"model_type": "custom-old"}'
        assert (incomplete / "notes.txt").read_text(encoding="utf-8") == "user note"

        monkeypatch.setattr(piper_plus_download.voice_metadata, "write", real_write)
        downloader._install(result)

        assert (incomplete / "ja_JP-tsukuyomi_chan-medium.onnx").read_bytes() == (
            b"new-onnx"
        )
        assert (incomplete / "notes.txt").read_text(encoding="utf-8") == "user note"
        assert not any(p.name.endswith(".bak") for p in incomplete.iterdir())

    def test_atomic_staging_uses_unique_uuid_temp_names(self, tmp_path, monkeypatch):
        """Ensure concurrent staging calls do not share a single PID-based temp path."""
        src = tmp_path / "src.bin"
        src.write_bytes(b"payload")
        dst = tmp_path / "dst.bin"
        seen_tmp_names = []
        real_replace = piper_plus_download.os.replace

        def _spy_replace(tmp_p, dst_p):
            seen_tmp_names.append(Path(tmp_p).name)
            real_replace(tmp_p, dst_p)

        monkeypatch.setattr(piper_plus_download.os, "replace", _spy_replace)
        piper_plus_download._link_or_copy_file(src, dst)
        piper_plus_download._write_text_atomic(tmp_path / "cfg.json", "{}")

        assert len(seen_tmp_names) == 2
        assert seen_tmp_names[0] != seen_tmp_names[1]
        assert re.fullmatch(r"\.dst\.bin\.[0-9a-f]{32}\.tmp", seen_tmp_names[0])
        assert re.fullmatch(r"\.cfg\.json\.[0-9a-f]{32}\.tmp", seen_tmp_names[1])

    def test_repair_rollback_and_backup_helpers_log_warnings_on_oserror(
        self, tmp_path, monkeypatch
    ):
        """Ensure repair staging and cleanup helpers log OSError warnings safely."""
        bad_bak = tmp_path / "missing.bak"
        target = tmp_path / "target.json"
        piper_plus_download.log.warning.reset_mock()
        piper_plus_download._restore_file_backups([(bad_bak, target)])
        assert piper_plus_download.log.warning.call_count == 1

        locked_file = tmp_path / "locked.onnx"
        locked_file.write_bytes(b"x")
        monkeypatch.setattr(
            Path,
            "unlink",
            lambda *_a, **_kw: (_ for _ in ()).throw(PermissionError("locked")),
        )
        piper_plus_download.log.warning.reset_mock()
        piper_plus_download._cleanup_rollback_files([locked_file])
        piper_plus_download._discard_file_backups([(locked_file, target)])
        assert piper_plus_download.log.warning.call_count == 2
        piper_plus_download._link_or_copy_file(locked_file, locked_file)
        piper_plus_download._cleanup_rollback_dirs([tmp_path / "nonexistent_dir"])
        voice = get_all_piper_plus_voices(tmp_path)[0]
        downloader = PiperPlusVoiceDownloader(voice, success_callback=lambda: None)
        assert voice.key in downloader._progress_title()
        assert voice.key in downloader._success_message()
        assert voice.key in downloader._failure_message()

    def test_stage_repair_targets_cleans_up_backup_when_copyfile_raises(
        self, tmp_path, monkeypatch
    ):
        """Ensure failed backup creation cleans up any partial `.bak` file."""
        install_dir = tmp_path / "ja_JP-tsukuyomi_chan-medium"
        install_dir.mkdir()
        (install_dir / "voice.json").write_text("{}", encoding="utf-8")

        def _fail_copy(_src, dst_p):
            Path(dst_p).write_bytes(b"partial")
            raise OSError("backup copy failed")

        monkeypatch.setattr(piper_plus_download.shutil, "copyfile", _fail_copy)
        rollback_files = []
        backups = []

        with pytest.raises(OSError, match="backup copy failed"):
            piper_plus_download._stage_repair_targets(
                install_dir,
                "ja_JP-tsukuyomi_chan-medium",
                rollback_files,
                backups,
            )

        assert backups == []
        assert [p.name for p in install_dir.iterdir()] == ["voice.json"]

    @pytest.mark.parametrize(
        "bad_config_bytes",
        [b"[]", b'"not-a-dict"', b"{malformed"],
    )
    def test_rejects_non_dict_or_malformed_config_and_missing_keys(
        self, tmp_path, monkeypatch, bad_config_bytes
    ):
        """Ensure non-dict JSON configs and missing result keys raise VoiceInstallError."""
        voices_root = tmp_path / "voices"
        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(voices_root)
        )
        voice = get_all_piper_plus_voices(voices_root)[0]
        downloader = PiperPlusVoiceDownloader(voice, success_callback=lambda: None)

        with pytest.raises(piper_plus_download.VoiceInstallError):
            downloader._install({})

        result = {
            "model.onnx": self._write_temp(tmp_path, "model.onnx", b"\x00"),
            "config.json": self._write_temp(tmp_path, "config.json", bad_config_bytes),
        }
        with pytest.raises(piper_plus_download.VoiceInstallError):
            downloader._install(result)

        assert not voices_root.exists()

    def test_download_work_forwards_per_file_progress(self, tmp_path, monkeypatch):
        """Ensure _download_work forwards streaming chunk percentages to update_progress."""
        voices_root = tmp_path / "voices"
        dl_dir = tmp_path / "dl"
        dl_dir.mkdir()
        monkeypatch.setattr(
            piper_plus_download, "DENGJEN_PIPER_PLUS_VOICES_DIR", str(voices_root)
        )
        voice = get_all_piper_plus_voices(voices_root)[0]
        spec = voice.spec
        downloader = PiperPlusVoiceDownloader(voice, success_callback=lambda: None)
        downloader.download_dir = str(dl_dir)
        reported = []
        seen_downloads = []
        downloader.update_progress = reported.append
        downloader._report_progress = lambda pct, _msg: reported.append(pct)

        def _fake_download(_spec, rel, sha, target_path, progress_callback=None, **_kw):
            seen_downloads.append((rel, sha))
            progress_callback(50)
            Path(target_path).write_bytes(b"ok")

        monkeypatch.setattr(piper_plus_download, "_download_to_file", _fake_download)

        out = downloader._download_work()
        assert set(out) == {"model.onnx", "config.json"}
        assert seen_downloads == [
            (spec.onnx_path, spec.onnx_sha256),
            (spec.config_path, spec.config_sha256),
        ]
        assert reported == [0, 25, 50, 50, 75, 100]
