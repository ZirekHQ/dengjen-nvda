"""
Tests for download_infra.py: the backend-agnostic HTTP download machinery
shared by voice_download.py (Piper) and kokoro_download.py (Kokoro) --
redirect following, TLS trust-store-gap fallback, and resumable streaming to
disk.

Network is never exercised: `request` (mureq, the vendored HTTP client) is
monkeypatched per-test with canned responses.
"""

import hashlib
import io
import os
import socket
import ssl
import threading
from contextlib import contextmanager
from http.client import HTTPException
from unittest.mock import MagicMock

import addonHandler
import pytest

from tests.conftest import GLOBAL_PLUGIN_PKG_DIR, load_module_from_path

addonHandler.initTranslation()

# Loaded under a private name deliberately: this file never goes through
# voice_download.py, so reusing the canonical dotted name here would risk
# clobbering the real module or creating test-collection-order dependence.
download_infra = load_module_from_path(
    "dengjen_tts_global_plugin._download_infra_under_test",
    os.path.join(GLOBAL_PLUGIN_PKG_DIR, "download_infra.py"),
    package="dengjen_tts_global_plugin",
)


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


class _FakeMureq:
    """Stands in for the `mureq` module download_infra imports as `request`.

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


def _cert_verification_error():
    """An HTTPException as mureq wraps a TLS trust-store failure, i.e. with
    the original ssl.SSLCertVerificationError preserved as __cause__."""
    exc = HTTPException("certificate verify failed")
    exc.__cause__ = ssl.SSLCertVerificationError(
        "unable to get local issuer certificate"
    )
    return exc


class TestCertVerificationFallback:
    """`fetch_bytes`/`_yield_response_with_cert_fallback` retry
    once against the vendored CA bundle when the OS trust store is missing a
    root CA (issue #132), but must not mask unrelated HTTPExceptions."""

    @pytest.fixture
    def fallback_context(self, monkeypatch):
        sentinel = object()
        monkeypatch.setattr(download_infra, "_fallback_ssl_context", lambda: sentinel)
        return sentinel

    def test_fetch_retries_with_fallback_context_on_cert_error(
        self, monkeypatch, fallback_context
    ):
        fake_request = _FakeMureq(
            stream_responses=[
                _cert_verification_error(),
                _FakeResponse(status=200, body=b"list-bytes"),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)

        result = download_infra.fetch_bytes(
            "https://example.com/voices.json", max_bytes=100
        )

        assert result == b"list-bytes"
        assert len(fake_request.yield_calls) == 2
        assert "ssl_context" not in fake_request.yield_calls[0]
        assert fake_request.yield_calls[1]["ssl_context"] is fallback_context

    def test_fetch_does_not_retry_on_unrelated_http_exception(self, monkeypatch):
        fake_request = _FakeMureq(stream_responses=[HTTPException("connection reset")])
        monkeypatch.setattr(download_infra, "request", fake_request)

        with pytest.raises(HTTPException, match="connection reset"):
            download_infra.fetch_bytes("https://example.com/voices.json", max_bytes=100)

        assert len(fake_request.yield_calls) == 1

    def test_yield_response_retries_with_fallback_context_on_cert_error(
        self, monkeypatch, fallback_context
    ):
        fake_request = _FakeMureq(
            stream_responses=[
                _cert_verification_error(),
                _FakeResponse(status=200, body=b"voice-bytes"),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)

        with download_infra._yield_response_with_cert_fallback(
            "GET", "https://example.com/voice.onnx"
        ) as response:
            assert response.read() == b"voice-bytes"

        assert len(fake_request.yield_calls) == 2
        assert "ssl_context" not in fake_request.yield_calls[0]
        assert fake_request.yield_calls[1]["ssl_context"] is fallback_context

    def test_yield_response_does_not_retry_on_unrelated_http_exception(
        self, monkeypatch
    ):
        fake_request = _FakeMureq(stream_responses=[HTTPException("connection reset")])
        monkeypatch.setattr(download_infra, "request", fake_request)

        with (
            pytest.raises(HTTPException, match="connection reset"),
            download_infra._yield_response_with_cert_fallback(
                "GET", "https://example.com/voice.onnx"
            ),
        ):
            pass

        assert len(fake_request.yield_calls) == 1

    def test_fallback_ssl_context_loads_the_vendored_cacert_bundle(self):
        download_infra._fallback_ssl_context.cache_clear()
        context = download_infra._fallback_ssl_context()
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname


@pytest.fixture
def raw_server():
    """Return a function that serves one raw HTTP response and returns its URL."""
    listeners = []

    def serve(response):
        listener = socket.create_server(("127.0.0.1", 0))
        listeners.append(listener)

        def answer():
            connection, _address = listener.accept()
            with connection:
                connection.recv(65536)
                connection.sendall(response)

        threading.Thread(target=answer, daemon=True).start()
        return f"http://127.0.0.1:{listener.getsockname()[1]}/file"

    yield serve
    for listener in listeners:
        listener.close()


def _raw_response(body, content_length=None, status=b"200 OK", headers=b""):
    if content_length is not None:
        headers += b"Content-Length: %d\r\n" % content_length
    head = b"HTTP/1.1 " + status + b"\r\nConnection: close\r\n"
    return head + headers + b"\r\n" + body


class TestBoundedFetch:
    """`fetch_bytes` never holds more than `max_bytes` + 1 of a body."""

    @pytest.mark.parametrize("content_length", [3, None])
    def test_returns_a_body_of_exactly_the_limit(self, raw_server, content_length):
        url = raw_server(_raw_response(b"abc", content_length))

        assert download_infra.fetch_bytes(url, max_bytes=3) == b"abc"

    @pytest.mark.parametrize("content_length", [4, None])
    def test_rejects_a_body_over_the_limit(self, raw_server, content_length):
        url = raw_server(_raw_response(b"abcd", content_length))

        with pytest.raises(RuntimeError, match="3-byte limit"):
            download_infra.fetch_bytes(url, max_bytes=3)

    def test_stops_reading_at_the_limit(self, raw_server):
        url = raw_server(_raw_response(b"abcdefgh", 1_000_000_000))

        with pytest.raises(RuntimeError, match="3-byte limit"):
            download_infra.fetch_bytes(url, max_bytes=3)

    def test_rejects_a_body_shorter_than_its_declared_length(self, raw_server):
        url = raw_server(_raw_response(b"abc", 10))

        with pytest.raises(RuntimeError, match="incomplete"):
            download_infra.fetch_bytes(url, max_bytes=100)

    @pytest.mark.parametrize(
        "headers",
        [
            b"Content-Length: 3\r\nContent-Length: 3\r\n",
            b"Content-Length: nonsense\r\n",
        ],
        ids=["duplicate", "non-numeric"],
    )
    def test_accepts_an_odd_content_length(self, raw_server, headers):
        url = raw_server(_raw_response(b"abc", headers=headers))

        assert download_infra.fetch_bytes(url, max_bytes=100) == b"abc"

    def test_ignores_content_length_on_a_chunked_body(self, raw_server):
        headers = b"Transfer-Encoding: chunked\r\nContent-Length: 999\r\n"
        url = raw_server(_raw_response(b"3\r\nabc\r\n0\r\n\r\n", headers=headers))

        assert download_infra.fetch_bytes(url, max_bytes=100) == b"abc"

    @pytest.mark.parametrize("status", [b"204 No Content", b"304 Not Modified"])
    def test_expects_no_body_from_a_bodiless_status(self, raw_server, status):
        url = raw_server(_raw_response(b"", 10, status=status))

        assert download_infra.fetch_bytes(url, max_bytes=100) == b""

    def test_reports_an_error_status_before_the_size_limit(self, raw_server):
        url = raw_server(_raw_response(b"abcd", 4, status=b"404 Not Found"))

        with pytest.raises(download_infra.request.HTTPErrorStatus) as error:
            download_infra.fetch_bytes(url, max_bytes=3)

        assert error.value.status_code == 404

    def test_closes_a_response_that_was_not_read_to_the_end(self, raw_server):
        url = raw_server(_raw_response(b"abcdefgh", 8))

        with download_infra._yield_response_with_cert_fallback("GET", url) as response:
            pass

        assert response.isclosed()


class TestResumablePartialSize:
    """`resumable_partial_size` decides whether a leftover file from a
    previous attempt is safe to resume from (issue #167)."""

    def test_returns_zero_when_no_partial_exists(self, tmp_path):
        target = tmp_path / "voice.onnx"
        assert download_infra.resumable_partial_size(str(target), 100) == 0

    def test_returns_existing_size_when_smaller_than_expected(self, tmp_path):
        target = tmp_path / "voice.onnx"
        target.write_bytes(b"x" * 40)
        assert download_infra.resumable_partial_size(str(target), 100) == 40

    def test_discards_a_partial_at_or_past_the_expected_size(self, tmp_path):
        target = tmp_path / "voice.onnx"
        target.write_bytes(b"x" * 100)
        assert download_infra.resumable_partial_size(str(target), 100) == 0

    def test_resumes_regardless_of_size_when_expected_size_is_unknown(self, tmp_path):
        target = tmp_path / "voice.tar.gz"
        target.write_bytes(b"x" * 100)
        assert download_infra.resumable_partial_size(str(target), 0) == 100


class TestStreamToFileResume:
    """`stream_to_file` appends to a partial file when the server honors the
    Range request (206), and restarts from scratch when it doesn't (issue #167)."""

    def test_appends_and_extends_the_hash_when_the_server_sends_206(self, tmp_path):
        target = tmp_path / "voice.onnx"
        target.write_bytes(b"already-")
        response = _FakeResponse(
            status=206,
            headers={"Content-Range": "bytes 8-17/18"},
            body=b"downloaded",
        )
        hasher = hashlib.md5(usedforsecurity=False)

        download_infra.stream_to_file(
            response, str(target), 18, MagicMock(), hasher, resume_offset=8
        )

        assert target.read_bytes() == b"already-downloaded"
        assert hasher.hexdigest() == hashlib.md5(b"already-downloaded").hexdigest()

    def test_overwrites_from_scratch_when_the_server_ignores_the_range(self, tmp_path):
        target = tmp_path / "voice.onnx"
        target.write_bytes(b"stale-partial-bytes")
        response = _FakeResponse(status=200, body=b"full-body")
        hasher = hashlib.md5(usedforsecurity=False)

        download_infra.stream_to_file(
            response, str(target), 9, MagicMock(), hasher, resume_offset=20
        )

        assert target.read_bytes() == b"full-body"
        assert hasher.hexdigest() == hashlib.md5(b"full-body").hexdigest()

    @pytest.mark.parametrize(
        "headers",
        [{}, {"Content-Range": "bytes 0-9/18"}],
        ids=["no-content-range", "wrong-offset"],
    )
    def test_a_rejected_resume_drops_the_partial_so_a_retry_starts_fresh(
        self, tmp_path, headers
    ):
        target = tmp_path / "voice.onnx"
        target.write_bytes(b"already-")
        response = _FakeResponse(status=206, headers=headers, body=b"downloaded")

        with pytest.raises(RuntimeError):
            download_infra.stream_to_file(
                response, str(target), 18, MagicMock(), resume_offset=8
            )

        assert not target.exists()


class TestFollowRedirectsRangeSupport:
    """`follow_redirects` forwards a Range header for resumed downloads and
    accepts 206 Partial Content as a terminal (non-redirect) status (issue #167)."""

    def test_forwards_headers_to_the_underlying_request(self, monkeypatch):
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=206,
                    headers={"Content-Type": "application/octet-stream"},
                    body=b"rest-of-file",
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)

        with download_infra.follow_redirects(
            "https://example.com/voice.onnx",
            "voice.onnx",
            headers={"Range": "bytes=8-"},
        ) as response:
            assert response.read() == b"rest-of-file"

        assert fake_request.yield_calls[0]["headers"] == {"Range": "bytes=8-"}

    def test_accepts_206_as_a_terminal_status(self, monkeypatch):
        fake_request = _FakeMureq(
            stream_responses=[
                _FakeResponse(
                    status=206,
                    headers={"Content-Type": "application/octet-stream"},
                    body=b"rest-of-file",
                ),
            ]
        )
        monkeypatch.setattr(download_infra, "request", fake_request)

        with download_infra.follow_redirects(
            "https://example.com/voice.onnx", "voice.onnx"
        ) as response:
            assert response.status == 206


class TestNormalizeHostingUrl:
    DEFAULT = "https://huggingface.co/default"

    @pytest.mark.parametrize("override", [None, "", "   "])
    def test_returns_the_default_when_no_override_is_set(self, override):
        assert (
            download_infra.normalize_hosting_url(override, self.DEFAULT) == self.DEFAULT
        )

    def test_returns_the_override_when_it_is_https(self):
        assert (
            download_infra.normalize_hosting_url(
                "https://mirror.example/v", self.DEFAULT
            )
            == "https://mirror.example/v"
        )

    def test_strips_surrounding_whitespace_and_trailing_slashes(self):
        assert (
            download_infra.normalize_hosting_url(
                "  https://mirror.example/v//  ", self.DEFAULT
            )
            == "https://mirror.example/v"
        )

    @pytest.mark.parametrize(
        "override",
        [
            "http://mirror.example/v",
            "ftp://mirror.example/v",
            "mirror.example",
            "https:///voices.json",
            "https://:8080/v",
            "https://[bad",
        ],
    )
    def test_rejects_a_non_https_override_and_falls_back_with_a_warning(self, override):
        download_infra.log.warning.reset_mock()

        result = download_infra.normalize_hosting_url(override, self.DEFAULT)

        assert result == self.DEFAULT
        download_infra.log.warning.assert_called_once()


class TestHostingUrl:
    DEFAULT = "https://huggingface.co/default"

    def test_returns_the_default_when_the_setting_is_unset(self, hosting_overrides):
        assert (
            download_infra.hosting_url("piper_list_url", self.DEFAULT) == self.DEFAULT
        )

    def test_returns_the_configured_override(self, hosting_overrides):
        hosting_overrides["piper_list_url"] = "https://mirror.example/voices.json"

        assert (
            download_infra.hosting_url("piper_list_url", self.DEFAULT)
            == "https://mirror.example/voices.json"
        )

    def test_picks_up_a_change_made_after_import(self, hosting_overrides):
        assert download_infra.hosting_url("rt_list_url", self.DEFAULT) == self.DEFAULT

        hosting_overrides["rt_list_url"] = "https://mirror.example/rt.json"

        assert (
            download_infra.hosting_url("rt_list_url", self.DEFAULT)
            == "https://mirror.example/rt.json"
        )
