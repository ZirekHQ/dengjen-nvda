"""
Tests for voice_download.py: the piper-voice metadata parsing, voice-key
derivation, tar-archive install, and the non-GUI parts of the download
orchestration (redirect following, hashing, progress reporting, success/
failure branching).

Deliberately out of scope: voice_manager.py, components.py, and the
GlobalPlugin itself (see issue #65) — they subclass real wx widgets
(wx.ListCtrl, the vendored sized_controls.SizedDialog) that a MagicMock `wx`
can't stand in for as a base class. conftest.py registers
`dengjen_tts_global_plugin` as a package stub exposing only the names its
__init__.py re-exports, without running that file (which would pull in the
GUI modules). Network access is never exercised: `request` (mureq, the
vendored HTTP client) is monkeypatched per-test with canned responses.
"""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
from concurrent.futures import Future
from contextlib import contextmanager
from unittest.mock import MagicMock

import addonHandler
import pytest
from dengjen_neural_voices.domain import tts_system
from dengjen_neural_voices.ports.tts_backend import LoadedVoice, SynthOptions

from tests.conftest import GLOBAL_PLUGIN_PKG_DIR, load_module_from_path
from tests.fake_tts_backend import FakeTTSBackend

addonHandler.initTranslation()

voice_download = load_module_from_path(
    "dengjen_tts_global_plugin._voice_download_under_test",
    os.path.join(GLOBAL_PLUGIN_PKG_DIR, "voice_download.py"),
    package="dengjen_tts_global_plugin",
)
# voice_download's own `from .download_infra import ...` already resolved
# and cached the real submodule under this dotted name; loading a second,
# differently-named copy here would make it unreachable via monkeypatch.
download_infra = sys.modules["dengjen_tts_global_plugin.download_infra"]
archive_install = sys.modules["dengjen_tts_global_plugin.archive_install"]
catalog = sys.modules["dengjen_tts_global_plugin.catalog"]
downloaders = sys.modules["dengjen_tts_global_plugin.downloaders"]
fs_safety = sys.modules["dengjen_tts_global_plugin.fs_safety"]

PiperVoice = voice_download.PiperVoice
PiperVoiceFile = voice_download.PiperVoiceFile
PiperVoiceLanguage = voice_download.PiperVoiceLanguage
PiperVoiceQualityLevel = voice_download.PiperVoiceQualityLevel
PiperVoiceDownloader = voice_download.PiperVoiceDownloader
PiperRTVoiceDownloader = voice_download.PiperRTVoiceDownloader


class _FakeResponse:
    """Stands in for a mureq streaming response: status/headers/chunked-read."""

    length = None

    def __init__(self, status=200, headers=None, body=b""):
        self.status = status
        self._headers = headers or {}
        self._body = io.BytesIO(body)

    def getheader(self, name, default=None):
        return self._headers.get(name, default)

    def read(self, size=-1):
        return self._body.read(size)

    def close(self):
        pass

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"status {self.status}")


def _json_response(payload):
    return _FakeResponse(body=json.dumps(payload).encode())


class _FakeMureq:
    """Stands in for the `mureq` module voice_download imports as `request`.

    `stream_responses` feeds sequential `.yield_response()` calls (one per
    redirect hop).
    """

    def __init__(self, stream_responses=None):
        self._stream_responses = list(stream_responses or [])
        self.yield_urls = []
        self.yield_calls = []

    @contextmanager
    def yield_response(self, method, url, **kwargs):
        self.yield_urls.append(url)
        self.yield_calls.append(kwargs)
        assert self._stream_responses, "no more fake stream responses queued"
        item = self._stream_responses.pop(0)
        if isinstance(item, Exception):
            raise item
        yield item


def _language(code="en_US", family="en"):
    return PiperVoiceLanguage(
        code=code,
        family=family,
        region="US",
        name_native="English",
        name_english="English",
        country_english="United States",
    )


def _piper_voice(key="en_US-lessac-medium", has_rt_variant=False, files=None):
    return PiperVoice(
        key=key,
        name="lessac",
        quality=PiperVoiceQualityLevel.Medium,
        num_speakers=1,
        speaker_id_map={},
        language=_language(),
        files=files or [],
        has_rt_variant=has_rt_variant,
    )


class TestPiperVoiceDataclasses:
    def test_file_derives_name_and_download_url_from_path(self):
        f = PiperVoiceFile(
            file_path="en/en_US-lessac-medium.onnx", size_in_bytes=10, md5hash="x"
        )
        assert f.name == "en_US-lessac-medium.onnx"
        assert (
            f.download_url
            == f"{voice_download.DEFAULT_PIPER_DOWNLOAD_PREFIX}/en/en_US-lessac-medium.onnx"
        )

    @pytest.mark.parametrize(
        "path,expected",
        [
            ("v/voice.onnx", voice_download.PiperVoiceFileType.Onnx),
            ("v/voice.onnx.json", voice_download.PiperVoiceFileType.Config),
            ("v/MODEL_CARD", voice_download.PiperVoiceFileType.ModelCard),
        ],
    )
    def test_file_type_from_suffix(self, path, expected):
        f = PiperVoiceFile(file_path=path, size_in_bytes=10, md5hash="x")
        assert f.type == expected

    def test_file_type_raises_for_unknown_suffix(self):
        f = PiperVoiceFile(file_path="v/voice.txt", size_in_bytes=10, md5hash="x")
        with pytest.raises(ValueError):
            _ = f.type

    def test_language_str_uses_dash_not_underscore(self):
        assert str(_language(code="en_US")) == "en-US"

    def test_language_equality_and_hash_are_by_code(self):
        a = _language(code="en_US")
        b = _language(code="en_US", family="different")
        assert a == b
        assert hash(a) == hash(b)

    def test_language_is_not_equal_to_an_unrelated_type(self):
        assert _language() != "en_US"

    def test_quality_level_str_is_title_cased(self):
        assert str(PiperVoiceQualityLevel.XLow) == "X Low"

    def test_language_description_includes_native_name_when_not_english(self):
        lang = PiperVoiceLanguage(
            code="de_DE",
            family="de",
            region="DE",
            name_native="Deutsch",
            name_english="German",
            country_english="Germany",
        )
        assert lang.description == "German (Germany) , de-DE, Deutsch"

    def test_language_description_omits_native_name_when_already_english(self):
        assert _language().description == "English (United States), en-US"

    def test_from_list_of_dicts_builds_voices_sorted_by_language_family(self):
        data = [
            {
                "key": "de_DE-thorsten-medium",
                "name": "thorsten",
                "quality": "medium",
                "num_speakers": 1,
                "speaker_id_map": {},
                "language": {
                    "code": "de_DE",
                    "family": "de",
                    "region": "DE",
                    "name_native": "Deutsch",
                    "name_english": "German",
                    "country_english": "Germany",
                },
                "files": {"de/thorsten.onnx": {"size_bytes": 5, "md5_digest": "a"}},
                "has_rt_variant": False,
                "standard_variant_installed": False,
                "fast_variant_installed": False,
            },
            {
                "key": "en_US-lessac-medium",
                "name": "lessac",
                "quality": "medium",
                "num_speakers": 1,
                "speaker_id_map": {},
                "language": {
                    "code": "en_US",
                    "family": "en",
                    "region": "US",
                    "name_native": "English",
                    "name_english": "English",
                    "country_english": "United States",
                },
                "files": {"en/lessac.onnx": {"size_bytes": 5, "md5_digest": "b"}},
                "has_rt_variant": True,
                "standard_variant_installed": False,
                "fast_variant_installed": False,
            },
        ]
        voices = PiperVoice.from_list_of_dicts(data)
        assert [v.language.family for v in voices] == ["de", "en"]
        assert voices[1].files[0].file_path == "en/lessac.onnx"
        assert voices[1].quality is PiperVoiceQualityLevel.Medium

    def test_get_preview_url(self):
        voice = _piper_voice()
        assert voice.get_preview_url(speaker_idx=2) == (
            f"{voice_download.PIPER_SAMPLES_URL_PREFIX}/en/en_US/lessac/medium/speaker_2.mp3"
        )

    def test_get_rt_variant_download_url_requires_rt_variant(self):
        voice = _piper_voice(has_rt_variant=False)
        with pytest.raises(ValueError):
            voice.get_rt_variant_download_url()

    def test_get_rt_variant_download_url(self):
        voice = _piper_voice(key="en_US-lessac-medium", has_rt_variant=True)
        assert voice.get_rt_variant_download_url() == (
            f"{voice_download.DEFAULT_RT_DOWNLOAD_PREFIX}/en_US-lessac+RT-medium.tar.gz"
        )


class TestVoiceInfoRegex:
    """VOICE_INFO_REGEX identifies language/name/quality from an archive's
    or a bundled .onnx file's filename stem."""

    @pytest.mark.parametrize(
        "stem,language,name,quality",
        [
            ("en_US-lessac-medium", "en_US", "lessac", "medium"),
            ("en_US-amy-medium", "en_US", "amy", "medium"),
            (
                "en_GB-southern_english_female-low",
                "en_GB",
                "southern_english_female",
                "low",
            ),
            ("vi_VN-vivos-x_low", "vi_VN", "vivos", "x_low"),
            ("de_DE-thorsten-medium", "de_DE", "thorsten", "medium"),
        ],
    )
    def test_parses_canonical_voice_name(self, stem, language, name, quality):
        m = archive_install.VOICE_INFO_REGEX.match(stem)
        assert m is not None, f"Failed to parse {stem!r}"
        info = m.groupdict()
        assert info["language"] == language
        assert info["name"] == name
        assert info["quality"] == quality

    @pytest.mark.parametrize(
        "stem,name",
        [
            ("pl_PL-mls_6892-low", "mls_6892"),
            ("fr_FR-mls_1840-low", "mls_1840"),
            ("en_US-amy+RT-medium", "amy+RT"),
            ("en_US-lessac+RT-medium", "lessac+RT"),
        ],
    )
    def test_parses_names_with_digits_and_rt_suffix(self, stem, name):
        m = archive_install.VOICE_INFO_REGEX.match(stem)
        assert m is not None, f"Failed to parse {stem!r}"
        assert m.groupdict()["name"] == name

    @pytest.mark.parametrize("quality", ["high", "medium", "low", "x-low", "x_low"])
    def test_parses_every_supported_quality_tier(self, quality):
        m = archive_install.VOICE_INFO_REGEX.match(f"en_US-amy-{quality}")
        assert m is not None
        assert m.groupdict()["quality"] == quality


