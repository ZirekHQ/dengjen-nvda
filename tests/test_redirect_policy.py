"""
Only downloads whose SHA-256 is checked may follow a redirect that is not HTTPS.
"""

import hashlib
import io
import os
import sys
from contextlib import contextmanager
from unittest.mock import MagicMock

import addonHandler
import pytest

from tests.conftest import GLOBAL_PLUGIN_PKG_DIR, load_module_from_path

addonHandler.initTranslation()


def _load(name):
    return load_module_from_path(
        f"dengjen_tts_global_plugin._{name}_redirect_policy",
        os.path.join(GLOBAL_PLUGIN_PKG_DIR, f"{name}.py"),
        package="dengjen_tts_global_plugin",
    )


voice_download = _load("voice_download")
kokoro_download = _load("kokoro_download")
piper_plus_download = _load("piper_plus_download")
japanese_download = _load("japanese_dictionary_download")
download_infra = sys.modules["dengjen_tts_global_plugin.download_infra"]

BODY = b"payload"
BODY_SHA256 = hashlib.sha256(BODY).hexdigest()
HTTPS_URL = "https://example.com/file"
HTTP_URL = "http://cdn.example.com/file"


class _Response:
    def __init__(self, status, headers):
        self.status = status
        self._headers = headers
        self.read = io.BytesIO(BODY).read

    def getheader(self, name, default=None):
        return self._headers.get(name, default)

    def close(self):
        pass


def _redirect(location, status=302):
    return _Response(status, {"Location": location})


def _ok():
    return _Response(
        200,
        {"Content-Type": "application/octet-stream", "Content-Length": str(len(BODY))},
    )


@pytest.fixture
def serve(monkeypatch):
    """Return a function that serves `responses` in order and returns the URL log."""

    def install(*responses):
        queue, seen = list(responses), []

        @contextmanager
        def yield_response(method, url, **kwargs):
            seen.append(url)
            yield queue.pop(0)

        monkeypatch.setattr(
            download_infra, "request", MagicMock(yield_response=yield_response)
        )
        return seen

    return install


class TestFollowRedirects:
    @pytest.mark.parametrize("status", download_infra.REDIRECT_STATUSES)
    def test_rejects_a_redirect_to_http_without_requesting_it(self, serve, status):
        seen = serve(_redirect(HTTP_URL, status), _ok())

        with (
            pytest.raises(RuntimeError, match="not HTTPS"),
            download_infra.follow_redirects(HTTPS_URL, "file"),
        ):
            pass

        assert seen == [HTTPS_URL]

    def test_rejects_a_later_hop_to_http(self, serve):
        second = "https://cdn.example.com/hop"
        seen = serve(_redirect(second), _redirect(HTTP_URL), _ok())

        with (
            pytest.raises(RuntimeError, match="not HTTPS"),
            download_infra.follow_redirects(HTTPS_URL, "file"),
        ):
            pass

        assert seen == [HTTPS_URL, second]

    @pytest.mark.parametrize(
        "location, target",
        [
            ("https://cdn.example.com/f", "https://cdn.example.com/f"),
            ("HTTPS://cdn.example.com/f", "https://cdn.example.com/f"),
            ("/resolved/f", "https://example.com/resolved/f"),
            ("//cdn.example.com/f", "https://cdn.example.com/f"),
        ],
    )
    def test_follows_a_redirect_that_stays_on_https(self, serve, location, target):
        seen = serve(_redirect(location), _ok())

        with download_infra.follow_redirects(HTTPS_URL, "file") as response:
            assert response.read() == BODY

        assert seen[-1].lower() == target

    def test_follows_http_when_the_caller_checks_sha256(self, serve):
        seen = serve(_redirect(HTTP_URL), _ok())

        with download_infra.follow_redirects(
            HTTPS_URL, "file", sha256_checked=True
        ) as response:
            assert response.read() == BODY

        assert seen == [HTTPS_URL, HTTP_URL]


class TestDownloadsWithoutASha256Check:
    def test_a_piper_voice_file_rejects_a_redirect_to_http(self, serve, tmp_path):
        serve(_redirect(HTTP_URL), _ok())
        file = voice_download.PiperVoiceFile(
            file_path="en/x.onnx", size_in_bytes=len(BODY), md5hash="unused"
        )

        with pytest.raises(RuntimeError, match="not HTTPS"):
            voice_download.PiperVoiceDownloader._do_download_file(
                file, str(tmp_path), MagicMock()
            )


class TestFastVariantArchive:
    """Stays HTTPS-only although its SHA-256 is checked."""

    @pytest.mark.parametrize("partial", [b"", b"stale"])
    def test_a_voice_archive_rejects_a_redirect_to_http(
        self, serve, tmp_path, monkeypatch, partial
    ):
        downloaders = sys.modules["dengjen_tts_global_plugin.downloaders"]
        pin = downloaders.RTArchivePin(len(BODY), BODY_SHA256)
        monkeypatch.setitem(downloaders.RT_ARCHIVE_PINS, "voice.tar.gz", pin)
        (tmp_path / "voice.tar.gz").write_bytes(partial)
        serve(_redirect(HTTP_URL), _ok())

        with pytest.raises(RuntimeError, match="not HTTPS"):
            voice_download.PiperRTVoiceDownloader._do_download_archive(
                HTTPS_URL, "voice.tar.gz", str(tmp_path), MagicMock()
            )


class TestDownloadsWithASha256Check:
    def test_kokoro_follows_a_redirect_to_http(self, serve, tmp_path, monkeypatch):
        monkeypatch.setitem(
            kokoro_download.KOKORO_SHA256, "tokenizer.json", BODY_SHA256
        )
        serve(_redirect(HTTP_URL), _ok())

        kokoro_download._download_to_file("tokenizer.json", tmp_path / "t.json")

        assert (tmp_path / "t.json").read_bytes() == BODY

    def test_piper_plus_follows_a_redirect_to_http(self, serve, tmp_path):
        spec = piper_plus_download.PIPER_PLUS_MODELS[0]
        serve(_redirect(HTTP_URL), _ok())

        piper_plus_download._download_to_file(
            spec,
            spec.config_path,
            BODY_SHA256,
            tmp_path / "c.json",
            max_bytes=spec.config_size,
        )

        assert (tmp_path / "c.json").read_bytes() == BODY

    def test_japanese_dictionary_follows_a_redirect_to_http(self, serve, tmp_path):
        serve(_redirect(HTTP_URL), _ok())

        japanese_download.download_archive(tmp_path / "d.tar.gz", MagicMock())

        assert (tmp_path / "d.tar.gz").read_bytes() == BODY