class TestVoiceKeyDerivation:
    @pytest.mark.parametrize(
        "stem,expected",
        [
            ("en_US-lessac-medium", "en_US-lessac-medium"),
            ("en_US-lessac+RT-medium", "en_US-lessac+RT-medium"),
            ("de_DE-thorsten-x_low", "de_DE-thorsten-x_low"),
            ("pl_PL-mls_6892-low", "pl_PL-mls_6892-low"),
        ],
    )
    def test_from_filename_normalizes_matching_stems(self, stem, expected):
        assert archive_install._voice_key_from_filename(stem) == expected

    @pytest.mark.parametrize(
        "stem",
        [
            "aivars",
            "voice",
            "aivars-medium",
            "en-foo-banana",
        ],
    )
    def test_from_filename_returns_none_when_it_does_not_match(self, stem):
        assert archive_install._voice_key_from_filename(stem) is None

    @pytest.mark.parametrize(
        "config,expected",
        [
            (
                {
                    "language": {"code": "en-us"},
                    "dataset": "lessac",
                    "audio": {"quality": "medium"},
                },
                "en_US-lessac-medium",
            ),
            (
                {
                    "language": {"code": "en_US"},
                    "dataset": "my-dataset",
                    "audio": {"quality": "x-low"},
                },
                "en_US-my_dataset-x_low",
            ),
        ],
    )
    def test_from_config_derives_key_from_required_fields(self, config, expected):
        assert archive_install._voice_key_from_config(config) == expected

    @pytest.mark.parametrize(
        "config",
        [
            {},
            {"language": {"code": "en_US"}},
            {"language": {"code": "en_US"}, "dataset": "x"},
            {"dataset": "x", "audio": {"quality": "medium"}},
            {"language": {}, "dataset": "x", "audio": {"quality": "medium"}},
            {"language": "en_US", "dataset": "x", "audio": {"quality": "medium"}},
        ],
    )
    def test_from_config_raises_when_a_required_field_is_missing(self, config):
        with pytest.raises(ValueError, match="missing required fields"):
            archive_install._voice_key_from_config(config)


def _make_tar(tmp_path, name, members):
    """Build a .tar.gz at tmp_path/name from {archive_path: bytes}."""
    tar_path = tmp_path / name
    with tarfile.open(tar_path, "w:gz") as tar:
        for arcname, content in members.items():
            info = tarfile.TarInfo(name=arcname)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return tar_path


class TestInstallVoiceFromTarArchive:
    def test_installs_a_single_onnx_voice_deriving_key_from_filename(self, tmp_path):
        tar_path = _make_tar(
            tmp_path,
            "voice.tar.gz",
            {
                "en_US-lessac-medium.onnx": b"model-bytes",
                "en_US-lessac-medium.onnx.json": b"{}",
                "MODEL_CARD": b"card",
            },
        )
        voices_dir = tmp_path / "voices"
        voice_key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(voices_dir)
        )
        assert voice_key == "en_US-lessac-medium"
        installed = voices_dir / voice_key
        assert (installed / "en_US-lessac-medium.onnx").read_bytes() == b"model-bytes"
        assert (installed / "en_US-lessac-medium.onnx.json").read_bytes() == b"{}"
        assert (installed / "MODEL_CARD").read_bytes() == b"card"

    def test_multi_onnx_archive_derives_key_from_the_archive_filename(self, tmp_path):
        tar_path = _make_tar(
            tmp_path,
            "en_US-lessac-medium.tar.gz",
            {
                "en_US-lessac-medium.onnx": b"a",
                "en_US-lessac+RT-medium.onnx": b"b",
                "en_US-lessac-medium.onnx.json": b"{}",
            },
        )
        voice_key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(tmp_path / "voices")
        )
        assert voice_key == "en_US-lessac-medium"

    def test_rejects_model_files_below_the_archive_root(self, tmp_path):
        tar_path = _make_tar(
            tmp_path,
            "en_US-lessac-medium.tar.gz",
            {
                "std/en_US-lessac-medium.onnx": b"a",
                "en_US-lessac-medium.onnx.json": b"{}",
            },
        )
        voices_dir = tmp_path / "voices"
        with pytest.raises(ValueError, match="archive root"):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(voices_dir)
            )
        assert not voices_dir.exists()

    def test_falls_back_to_config_derived_key_when_filename_does_not_match(
        self, tmp_path
    ):
        config = {
            "language": {"code": "en_US"},
            "dataset": "custom",
            "audio": {"quality": "medium"},
        }
        tar_path = _make_tar(
            tmp_path,
            "archive.tar.gz",
            {
                "weird-name.onnx": json.dumps(config).encode(),
                "weird-name.onnx.json": json.dumps(config).encode(),
            },
        )
        voice_key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(tmp_path / "voices")
        )
        assert voice_key == "en_US-custom-medium"

    def test_raises_when_required_files_are_missing(self, tmp_path):
        tar_path = _make_tar(tmp_path, "voice.tar.gz", {"MODEL_CARD": b"card"})
        with pytest.raises(FileNotFoundError):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(tmp_path / "voices")
            )


MELOTTS_MANIFEST = {
    "model_type": "melotts",
    "model_path": "model.onnx",
    "phonemizer": {"type": "espeak", "voice": "en-us"},
}


def _melotts_tar(tmp_path, name="melo-en.tar.gz", manifest=None, extra=None):
    members = {
        "config.json": json.dumps(manifest or MELOTTS_MANIFEST).encode(),
        "model.onnx": b"model-bytes",
    }
    members.update(extra or {})
    return _make_tar(tmp_path, name, members)


_MANIFEST_BYTES = len(json.dumps(MELOTTS_MANIFEST).encode())
_MELOTTS_TAR_BYTES = _MANIFEST_BYTES + len(b"model-bytes")


class TestArchiveLimits:
    def test_the_limits_are_256_members_2_gib_and_4_mib_of_metadata(self):
        assert voice_download.MAX_ARCHIVE_MEMBERS == 256
        assert voice_download.MAX_ARCHIVE_TOTAL_BYTES == 2 * 1024**3
        assert archive_install.MAX_METADATA_BYTES == 4 * 1024**2

    @pytest.mark.parametrize(
        ("limit", "value"),
        [
            ("MAX_ARCHIVE_MEMBERS", 2),
            ("MAX_ARCHIVE_TOTAL_BYTES", _MELOTTS_TAR_BYTES),
        ],
    )
    def test_an_archive_at_a_limit_installs(self, tmp_path, monkeypatch, limit, value):
        monkeypatch.setattr(voice_download, limit, value)

        key = voice_download.install_voice_from_tar_archive(
            str(_melotts_tar(tmp_path)), str(tmp_path / "voices")
        )

        assert key == "melotts-melo_en"

    @pytest.mark.parametrize(
        ("limit", "value"),
        [
            ("MAX_ARCHIVE_MEMBERS", 1),
            ("MAX_ARCHIVE_TOTAL_BYTES", _MELOTTS_TAR_BYTES - 1),
        ],
    )
    def test_an_archive_over_a_limit_is_rejected(
        self, tmp_path, monkeypatch, limit, value
    ):
        monkeypatch.setattr(voice_download, limit, value)
        tar_path = str(_melotts_tar(tmp_path))
        voices_dir = tmp_path / "voices"
        target = str(voices_dir)

        with pytest.raises(archive_install.ArchiveLimitError, match="install limits"):
            voice_download.install_voice_from_tar_archive(tar_path, target)

        assert not voices_dir.exists()

    def test_metadata_at_the_limit_installs(self, tmp_path, monkeypatch):
        monkeypatch.setattr(archive_install, "MAX_METADATA_BYTES", _MANIFEST_BYTES)

        key = voice_download.install_voice_from_tar_archive(
            str(_melotts_tar(tmp_path)), str(tmp_path / "voices")
        )

        assert key == "melotts-melo_en"

    def test_metadata_over_the_limit_is_rejected(self, tmp_path, monkeypatch):
        monkeypatch.setattr(archive_install, "MAX_METADATA_BYTES", _MANIFEST_BYTES - 1)
        tar_path = str(_melotts_tar(tmp_path))
        voices_dir = tmp_path / "voices"
        target = str(voices_dir)

        with pytest.raises(archive_install.ArchiveLimitError, match="metadata"):
            voice_download.install_voice_from_tar_archive(tar_path, target)

        assert not voices_dir.exists()


class TestInstallMeloTTSArchive:
    def test_installs_files_and_writes_a_melotts_sidecar(self, tmp_path):
        tar_path = _melotts_tar(tmp_path)
        voices_dir = tmp_path / "voices"
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(voices_dir)
        )
        assert key == "melotts-melo_en"
        installed = voices_dir / key
        assert (installed / "model.onnx").read_bytes() == b"model-bytes"
        sidecar = json.loads((installed / "voice.json").read_text())
        assert sidecar["model_type"] == "melotts"
        assert sidecar["name"] == "melo-en"
        assert sidecar["language"] == "en_US"

    def test_key_never_looks_like_a_piper_variant_key(self, tmp_path):
        tar_path = _melotts_tar(tmp_path, name="melo-en-us.tar.gz")
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(tmp_path / "voices")
        )
        assert key == "melotts-melo_en_us"
        variants = tts_system.DengjenTextToSpeechSystem.get_voice_variants(key)
        assert variants == (key, key)

    def test_archive_voice_json_overrides_name_and_language(self, tmp_path):
        override = {"model_type": "piper", "name": "Amy", "language": "fr_FR"}
        tar_path = _melotts_tar(
            tmp_path, extra={"voice.json": json.dumps(override).encode()}
        )
        voices_dir = tmp_path / "voices"
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(voices_dir)
        )
        sidecar = json.loads((voices_dir / key / "voice.json").read_text())
        assert sidecar["model_type"] == "melotts"
        assert sidecar["name"] == "Amy"
        assert sidecar["language"] == "fr_FR"

    def test_rejects_a_pinyin_voice_without_creating_a_folder(self, tmp_path):
        manifest = {**MELOTTS_MANIFEST, "phonemizer": {"type": "pinyin"}}
        tar_path = _melotts_tar(tmp_path, manifest=manifest)
        voices_dir = tmp_path / "voices"
        with pytest.raises(ValueError, match="pinyin"):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(voices_dir)
            )
        assert not voices_dir.exists()

    def test_rejects_a_voice_whose_language_cannot_be_determined(self, tmp_path):
        manifest = {"model_type": "melotts", "phonemizer": {"type": "espeak"}}
        tar_path = _melotts_tar(tmp_path, manifest=manifest)
        with pytest.raises(ValueError, match="language"):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(tmp_path / "voices")
            )

    def test_rejects_a_member_that_escapes_the_voice_folder(self, tmp_path):
        tar_path = _melotts_tar(tmp_path, extra={"../evil.txt": b"x"})
        with pytest.raises(ValueError, match="Unsafe archive member name"):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(tmp_path / "voices")
            )
        assert not (tmp_path / "evil.txt").exists()

    def test_a_vits_manifest_still_takes_the_piper_path(self, tmp_path):
        tar_path = _make_tar(
            tmp_path,
            "voice.tar.gz",
            {
                "en_US-lessac-medium.onnx": b"m",
                "config.json": json.dumps({"model_type": "vits"}).encode(),
            },
        )
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(tmp_path / "voices")
        )
        assert key == "en_US-lessac-medium"

    def test_installs_an_archive_whose_members_carry_a_dot_slash_prefix(self, tmp_path):
        tar_path = _make_tar(
            tmp_path,
            "melo-en.tar.gz",
            {
                "./config.json": json.dumps(MELOTTS_MANIFEST).encode(),
                "./model.onnx": b"model-bytes",
            },
        )
        voices_dir = tmp_path / "voices"
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(voices_dir)
        )
        assert key == "melotts-melo_en"
        installed = voices_dir / key
        assert (installed / "model.onnx").read_bytes() == b"model-bytes"
        sidecar = json.loads((installed / "voice.json").read_text())
        assert sidecar["model_type"] == "melotts"
        assert sidecar["language"] == "en_US"

    def test_a_dot_slash_voice_json_overrides_name_and_language(self, tmp_path):
        override = {"name": "Amy", "language": "fr_FR"}
        tar_path = _make_tar(
            tmp_path,
            "melo-en.tar.gz",
            {
                "./config.json": json.dumps(MELOTTS_MANIFEST).encode(),
                "./model.onnx": b"m",
                "./voice.json": json.dumps(override).encode(),
            },
        )
        voices_dir = tmp_path / "voices"
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(voices_dir)
        )
        sidecar = json.loads((voices_dir / key / "voice.json").read_text())
        assert sidecar["name"] == "Amy"
        assert sidecar["language"] == "fr_FR"

    def test_rejects_a_nested_melotts_archive_with_a_clear_message(self, tmp_path):
        tar_path = _make_tar(
            tmp_path,
            "melo-en.tar.gz",
            {
                "melo-en/config.json": json.dumps(MELOTTS_MANIFEST).encode(),
                "melo-en/model.onnx": b"m",
            },
        )
        with pytest.raises(ValueError, match="archive root"):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(tmp_path / "voices")
            )

    @pytest.mark.parametrize("member_type", [tarfile.SYMTYPE, tarfile.DIRTYPE])
    def test_a_non_file_member_named_config_json_does_not_crash_the_dispatcher(
        self, tmp_path, member_type
    ):
        tar_path = tmp_path / "en_US-lessac-medium.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tar:
            special = tarfile.TarInfo(name="config.json")
            special.type = member_type
            special.linkname = (
                "missing-target" if member_type == tarfile.SYMTYPE else ""
            )
            tar.addfile(special)
            for name, content in (
                ("en_US-lessac-medium.onnx", b"m"),
                ("en_US-lessac-medium.onnx.json", b"{}"),
            ):
                info = tarfile.TarInfo(name=name)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(tmp_path / "voices")
        )
        assert key == "en_US-lessac-medium"

    def test_an_installed_melotts_voice_loads_and_drives_the_noise_w_slider(
        self, tmp_path
    ):
        voices_dir = tmp_path / "voices"
        key = voice_download.install_voice_from_tar_archive(
            str(_melotts_tar(tmp_path)), str(voices_dir)
        )
        backend = FakeTTSBackend()
        voice = tts_system.DengjenVoice.from_path(voices_dir / key, backend)
        assert voice.model_type == "melotts"
        assert voice.language == "en_US"
        variants = tts_system.DengjenTextToSpeechSystem.get_voice_variants(key)
        assert variants == (key, key)
        loaded = LoadedVoice(
            backend_voice_id="melo-remote-id",
            supports_streaming_output=False,
            sample_rate=44100,
            speakers={},
            defaults=SynthOptions(
                speaker=None,
                length_scale=1.0,
                noise_scale=0.667,
                noise_w=0.8,
                parameters={"noise_scale_w": 0.55},
            ),
        )
        backend.voices_by_config_path[str(voices_dir / key / "config.json")] = loaded
        voice.load()
        assert voice.default_scales.noise_w == 0.55
        voice.noise_w = 0.4
        assert backend.set_synth_options_calls[-1] == (
            loaded.backend_voice_id,
            {"parameters": {"noise_scale_w": 0.4}},
        )


class TestSelectNotInstalledVoices:
    @pytest.fixture
    def installed(self, monkeypatch):
        def _set(keys):
            fake_voices = [type("V", (), {"key": k})() for k in keys]
            monkeypatch.setattr(
                catalog.DengjenTextToSpeechSystem,
                "load_piper_voices_from_nvda_config_dir",
                classmethod(lambda cls, backend: fake_voices),
            )

        return _set

    def _voice_dict(self, has_rt_variant):
        return {"has_rt_variant": has_rt_variant}

    def test_excludes_voice_when_both_variants_are_installed(self, installed):
        installed(["en_US-lessac-medium", "en_US-lessac+RT-medium"])
        voices = {"en_US-lessac-medium": self._voice_dict(has_rt_variant=True)}
        assert catalog._select_not_installed_voices(voices) == []

    def test_excludes_standard_only_voice_with_no_rt_variant(self, installed):
        installed(["en_US-lessac-medium"])
        voices = {"en_US-lessac-medium": self._voice_dict(has_rt_variant=False)}
        assert catalog._select_not_installed_voices(voices) == []

    def test_includes_standard_installed_voice_that_still_has_an_rt_variant_to_offer(
        self, installed
    ):
        installed(["en_US-lessac-medium"])
        voices = {"en_US-lessac-medium": self._voice_dict(has_rt_variant=True)}
        result = catalog._select_not_installed_voices(voices)
        assert len(result) == 1
        assert result[0]["standard_variant_installed"] is True
        assert result[0]["fast_variant_installed"] is False

    def test_includes_voice_with_neither_variant_installed(self, installed):
        installed([])
        voices = {"en_US-lessac-medium": self._voice_dict(has_rt_variant=False)}
        result = catalog._select_not_installed_voices(voices)
        assert len(result) == 1

    def test_calls_the_real_backend_threaded_call_without_raising(
        self, tmp_path, monkeypatch
    ):

        monkeypatch.setattr(tts_system, "DENGJEN_VOICES_DIR", str(tmp_path / "voices"))
        voices = {"en_US-lessac-medium": self._voice_dict(has_rt_variant=False)}
        result = catalog._select_not_installed_voices(voices)
        assert len(result) == 1
        assert result[0]["standard_variant_installed"] is False
        assert result[0]["fast_variant_installed"] is False


class TestVoicesCache:
    @pytest.fixture
    def cache_path(self, tmp_path, monkeypatch):
        path = tmp_path / "piper-voices.json"
        monkeypatch.setattr(catalog, "PIPER_VOICES_JSON_LOCAL_CACHE", str(path))
        return path

    @pytest.fixture
    def bundled_path(self, tmp_path, monkeypatch):
        path = tmp_path / "bundled-piper-voices.json"
        monkeypatch.setattr(catalog, "BUNDLED_PIPER_VOICES_JSON", str(path))
        return path

    def test_cache_file_name_embeds_the_pinned_catalog_revision(self):
        name = os.path.basename(voice_download.PIPER_VOICES_JSON_LOCAL_CACHE)
        assert catalog.PIPER_VOICES_REVISION[:12] in name

    def test_cache_file_name_embeds_the_pinned_rt_revision(self):
        name = os.path.basename(voice_download.PIPER_VOICES_JSON_LOCAL_CACHE)
        assert catalog.PIPER_RT_REVISION[:12] in name

    def test_get_voices_from_cache_returns_none_when_file_is_missing(self, cache_path):
        assert catalog._read_catalog_file() is None

    def test_get_voices_from_cache_returns_none_on_malformed_entries(
        self, cache_path, monkeypatch
    ):
        """A voice dict missing 'files'/'language' (a schema change, or a
        write interrupted mid-flight producing valid-but-wrong-shaped JSON)
        must not raise past the try/except -- it has to be treated the same
        as a corrupt/unreadable file, so get_available_voices falls back to
        an online refresh instead of crashing."""
        cache_path.write_text(
            json.dumps({"en_US-lessac-medium": {"key": "en_US-lessac-medium"}}),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            catalog.DengjenTextToSpeechSystem,
            "load_piper_voices_from_nvda_config_dir",
            classmethod(lambda cls, backend: []),
        )
        assert catalog._read_catalog_file() is None

    def test_get_local_catalog_prefers_the_user_cache_and_never_goes_online(
        self, cache_path, bundled_path, monkeypatch
    ):
        cache_path.write_text(json.dumps({}), encoding="utf-8")
        bundled_path.write_text("not json", encoding="utf-8")
        fake_request = _FakeMureq()
        monkeypatch.setattr(download_infra, "request", fake_request)
        monkeypatch.setattr(
            catalog.DengjenTextToSpeechSystem,
            "load_piper_voices_from_nvda_config_dir",
            classmethod(lambda cls, backend: []),
        )
        assert voice_download.get_local_catalog() == []
        assert fake_request.yield_urls == []

    def test_get_local_catalog_falls_back_to_the_bundled_snapshot(
        self, cache_path, bundled_path, monkeypatch
    ):
        bundled_path.write_text(json.dumps({}), encoding="utf-8")
        monkeypatch.setattr(
            catalog.DengjenTextToSpeechSystem,
            "load_piper_voices_from_nvda_config_dir",
            classmethod(lambda cls, backend: []),
        )
        assert voice_download.get_local_catalog() == []

    def test_get_local_catalog_is_empty_without_any_catalog_file(
        self, cache_path, bundled_path
    ):
        assert voice_download.get_local_catalog() == []

    def test_get_available_voices_uses_the_cache_without_going_online(
        self, cache_path, monkeypatch
    ):
        cache_path.write_text(json.dumps({}), encoding="utf-8")
        fake_request = _FakeMureq()
        monkeypatch.setattr(download_infra, "request", fake_request)
        monkeypatch.setattr(
            catalog.DengjenTextToSpeechSystem,
            "load_piper_voices_from_nvda_config_dir",
            classmethod(lambda cls, backend: []),
        )
        result = voice_download.get_available_voices(force_online=False)
        assert result == []
        assert fake_request.yield_urls == []

    def test_get_available_voices_refreshes_from_both_endpoints_when_forced(
        self, cache_path, monkeypatch
    ):
        std_payload = {
            "en_US-lessac-medium": {
                "key": "en_US-lessac-medium",
                "name": "lessac",
                "quality": "medium",
                "num_speakers": 1,
                "speaker_id_map": {},
                "language": {
                    "code": "en_US",
                    "family": "en",
                    "region": "US",
                    "name_native": "English",
                    "name_english": "English",
                    "country_english": "United States",
                },
                "files": {"en/lessac.onnx": {"size_bytes": 5, "md5_digest": "a"}},
            }
        }
        rt_payload = {"some-rt-entry": {"base": "en_US-lessac-medium"}}
        fake_request = _FakeMureq(
            stream_responses=[
                _json_response(std_payload),
                _json_response(rt_payload),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        monkeypatch.setattr(
            catalog.DengjenTextToSpeechSystem,
            "load_piper_voices_from_nvda_config_dir",
            classmethod(lambda cls, backend: []),
        )
        result = voice_download.get_available_voices(force_online=True)
        assert [v.key for v in result] == ["en_US-lessac-medium"]
        assert result[0].has_rt_variant is True
        assert fake_request.yield_urls == [
            voice_download.DEFAULT_PIPER_LIST_URL,
            voice_download.DEFAULT_RT_LIST_URL,
        ]
        assert (
            json.loads(cache_path.read_text(encoding="utf-8"))["en_US-lessac-medium"][
                "has_rt_variant"
            ]
            is True
        )

    def _offline_request(self, monkeypatch):
        fake_request = _FakeMureq(stream_responses=[RuntimeError("network down")])
        monkeypatch.setattr(download_infra, "request", fake_request)
        return fake_request

    def _no_installed_voices(self, monkeypatch):
        monkeypatch.setattr(
            catalog.DengjenTextToSpeechSystem,
            "load_piper_voices_from_nvda_config_dir",
            classmethod(lambda cls, backend: []),
        )

    def test_falls_back_to_bundled_catalog_when_offline_and_no_local_cache(
        self, cache_path, bundled_path, monkeypatch
    ):
        bundled_path.write_text(json.dumps({}), encoding="utf-8")
        self._offline_request(monkeypatch)
        self._no_installed_voices(monkeypatch)

        result = voice_download.get_available_voices(force_online=False)

        assert result == []

    def test_falls_back_to_bundled_catalog_when_local_cache_is_corrupt_and_offline(
        self, cache_path, bundled_path, monkeypatch
    ):
        cache_path.write_text("not json", encoding="utf-8")
        bundled_path.write_text(json.dumps({}), encoding="utf-8")
        self._offline_request(monkeypatch)
        self._no_installed_voices(monkeypatch)

        result = voice_download.get_available_voices(force_online=False)

        assert result == []

    def test_forced_refresh_raises_without_falling_back_to_bundled_catalog(
        self, cache_path, bundled_path, monkeypatch
    ):
        bundled_path.write_text(json.dumps({}), encoding="utf-8")
        self._offline_request(monkeypatch)

        with pytest.raises(RuntimeError, match="network down"):
            voice_download.get_available_voices(force_online=True)

    def test_raises_when_bundled_catalog_is_also_unavailable(
        self, cache_path, bundled_path, monkeypatch
    ):
        self._offline_request(monkeypatch)

        with pytest.raises(RuntimeError, match="network down"):
            voice_download.get_available_voices(force_online=False)


class TestPiperVoiceDownloaderFileTransfer:
    """`_do_download_file` is where redirect/content-type/hash bugs would
    actually surface — HuggingFace serves every file through a redirect."""

    def _file(self, body):
        return PiperVoiceFile(
            file_path="en/en_US-lessac-medium.onnx",
            size_in_bytes=len(body),
            md5hash="unused",
        )

    def test_downloads_and_hashes_a_direct_200_response(self, tmp_path, monkeypatch):
        body = b"piper-model-bytes"
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=200,
                    headers={"Content-Type": "application/octet-stream"},
                    body=body,
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = self._file(body)
        result_file, target, digest = PiperVoiceDownloader._do_download_file(
            file, str(tmp_path), MagicMock()
        )
        assert result_file is file
        with open(target, "rb") as f:
            assert f.read() == body
        assert digest == hashlib.md5(body).hexdigest()

    def test_follows_a_redirect_before_downloading(self, tmp_path, monkeypatch):
        body = b"redirected-bytes"
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=302, headers={"Location": "https://example.com/final.onnx"}
                ),
                _FakeResponse(
                    status=200,
                    headers={"Content-Type": "application/octet-stream"},
                    body=body,
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = self._file(body)
        __, target, __ = PiperVoiceDownloader._do_download_file(
            file, str(tmp_path), MagicMock()
        )
        with open(target, "rb") as f:
            assert f.read() == body
        assert len(fake_request.yield_urls) == 2

    def test_raises_after_too_many_redirects(self, tmp_path, monkeypatch):
        redirect = _FakeResponse(
            status=302, headers={"Location": "https://example.com/again"}
        )
        fake_request = _FakeMureq(
            stream_responses=[redirect] * download_infra.REDIRECT_LIMIT
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = self._file(b"x")
        callback = MagicMock()
        with pytest.raises(RuntimeError, match="Too many redirects"):
            PiperVoiceDownloader._do_download_file(file, str(tmp_path), callback)

    def test_raises_on_redirect_without_a_location_header(self, tmp_path, monkeypatch):
        fake_request = _FakeMureq(
            stream_responses=[_FakeResponse(status=302, headers={})]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = self._file(b"x")
        callback = MagicMock()
        with pytest.raises(ValueError, match="Redirect without Location header"):
            PiperVoiceDownloader._do_download_file(file, str(tmp_path), callback)

    def test_raises_on_wrong_content_type(self, tmp_path, monkeypatch):
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=200, headers={"Content-Type": "text/html"}, body=b"<html/>"
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = self._file(b"x")
        callback = MagicMock()
        with pytest.raises(RuntimeError, match="Wrong content-type"):
            PiperVoiceDownloader._do_download_file(file, str(tmp_path), callback)

    def test_raises_on_non_redirect_error_status(self, tmp_path, monkeypatch):
        fake_request = _FakeMureq(stream_responses=[_FakeResponse(status=404)])
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = self._file(b"x")
        callback = MagicMock()
        with pytest.raises(RuntimeError, match="Download failed"):
            PiperVoiceDownloader._do_download_file(file, str(tmp_path), callback)

    def test_resumes_a_partial_file_by_sending_a_range_header(
        self, tmp_path, monkeypatch
    ):
        already = b"piper-mod"
        rest = b"el-bytes"
        body = already + rest
        (tmp_path / "en").mkdir()
        (tmp_path / "en" / "en_US-lessac-medium.onnx").write_bytes(already)
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=206,
                    headers={
                        "Content-Type": "application/octet-stream",
                        "Content-Range": "bytes 9-16/17",
                    },
                    body=rest,
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = self._file(body)

        __, target, digest = PiperVoiceDownloader._do_download_file(
            file, str(tmp_path), MagicMock()
        )

        with open(target, "rb") as f:
            assert f.read() == body
        assert digest == hashlib.md5(body).hexdigest()
        assert fake_request.yield_calls[0]["headers"] == {"Range": "bytes=9-"}

    def test_discards_a_stale_partial_at_or_past_the_expected_size(
        self, tmp_path, monkeypatch
    ):
        body = b"piper-model-bytes"
        (tmp_path / "en").mkdir()
        target_path = tmp_path / "en" / "en_US-lessac-medium.onnx"
        target_path.write_bytes(b"x" * len(body))
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=200,
                    headers={"Content-Type": "application/octet-stream"},
                    body=body,
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = self._file(body)

        __, target, digest = PiperVoiceDownloader._do_download_file(
            file, str(tmp_path), MagicMock()
        )

        with open(target, "rb") as f:
            assert f.read() == body
        assert digest == hashlib.md5(body).hexdigest()
        assert fake_request.yield_calls[0]["headers"] is None

    def test_download_voice_files_collects_a_result_per_file(
        self, tmp_path, monkeypatch
    ):
        bodies = [b"one", b"two"]
        files = [
            PiperVoiceFile(
                file_path=f"en/f{i}.onnx", size_in_bytes=len(b), md5hash="unused"
            )
            for i, b in enumerate(bodies)
        ]
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=200,
                    headers={"Content-Type": "application/octet-stream"},
                    body=b,
                )
                for b in bodies
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        voice = _piper_voice(files=files)
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()
        results = downloader.download_voice_files()
        assert len(results) == 2
        assert downloader.progress_dialog.Update.called


class TestBaseVoiceDownloaderDownloadDir:
    """A stable, voice-keyed download directory (not a fresh temp dir per
    attempt) is what lets a partial file survive to the next retry (issue #167)."""

    def test_creates_a_stable_download_directory_under_the_voices_dir(
        self, tmp_path, monkeypatch
    ):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        voice = _piper_voice(key="en_US-lessac-medium")

        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())

        expected_dir = voices_dir / ".downloads" / "en_US-lessac-medium"
        assert downloader.download_dir == str(expected_dir)
        assert expected_dir.is_dir()

    def test_removes_the_download_directory_after_a_successful_install(
        self, tmp_path, monkeypatch
    ):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        voice = _piper_voice(key="en_US-lessac-medium")
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()
        body = b"model-bytes"
        src = tmp_path / "downloaded.onnx"
        src.write_bytes(body)
        digest = hashlib.md5(body).hexdigest()
        file = PiperVoiceFile(
            file_path="en/en_US-lessac-medium.onnx",
            size_in_bytes=len(body),
            md5hash=digest,
        )

        downloader.done_callback([(file, str(src), digest)])

        assert not os.path.exists(downloader.download_dir)


class TestPiperVoiceDownloaderDoneCallback:
    def _downloaded(self, tmp_path, body):
        src = tmp_path / "downloaded.onnx"
        src.write_bytes(body)
        digest = hashlib.md5(body).hexdigest()
        file = PiperVoiceFile(
            file_path="en/en_US-lessac-medium.onnx",
            size_in_bytes=len(body),
            md5hash=digest,
        )
        return file, str(src), digest

    def test_success_copies_files_and_offers_a_restart(self, tmp_path, monkeypatch):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra.wx, "YES", "YES")
        monkeypatch.setattr(
            download_infra.gui, "messageBox", MagicMock(return_value="YES")
        )
        restart_mock = MagicMock()
        monkeypatch.setattr(download_infra.core, "restart", restart_mock)
        call_later_mock = MagicMock()
        monkeypatch.setattr(download_infra.wx, "CallLater", call_later_mock)

        voice = _piper_voice(key="en_US-lessac-medium")
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()
        file, src, digest = self._downloaded(tmp_path, b"model-bytes")

        downloader.done_callback([(file, src, digest)])

        installed_file = voices_dir / "en_US-lessac-medium" / file.name
        assert installed_file.read_bytes() == b"model-bytes"
        downloader.success_callback.assert_called_once()
        call_later_mock.assert_called_once_with(200, restart_mock)
        restart_mock.assert_not_called()

    def test_hash_mismatch_does_not_install_and_reports_failure(
        self, tmp_path, monkeypatch
    ):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        messagebox_mock = MagicMock()
        monkeypatch.setattr(download_infra.gui, "messageBox", messagebox_mock)

        voice = _piper_voice(key="en_US-lessac-medium")
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()
        file, src, __ = self._downloaded(tmp_path, b"model-bytes")

        downloader.done_callback([(file, src, "mismatched-hash")])

        assert not (voices_dir / "en_US-lessac-medium").exists()
        assert os.path.isdir(downloader.download_dir)
        downloader.success_callback.assert_not_called()
        messagebox_mock.assert_called_once()
        assert "Cannot download" in messagebox_mock.call_args.args[0]

    def test_hash_mismatch_deletes_only_the_offending_partial(
        self, tmp_path, monkeypatch
    ):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra.gui, "messageBox", MagicMock())

        voice = _piper_voice(key="en_US-lessac-medium")
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()

        good_body, bad_body = b"good-bytes", b"bad-bytes"
        good_src = os.path.join(downloader.download_dir, "good.onnx")
        bad_src = os.path.join(downloader.download_dir, "bad.onnx")
        with open(good_src, "wb") as f:
            f.write(good_body)
        with open(bad_src, "wb") as f:
            f.write(bad_body)
        good_file = PiperVoiceFile(
            file_path="en/good.onnx",
            size_in_bytes=len(good_body),
            md5hash=hashlib.md5(good_body).hexdigest(),
        )
        bad_file = PiperVoiceFile(
            file_path="en/bad.onnx", size_in_bytes=len(bad_body), md5hash="mismatched"
        )

        downloader.done_callback(
            [
                (good_file, good_src, hashlib.md5(good_body).hexdigest()),
                (bad_file, bad_src, hashlib.md5(bad_body).hexdigest()),
            ]
        )

        assert not os.path.exists(bad_src)
        assert os.path.exists(good_src)

    def test_copy_failure_reports_failure_without_crashing(self, tmp_path, monkeypatch):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(
            downloaders.shutil, "copy", MagicMock(side_effect=OSError("disk full"))
        )
        messagebox_mock = MagicMock()
        monkeypatch.setattr(download_infra.gui, "messageBox", messagebox_mock)

        voice = _piper_voice(key="en_US-lessac-medium")
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()
        file, src, digest = self._downloaded(tmp_path, b"model-bytes")

        downloader.done_callback([(file, src, digest)])

        downloader.success_callback.assert_not_called()
        messagebox_mock.assert_called_once()

    def test_an_exception_result_is_reported_without_installing_anything(
        self, tmp_path, monkeypatch
    ):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        messagebox_mock = MagicMock()
        monkeypatch.setattr(download_infra.gui, "messageBox", messagebox_mock)

        voice = _piper_voice(key="en_US-lessac-medium")
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()

        downloader.done_callback(RuntimeError("network exploded"))

        assert not (voices_dir / "en_US-lessac-medium").exists()
        downloader.success_callback.assert_not_called()
        messagebox_mock.assert_called_once()

    def test_install_error_other_than_voice_install_error_is_still_reported(
        self, tmp_path, monkeypatch
    ):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(
            downloaders.Path, "mkdir", MagicMock(side_effect=OSError("disk full"))
        )
        messagebox_mock = MagicMock()
        monkeypatch.setattr(download_infra.gui, "messageBox", messagebox_mock)

        voice = _piper_voice(key="en_US-lessac-medium")
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()
        file, src, digest = self._downloaded(tmp_path, b"model-bytes")

        # _install's voice_dir.mkdir() is unwrapped, so a raw OSError there
        # used to escape done_callback's `except VoiceInstallError` entirely.
        downloader.done_callback([(file, src, digest)])

        downloader.success_callback.assert_not_called()
        messagebox_mock.assert_called_once()


def _pin(monkeypatch, name, body):
    pin = downloaders.RTArchivePin(len(body), hashlib.sha256(body).hexdigest())
    monkeypatch.setitem(downloaders.RT_ARCHIVE_PINS, name, pin)
    return pin


def _download_archive(download_dir, progress_callback=None):
    return PiperRTVoiceDownloader._do_download_archive(
        "https://example.com/voice.tar.gz",
        "voice.tar.gz",
        str(download_dir),
        progress_callback or MagicMock(),
    )


class TestRTSourcesArePinned:
    def test_catalogue_and_archives_come_from_the_pinned_revision(self):
        revision = catalog.PIPER_RT_REVISION

        assert f"/raw/{revision}/" in voice_download.DEFAULT_RT_LIST_URL
        assert voice_download.DEFAULT_RT_DOWNLOAD_PREFIX.endswith(
            f"/resolve/{revision}"
        )

    def test_every_pin_has_a_size_and_a_sha256(self):
        assert downloaders.RT_ARCHIVE_PINS
        for name, pin in downloaders.RT_ARCHIVE_PINS.items():
            assert name.endswith(".tar.gz")
            assert pin.size > 0
            assert re.fullmatch("[0-9a-f]{64}", pin.sha256)


class TestPiperRTVoiceDownloader:
    def test_construction_requires_an_rt_variant(self):
        voice = _piper_voice(has_rt_variant=False)
        callback = MagicMock()
        with pytest.raises(ValueError):
            PiperRTVoiceDownloader(voice, success_callback=callback)

    def test_do_download_archive_streams_to_a_file(self, tmp_path, monkeypatch):
        body = b"archive-bytes"
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=200, headers={"Content-Length": str(len(body))}, body=body
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        pin = _pin(monkeypatch, "voice.tar.gz", body)

        target, sha256 = _download_archive(tmp_path)

        with open(target, "rb") as f:
            assert f.read() == body
        assert sha256 == pin.sha256

    def test_an_unpinned_archive_is_refused_before_any_request(
        self, tmp_path, monkeypatch
    ):
        fake_request = _FakeMureq()
        monkeypatch.setattr(download_infra, "request", fake_request)

        with pytest.raises(RuntimeError, match="No pin"):
            _download_archive(tmp_path)

        assert fake_request.yield_calls == []

    def test_do_download_archive_resumes_a_partial_by_sending_a_range_header(
        self, tmp_path, monkeypatch
    ):
        already, rest = b"archive-", b"bytes"
        (tmp_path / "voice.tar.gz").write_bytes(already)
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=206,
                    headers={
                        "Content-Type": "application/octet-stream",
                        "Content-Range": f"bytes 8-12/{len(already) + len(rest)}",
                    },
                    body=rest,
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        pin = _pin(monkeypatch, "voice.tar.gz", already + rest)

        target, sha256 = _download_archive(tmp_path)

        with open(target, "rb") as f:
            assert f.read() == already + rest
        assert sha256 == pin.sha256
        assert fake_request.yield_calls[0]["headers"] == {"Range": "bytes=8-"}

    def test_do_download_archive_hashes_the_bytes_already_on_disk(
        self, tmp_path, monkeypatch
    ):
        (tmp_path / "voice.tar.gz").write_bytes(b"tampered")
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=206,
                    headers={"Content-Range": "bytes 8-12/13"},
                    body=b"bytes",
                )
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        _pin(monkeypatch, "voice.tar.gz", b"archive-bytes")

        __, sha256 = _download_archive(tmp_path)

        assert sha256 == hashlib.sha256(b"tamperedbytes").hexdigest()

    def test_do_download_archive_restarts_when_the_leftover_is_already_full_size(
        self, tmp_path, monkeypatch
    ):
        body = b"fresh-archive-bytes"
        (tmp_path / "voice.tar.gz").write_bytes(b"x" * len(body))
        fake_request = _FakeMureq(
            stream_responses=[_FakeResponse(status=200, body=body)]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        _pin(monkeypatch, "voice.tar.gz", body)

        target, __ = _download_archive(tmp_path)

        with open(target, "rb") as f:
            assert f.read() == body
        assert not fake_request.yield_calls[0].get("headers")

    def test_do_download_archive_keeps_the_partial_when_the_server_fails(
        self, tmp_path, monkeypatch
    ):
        leftover = b"partial-bytes"
        target_path = tmp_path / "voice.tar.gz"
        target_path.write_bytes(leftover)
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(status=500, headers={}, body=b""),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        _pin(monkeypatch, "voice.tar.gz", leftover + b"-and-more")

        with pytest.raises(RuntimeError, match=r"\(status 500\)"):
            _download_archive(tmp_path)

        assert target_path.read_bytes() == leftover

    def test_success_installs_the_archive_and_offers_a_restart(
        self, tmp_path, monkeypatch
    ):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra.wx, "YES", "YES")
        monkeypatch.setattr(
            download_infra.gui, "messageBox", MagicMock(return_value="YES")
        )
        restart_mock = MagicMock()
        monkeypatch.setattr(download_infra.core, "restart", restart_mock)
        call_later_mock = MagicMock()
        monkeypatch.setattr(download_infra.wx, "CallLater", call_later_mock)

        tar_path = _make_tar(
            tmp_path,
            "en_US-lessac-medium.tar.gz",
            {
                "en_US-lessac+RT-medium.onnx": b"rt-model",
                "en_US-lessac+RT-medium.onnx.json": b"{}",
            },
        )
        voice = _piper_voice(key="en_US-lessac-medium", has_rt_variant=True)
        downloader = PiperRTVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()

        pin = _pin(monkeypatch, tar_path.name, tar_path.read_bytes())

        downloader.done_callback((str(tar_path), pin.sha256))

        installed = (
            voices_dir / "en_US-lessac+RT-medium" / "en_US-lessac+RT-medium.onnx"
        )
        assert installed.read_bytes() == b"rt-model"
        downloader.success_callback.assert_called_once()
        call_later_mock.assert_called_once_with(200, restart_mock)
        restart_mock.assert_not_called()

    def test_extraction_failure_is_reported_without_crashing(
        self, tmp_path, monkeypatch
    ):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        messagebox_mock = MagicMock()
        monkeypatch.setattr(download_infra.gui, "messageBox", messagebox_mock)

        not_a_tar = tmp_path / "corrupt.tar.gz"
        not_a_tar.write_bytes(b"not actually a tar file")
        voice = _piper_voice(key="en_US-lessac-medium", has_rt_variant=True)
        downloader = PiperRTVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()

        pin = _pin(monkeypatch, not_a_tar.name, not_a_tar.read_bytes())

        downloader.done_callback((str(not_a_tar), pin.sha256))

        assert not not_a_tar.exists()
        downloader.success_callback.assert_not_called()
        messagebox_mock.assert_called_once()

    def test_sha256_mismatch_does_not_install_and_deletes_the_archive(
        self, tmp_path, monkeypatch
    ):
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        messagebox_mock = MagicMock()
        monkeypatch.setattr(download_infra.gui, "messageBox", messagebox_mock)

        archive = _make_tar(
            tmp_path,
            "en_US-lessac+RT-medium.tar.gz",
            {
                "en_US-lessac+RT-medium.onnx": b"other-model",
                "en_US-lessac+RT-medium.onnx.json": b"{}",
            },
        )
        _pin(monkeypatch, archive.name, b"the-published-archive")
        voice = _piper_voice(key="en_US-lessac-medium", has_rt_variant=True)
        downloader = PiperRTVoiceDownloader(voice, success_callback=MagicMock())
        downloader.progress_dialog = MagicMock()

        downloader.done_callback(
            (str(archive), hashlib.sha256(archive.read_bytes()).hexdigest())
        )

        assert not archive.exists()
        assert not voices_dir.joinpath("en_US-lessac+RT-medium").exists()
        downloader.success_callback.assert_not_called()
        messagebox_mock.assert_called_once()


class _SyncExecutor:
    """Stand-in for THREAD_POOL_EXECUTOR that runs work inline, so `.download()`
    can be tested without waiting on a real background thread."""

    def submit(self, fn, *args, **kwargs):
        future = Future()
        try:
            result = fn(*args, **kwargs)
        except Exception as e:
            future.set_exception(e)
        else:
            future.set_result(result)
        return future


class TestDownloadWiresProgressDialogToInstall:
    """`.download()`, `_progress_title`, `_success_message`, and
    `_failure_message` are the shared BaseVoiceDownloader machinery neither
    class's other tests exercise -- those go through done_callback()/
    download_voice_files()/download_voice_archive() directly instead."""

    @pytest.fixture
    def sync_executor(self, monkeypatch):
        monkeypatch.setattr(download_infra, "THREAD_POOL_EXECUTOR", _SyncExecutor())

    @pytest.fixture
    def progress_dialog(self, monkeypatch):
        instance = MagicMock()
        dialog_cls = MagicMock(return_value=instance)
        monkeypatch.setattr(download_infra.wx, "ProgressDialog", dialog_cls)
        return dialog_cls, instance

    def test_standard_download_uses_the_voice_progress_title_and_installs(
        self, tmp_path, monkeypatch, sync_executor, progress_dialog
    ):
        dialog_cls, __ = progress_dialog
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        body = b"model-bytes"
        file = PiperVoiceFile(
            file_path="en/en_US-lessac-medium.onnx",
            size_in_bytes=len(body),
            md5hash=hashlib.md5(body).hexdigest(),
        )
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=200,
                    headers={"Content-Type": "application/octet-stream"},
                    body=body,
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        voice = _piper_voice(key="en_US-lessac-medium", files=[file])
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())

        downloader.download()

        assert (
            dialog_cls.call_args.kwargs["title"]
            == "Downloading voice en_US-lessac-medium"
        )
        installed = voices_dir / "en_US-lessac-medium" / file.name
        assert installed.read_bytes() == body
        downloader.success_callback.assert_called_once()

    def test_rt_download_uses_the_fast_variant_progress_title_and_installs(
        self, tmp_path, monkeypatch, sync_executor, progress_dialog
    ):
        dialog_cls, __ = progress_dialog
        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        tar_path = _make_tar(
            tmp_path,
            "en_US-lessac-medium.tar.gz",
            {
                "en_US-lessac+RT-medium.onnx": b"rt-model",
                "en_US-lessac+RT-medium.onnx.json": b"{}",
            },
        )
        body = tar_path.read_bytes()
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=200, headers={"Content-Length": str(len(body))}, body=body
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        _pin(monkeypatch, "en_US-lessac+RT-medium.tar.gz", body)
        voice = _piper_voice(key="en_US-lessac-medium", has_rt_variant=True)
        downloader = PiperRTVoiceDownloader(voice, success_callback=MagicMock())

        downloader.download()

        assert (
            dialog_cls.call_args.kwargs["title"]
            == "Downloading fast variant of the voice en_US-lessac-medium"
        )
        installed = (
            voices_dir / "en_US-lessac+RT-medium" / "en_US-lessac+RT-medium.onnx"
        )
        assert installed.read_bytes() == b"rt-model"
        downloader.success_callback.assert_called_once()

    def test_standard_and_rt_failure_messages_differ(
        self, tmp_path, monkeypatch, sync_executor, progress_dialog
    ):

        voices_dir = tmp_path / "voices"
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(voices_dir))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(voices_dir))
        messagebox_mock = MagicMock()
        monkeypatch.setattr(download_infra.gui, "messageBox", messagebox_mock)
        fake_request = _FakeMureq(stream_responses=[_FakeResponse(status=404)])
        monkeypatch.setattr(download_infra, "request", fake_request)

        voice = _piper_voice(
            key="en_US-lessac-medium",
            files=[
                PiperVoiceFile(file_path="en/f.onnx", size_in_bytes=1, md5hash="x"),
            ],
        )
        PiperVoiceDownloader(voice, success_callback=MagicMock()).download()
        std_message = messagebox_mock.call_args.args[0]

        messagebox_mock.reset_mock()
        fake_request._stream_responses.append(_FakeResponse(status=404))
        rt_voice = _piper_voice(key="en_US-lessac-medium", has_rt_variant=True)
        PiperRTVoiceDownloader(rt_voice, success_callback=MagicMock()).download()
        rt_message = messagebox_mock.call_args.args[0]

        assert std_message != rt_message
        assert "fast variant" not in std_message
        assert "fast variant" in rt_message


class TestVoiceJsonSidecarWrittenOnInstall:
    def test_install_writes_voice_json_sidecar(self, tmp_path, monkeypatch):
        monkeypatch.setattr(downloaders, "DENGJEN_VOICES_DIR", str(tmp_path))
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(tmp_path))
        language = PiperVoiceLanguage(
            code="en_US",
            family="English",
            region="US",
            name_native="English",
            name_english="English",
            country_english="United States",
        )
        voice = PiperVoice(
            key="en_US-libritts-high",
            name="libritts",
            quality=PiperVoiceQualityLevel.High,
            num_speakers=1,
            speaker_id_map={},
            language=language,
            files=[
                PiperVoiceFile(
                    file_path="en/en_US/libritts/high/en_US-libritts-high.onnx",
                    size_in_bytes=4,
                    md5hash="37b59afd592725f9305e484a5d7f5168",
                )
            ],
        )
        downloader = PiperVoiceDownloader(voice, success_callback=lambda: None)
        onnx_file = voice.files[0]
        src = os.path.join(downloader.download_dir, onnx_file.name)
        with open(src, "wb") as f:
            f.write(b"\x00\x01\x02\x03")

        downloader._install(
            [(onnx_file, src, hashlib.md5(b"\x00\x01\x02\x03").hexdigest())]
        )

        sidecar = tmp_path / "en_US-libritts-high" / "voice.json"
        assert sidecar.exists()
        data = json.loads(sidecar.read_text())
        assert data["model_type"] == "piper"


class TestMeloTTSInstallSafety:
    @pytest.mark.parametrize(
        "model_path",
        [
            None,
            "",
            "  ",
            5,
            "../model.onnx",
            "/etc/model.onnx",
            "C:\\model.onnx",
            "\\model.onnx",
            "a/../../x.onnx",
        ],
    )
    def test_rejects_an_unusable_model_path(self, tmp_path, model_path):
        manifest = {**MELOTTS_MANIFEST, "model_path": model_path}
        tar_path = _melotts_tar(tmp_path, manifest=manifest)
        voices_dir = tmp_path / "voices"
        with pytest.raises(ValueError, match="model_path"):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(voices_dir)
            )
        assert not voices_dir.exists()

    def test_rejects_a_model_path_the_archive_does_not_contain(self, tmp_path):
        manifest = {**MELOTTS_MANIFEST, "model_path": "weights.onnx"}
        tar_path = _melotts_tar(tmp_path, manifest=manifest)
        voices_dir = tmp_path / "voices"
        with pytest.raises(ValueError, match="missing"):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(voices_dir)
            )
        assert not voices_dir.exists()

    def test_accepts_a_nested_relative_model_path(self, tmp_path):
        manifest = {**MELOTTS_MANIFEST, "model_path": "models/model.onnx"}
        tar_path = _melotts_tar(
            tmp_path, manifest=manifest, extra={"models/model.onnx": b"nested"}
        )
        voices_dir = tmp_path / "voices"
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(voices_dir)
        )
        assert (voices_dir / key / "models" / "model.onnx").read_bytes() == b"nested"

    def test_reinstall_replaces_stale_files(self, tmp_path):
        (tmp_path / "one").mkdir()
        (tmp_path / "two").mkdir()
        first = _melotts_tar(tmp_path / "one", extra={"stale.txt": b"old"})
        second = _melotts_tar(tmp_path / "two")
        voices_dir = tmp_path / "voices"
        key = voice_download.install_voice_from_tar_archive(str(first), str(voices_dir))
        voice_download.install_voice_from_tar_archive(
            str(second), str(voices_dir), confirm_replace=lambda _key: True
        )
        assert not (voices_dir / key / "stale.txt").exists()
        assert (voices_dir / key / "model.onnx").exists()
        assert [p.name for p in voices_dir.iterdir()] == [key]

    def test_failed_reinstall_keeps_the_existing_voice_and_leaves_no_debris(
        self, tmp_path, monkeypatch
    ):
        (tmp_path / "one").mkdir()
        (tmp_path / "two").mkdir()
        first = _melotts_tar(tmp_path / "one")
        second = _melotts_tar(tmp_path / "two")
        voices_dir = tmp_path / "voices"
        key = voice_download.install_voice_from_tar_archive(str(first), str(voices_dir))
        monkeypatch.setattr(
            archive_install.voice_metadata,
            "write",
            MagicMock(side_effect=OSError("disk full")),
        )
        with pytest.raises(OSError, match="disk full"):
            voice_download.install_voice_from_tar_archive(
                str(second), str(voices_dir), confirm_replace=lambda _key: True
            )
        assert (voices_dir / key / "model.onnx").read_bytes() == b"model-bytes"
        assert [p.name for p in voices_dir.iterdir()] == [key]

    def test_key_keeps_only_ascii_word_characters(self, tmp_path):
        tar_path = _melotts_tar(tmp_path, name="m\u00e9lo en.tar.gz")
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(tmp_path / "voices")
        )
        assert key == "melotts-m_lo_en"


def _staged_voice(root, file_name):
    with fs_safety.staging_dir(root) as staging:
        (staging / file_name).write_text(file_name)
        fs_safety.merge_into(staging, root / "voice")


def _acl_of(path):
    listing = subprocess.run(
        ["icacls", str(path)], capture_output=True, text=True, check=True
    ).stdout
    return [
        line.replace(str(path), "").strip()
        for line in listing.splitlines()
        if ":(" in line
    ]


class TestStagedInstallFolders:
    def test_staging_is_outside_the_listed_voices_folder(self, tmp_path):
        root = tmp_path / "voices"

        with fs_safety.staging_dir(root):
            assert list(root.iterdir()) == []

    def test_an_undeletable_backup_is_not_left_among_the_voices(
        self, tmp_path, monkeypatch
    ):
        root = tmp_path / "voices"
        _staged_voice(root, "old")
        monkeypatch.setattr(fs_safety.shutil, "rmtree", lambda *a, **kw: None)

        _staged_voice(root, "new")

        assert [p.name for p in root.iterdir()] == ["voice"]

    def test_the_next_install_restores_a_voice_stranded_mid_swap(
        self, tmp_path, monkeypatch
    ):
        root = tmp_path / "voices"
        _staged_voice(root, "old")
        real_rename = fs_safety.Path.rename

        def die_when_publishing(path, target):
            if (path / "interrupted").exists():
                raise KeyboardInterrupt
            return real_rename(path, target)

        with monkeypatch.context() as patch:
            patch.setattr(fs_safety.Path, "rename", die_when_publishing)
            with pytest.raises(KeyboardInterrupt):
                _staged_voice(root, "interrupted")
        _staged_voice(root, "new")

        assert sorted(p.name for p in (root / "voice").iterdir()) == ["new", "old"]

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows ACLs")
    def test_staging_inherits_the_permissions_of_its_surroundings(self, tmp_path):
        (tmp_path / "plain").mkdir()

        with fs_safety.staging_dir(tmp_path / "voices") as staging:
            assert _acl_of(staging) == _acl_of(tmp_path / "plain")

    def test_fast_variant_rejects_a_key_that_escapes_the_downloads_folder(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(
            download_infra, "DENGJEN_VOICES_DIR", str(tmp_path / "a" / "b")
        )
        voice = _piper_voice(key="../../en_US-lessac-medium", has_rt_variant=True)

        with pytest.raises(ValueError, match="outside the voices directory"):
            PiperRTVoiceDownloader(voice, success_callback=MagicMock())


class TestHostingOverrides:
    def test_piper_file_download_url_uses_the_configured_prefix(
        self, hosting_overrides
    ):
        hosting_overrides["piper_download_prefix"] = "https://mirror.example/piper"

        f = PiperVoiceFile(file_path="en/x.onnx", size_in_bytes=1, md5hash="x")

        assert f.download_url == "https://mirror.example/piper/en/x.onnx"

    def test_rt_variant_download_url_uses_the_configured_prefix(
        self, hosting_overrides
    ):
        hosting_overrides["rt_download_prefix"] = "https://mirror.example/rt"
        voice = _piper_voice(key="en_US-lessac-medium", has_rt_variant=True)

        assert voice.get_rt_variant_download_url() == (
            "https://mirror.example/rt/en_US-lessac+RT-medium.tar.gz"
        )

    def test_catalog_refresh_fetches_from_the_configured_list_urls(
        self, hosting_overrides, tmp_path, monkeypatch
    ):
        hosting_overrides["piper_list_url"] = "https://mirror.example/piper.json"
        hosting_overrides["rt_list_url"] = "https://mirror.example/rt.json"
        monkeypatch.setattr(
            catalog,
            "PIPER_VOICES_JSON_LOCAL_CACHE",
            str(tmp_path / "piper-voices.json"),
        )
        entry = {
            "key": "en_US-amy-low",
            "name": "amy",
            "quality": "low",
            "num_speakers": 1,
            "speaker_id_map": {},
            "language": {
                "code": "en_US",
                "family": "en",
                "region": "US",
                "name_native": "English",
                "name_english": "English",
                "country_english": "United States",
            },
            "files": {"en/amy.onnx": {"size_bytes": 5, "md5_digest": "a"}},
        }
        fake_request = _FakeMureq(
            stream_responses=[
                _json_response({"en_US-amy-low": entry}),
                _json_response({}),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)

        catalog._refresh_voices_cache()

        assert fake_request.yield_urls == [
            "https://mirror.example/piper.json",
            "https://mirror.example/rt.json",
        ]

    def test_the_voice_list_limit_is_5_mib(self):
        assert catalog.MAX_CATALOG_BYTES == 5 * 1024 * 1024

    @pytest.mark.parametrize("oversized", [0, 1], ids=["piper-list", "rt-list"])
    def test_an_oversized_list_keeps_the_last_good_cache(
        self, tmp_path, monkeypatch, oversized
    ):
        cache = tmp_path / "piper-voices.json"
        cache.write_text("last good", encoding="utf-8")
        monkeypatch.setattr(catalog, "PIPER_VOICES_JSON_LOCAL_CACHE", str(cache))
        monkeypatch.setattr(catalog, "MAX_CATALOG_BYTES", 3)
        responses = [_json_response({}), _json_response({})]
        responses[oversized] = _FakeResponse(body=b"abcd")
        monkeypatch.setattr(
            download_infra, "request", _FakeMureq(stream_responses=responses)
        )

        with pytest.raises(RuntimeError, match="3-byte limit"):
            catalog._refresh_voices_cache()

        assert cache.read_text(encoding="utf-8") == "last good"


_OVERSIZED_PADDING = "x" * (5 * 1024 * 1024)


class TestArchiveMemberPaths:
    @pytest.mark.parametrize(
        "extra",
        [
            {"././model.onnx": b"other"},
            {"a/model.onnx": b"one", "a\\model.onnx": b"two"},
            {"a/model.onnx": b"one", "a//./model.onnx": b"two"},
        ],
        ids=["dot-prefix", "backslash", "empty-and-dot-parts"],
    )
    def test_rejects_two_spellings_of_one_file(self, tmp_path, extra):
        tar_path = _melotts_tar(tmp_path, extra=extra)
        voices_dir = tmp_path / "voices"
        with pytest.raises(ValueError, match="collide"):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(voices_dir)
            )
        assert not voices_dir.exists()

    def test_rejects_a_model_nested_with_a_backslash(self, tmp_path):
        tar_path = _make_tar(
            tmp_path,
            "en_US-amy-low.tar.gz",
            {"sub\\en_US-amy-low.onnx": b"m", "en_US-amy-low.onnx.json": b"{}"},
        )
        voices_dir = tmp_path / "voices"
        with pytest.raises(ValueError, match="archive root"):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(voices_dir)
            )
        assert not voices_dir.exists()


class TestArchiveMetadataLimit:
    def test_rejects_an_oversized_manifest(self, tmp_path):
        manifest = {**MELOTTS_MANIFEST, "padding": _OVERSIZED_PADDING}
        tar_path = _melotts_tar(tmp_path, manifest=manifest)
        voices_dir = tmp_path / "voices"
        with pytest.raises(archive_install.ArchiveLimitError):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(voices_dir)
            )
        assert not voices_dir.exists()

    def test_rejects_an_oversized_piper_config_used_for_the_key(self, tmp_path):
        config = {
            "language": {"code": "en_US"},
            "dataset": "amy",
            "audio": {"quality": "low"},
            "padding": _OVERSIZED_PADDING,
        }
        tar_path = _make_tar(
            tmp_path,
            "voice.tar.gz",
            {"model.onnx": b"m", "model.onnx.json": json.dumps(config).encode()},
        )
        voices_dir = tmp_path / "voices"
        with pytest.raises(archive_install.ArchiveLimitError):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(voices_dir)
            )
        assert not voices_dir.exists()


class TestReplaceAfterInterruptedSwap:
    def test_still_asks_before_replacing_the_stranded_voice(self, tmp_path):
        tar_path = _melotts_tar(tmp_path)
        voices_dir = tmp_path / "voices"
        key = voice_download.install_voice_from_tar_archive(
            str(tar_path), str(voices_dir)
        )
        (voices_dir / key).rename(fs_safety._backup_of(voices_dir / key))

        with pytest.raises(archive_install.ReplaceDeclinedError):
            voice_download.install_voice_from_tar_archive(
                str(tar_path), str(voices_dir), confirm_replace=lambda _key: False
            )

        assert (voices_dir / key / "model.onnx").read_bytes() == b"model-bytes"


class TestCatalogRefreshKeepsTheValidCache:
    def test_invalid_catalog_data_does_not_overwrite_the_cache(
        self, tmp_path, monkeypatch
    ):
        cache = tmp_path / "piper-voices.json"
        cache.write_text("the valid cache")
        monkeypatch.setattr(catalog, "PIPER_VOICES_JSON_LOCAL_CACHE", str(cache))
        fake_request = _FakeMureq(
            stream_responses=[
                _json_response({"en_US-amy-low": {"key": "en_US-amy-low"}}),
                _json_response({}),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)

        with pytest.raises(KeyError):
            catalog._refresh_voices_cache()

        assert cache.read_text() == "the valid cache"

    def test_an_empty_catalog_does_not_overwrite_the_cache(self, tmp_path, monkeypatch):
        cache = tmp_path / "piper-voices.json"
        cache.write_text("the valid cache")
        monkeypatch.setattr(catalog, "PIPER_VOICES_JSON_LOCAL_CACHE", str(cache))
        fake_request = _FakeMureq(
            stream_responses=[
                _json_response({}),
                _json_response({}),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)

        with pytest.raises(ValueError, match="empty"):
            catalog._refresh_voices_cache()

        assert cache.read_text() == "the valid cache"

    def test_a_failed_write_keeps_the_cache(self, tmp_path, monkeypatch):
        cache = tmp_path / "piper-voices.json"
        cache.write_text("the valid cache")
        monkeypatch.setattr(catalog, "PIPER_VOICES_JSON_LOCAL_CACHE", str(cache))
        entry = {
            "key": "en_US-amy-low",
            "name": "\ud800",
            "quality": "low",
            "num_speakers": 1,
            "speaker_id_map": {},
            "language": {
                "code": "en_US",
                "family": "en",
                "region": "US",
                "name_native": "English",
                "name_english": "English",
                "country_english": "United States",
            },
            "files": {"en/amy.onnx": {"size_bytes": 5, "md5_digest": "a"}},
        }
        fake_request = _FakeMureq(
            stream_responses=[
                _json_response({"en_US-amy-low": entry}),
                _json_response({}),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)

        with pytest.raises(UnicodeEncodeError):
            catalog._refresh_voices_cache()

        assert cache.read_text() == "the valid cache"
        assert list(tmp_path.iterdir()) == [cache]


class TestUnsatisfiableResume:
    def test_a_416_drops_the_partial_voice_file(self, tmp_path, monkeypatch):
        partial_file = tmp_path / "en" / "f.onnx"
        partial_file.parent.mkdir()
        partial_file.write_bytes(b"leftover")
        fake_request = _FakeMureq(stream_responses=[_FakeResponse(status=416)])
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = PiperVoiceFile(file_path="en/f.onnx", size_in_bytes=0, md5hash="x")

        with pytest.raises(RuntimeError, match="416"):
            PiperVoiceDownloader._do_download_file(file, str(tmp_path), MagicMock())

        assert not partial_file.exists()

    def test_a_416_drops_the_partial_archive(self, tmp_path, monkeypatch):
        partial_file = tmp_path / "voice.tar.gz"
        partial_file.write_bytes(b"leftover")
        monkeypatch.setitem(
            downloaders.RT_ARCHIVE_PINS, "voice.tar.gz", MagicMock(size=100)
        )
        fake_request = _FakeMureq(stream_responses=[_FakeResponse(status=416)])
        monkeypatch.setattr(download_infra, "request", fake_request)

        with pytest.raises(RuntimeError, match="416"):
            downloaders.PiperRTVoiceDownloader._do_download_archive(
                "https://example.test/voice.tar.gz",
                "voice.tar.gz",
                str(tmp_path),
                MagicMock(),
            )

        assert not partial_file.exists()


class TestVoiceFileSizeCeiling:
    @pytest.mark.parametrize(
        "catalog_size", [0, 10**12], ids=["size-unknown", "size-absurd"]
    )
    def test_application_limit_applies_whatever_the_catalog_says(
        self, tmp_path, monkeypatch, catalog_size
    ):
        monkeypatch.setattr(downloaders, "MAX_VOICE_FILE_BYTES", 4)
        fake_request = _FakeMureq(
            stream_responses=[_FakeResponse(status=200, body=b"too-many-bytes")]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)
        file = PiperVoiceFile(
            file_path="en/f.onnx", size_in_bytes=catalog_size, md5hash="x"
        )

        with pytest.raises(RuntimeError, match="limit"):
            PiperVoiceDownloader._do_download_file(file, str(tmp_path), MagicMock())


class _PendingExecutor:
    def submit(self, fn, *args, **kwargs):
        return Future()


class _RejectingExecutor:
    def submit(self, fn, *args, **kwargs):
        raise RuntimeError("executor is shut down")


class TestOneDownloadPerFolder:
    @pytest.fixture
    def dialog_cls(self, tmp_path, monkeypatch):
        monkeypatch.setattr(download_infra, "DENGJEN_VOICES_DIR", str(tmp_path))
        monkeypatch.setattr(download_infra, "THREAD_POOL_EXECUTOR", _PendingExecutor())
        monkeypatch.setattr(download_infra.gui, "messageBox", MagicMock())
        dialog_cls = MagicMock()
        monkeypatch.setattr(download_infra.wx, "ProgressDialog", dialog_cls)
        return dialog_cls

    @staticmethod
    def _start():
        voice = _piper_voice(key="en_US-lessac-medium")
        downloader = PiperVoiceDownloader(voice, success_callback=MagicMock())
        downloader.download()
        return downloader

    def test_a_second_attempt_raises_the_running_dialog(self, dialog_cls):
        self._start()
        self._start()

        dialog_cls.assert_called_once()
        dialog_cls.return_value.Raise.assert_called_once()

    def test_a_second_attempt_tells_the_user(self, dialog_cls):
        self._start()
        self._start()

        download_infra.gui.messageBox.assert_called_once()
        assert "already" in download_infra.gui.messageBox.call_args.args[0]

    @pytest.mark.parametrize("has_error", [False, True], ids=["success", "failure"])
    def test_a_finished_download_frees_the_folder(self, dialog_cls, has_error):
        first = self._start()
        first._on_download_complete(has_error, None, RuntimeError("no network"))

        self._start()

        assert dialog_cls.call_count == 2

    def test_a_download_that_cannot_start_frees_the_folder(
        self, dialog_cls, monkeypatch
    ):
        monkeypatch.setattr(
            download_infra, "THREAD_POOL_EXECUTOR", _RejectingExecutor()
        )
        with pytest.raises(RuntimeError, match="shut down"):
            self._start()
        monkeypatch.setattr(download_infra, "THREAD_POOL_EXECUTOR", _PendingExecutor())

        self._start()

        assert dialog_cls.call_count == 2
        dialog_cls.return_value.Destroy.assert_called_once()
