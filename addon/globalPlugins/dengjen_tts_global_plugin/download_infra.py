"""Backend-agnostic voice-download machinery: mirror validation, TLS trust-store-gap
fallback, redirect following, resumable disk streaming, and the shared
download/install/progress-dialog workflow of the voice downloaders.

Only `BaseVoiceDownloader` touches wx, gui and core.
"""

import math
import os
import re
import shutil
import ssl
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from functools import lru_cache, partial
from http.client import HTTPException
from pathlib import Path

import addonHandler
import core
import gui
import wx
from logHandler import log

addonHandler.initTranslation()

from dengjen_neural_voices._config import DengjenConfig

from . import DENGJEN_VOICES_DIR, helpers

with helpers.import_bundled_library():
    import mureq as request


THREAD_POOL_EXECUTOR = ThreadPoolExecutor()
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
REDIRECT_LIMIT = 5
DOWNLOAD_CHUNK_SIZE = 4096
FOREGROUND_HANDOFF_DELAY_MS = 200
CACERT_PATH = os.path.join(helpers.LIB_DIRECTORY, "cacert.pem")
_CONTENT_RANGE = re.compile(r"bytes (\d+)-\d+/(?:\d+|\*)")


def _is_https_url_with_host(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme.lower() == "https" and bool(parsed.hostname)


def normalize_hosting_url(override, default):
    """Return the override without surrounding whitespace and trailing slashes.

    Returns `default` when the override is blank, or is not an https URL with a
    host (a warning is logged in that case).
    """
    candidate = (override or "").strip().rstrip("/")
    if not candidate:
        return default
    if not _is_https_url_with_host(candidate):
        log.warning(
            f"Ignoring hosting override that is not an https URL: {candidate!r}"
        )
        return default
    return candidate


def hosting_url(setting, default):
    return normalize_hosting_url(DengjenConfig["hosting"].get(setting), default)


@lru_cache(maxsize=1)
def _fallback_ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=CACERT_PATH)


def _is_os_trust_store_gap(exc: BaseException) -> bool:
    """mureq raises HTTPException chained from the underlying SSL error."""
    return isinstance(exc.__cause__, ssl.SSLCertVerificationError)


def _log_fallback() -> None:
    log.debug(
        "OS trust store missing a root CA; retrying with the vendored CA bundle",
        exc_info=True,
    )


def _enter_response(stack, method, url, headers, kwargs):
    try:
        opened = request.yield_response(method, url, headers=headers, **kwargs)
        return stack.enter_context(opened)
    except HTTPException as exc:
        if not _is_os_trust_store_gap(exc):
            raise
        _log_fallback()
        retry = request.yield_response(
            method, url, headers=headers, ssl_context=_fallback_ssl_context(), **kwargs
        )
        return stack.enter_context(retry)


@contextmanager
def _yield_response_with_cert_fallback(method, url, headers=None, **kwargs):
    with ExitStack() as stack:
        response = _enter_response(stack, method, url, headers, kwargs)
        # mureq closes only the connection; on `Connection: close` the response owns the socket.
        stack.callback(response.close)
        yield response


def _read_bounded(response, max_bytes):
    body = response.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise RuntimeError(f"Download is larger than the {max_bytes}-byte limit")
    # A sized read does not raise on a cut-off body; `length` is what is still due.
    if response.length:
        raise RuntimeError("Download is incomplete")
    return body


def fetch_bytes(url, *, max_bytes):
    """GET `url` into memory, without following redirects.

    Raises mureq.HTTPErrorStatus on a 4xx or 5xx status, and RuntimeError when
    the body is larger than `max_bytes` or shorter than its declared length.
    """
    with _yield_response_with_cert_fallback("GET", url) as response:
        if 400 <= response.status < 600:
            raise request.HTTPErrorStatus(response.status)
        return _read_bounded(response, max_bytes)


def _redirect_target(url: str, response, label: str, sha256_checked: bool) -> str:
    location = response.getheader("Location")
    if not location:
        raise ValueError("Redirect without Location header.")
    target = urllib.parse.urljoin(url, location)
    if sha256_checked or urllib.parse.urlparse(target).scheme == "https":
        return target
    raise RuntimeError(f"Redirect while downloading {label} is not HTTPS")


class RangeNotSatisfiableError(RuntimeError):
    """The server answered 416: it cannot serve the requested byte range."""


def _require_downloadable(response, label: str) -> None:
    if response.status not in (200, 206):
        error = RangeNotSatisfiableError if response.status == 416 else RuntimeError
        raise error(f"Download failed for {label} (status {response.status})")
    content_type = response.getheader("Content-Type", "").lower()
    if "text/html" in content_type or "xml" in content_type:
        raise RuntimeError(
            f"Wrong content-type while downloading {label}: {content_type}"
        )


@contextmanager
def follow_redirects(url, label, headers=None, *, sha256_checked=False):
    """Yield the final response for `url`.

    A redirect that is not HTTPS raises RuntimeError unless `sha256_checked` is
    true. Pass it only when the caller rejects a file whose SHA-256 differs from
    its pin.
    """
    for _redirect in range(REDIRECT_LIMIT):
        with _yield_response_with_cert_fallback(
            "GET", url, headers=headers
        ) as response:
            if response.status in REDIRECT_STATUSES:
                url = _redirect_target(url, response, label, sha256_checked)
                continue
            _require_downloadable(response, label)
            yield response
            return
    raise RuntimeError(f"Too many redirects while downloading {label}")


def resumable_partial_size(target_file, expected_size):
    """Bytes of `target_file` already on disk that a Range request can resume from.

    Returns 0 (start fresh) when nothing exists yet, or when a known
    `expected_size` shows the leftover is stale or already complete.
    """
    if not os.path.exists(target_file):
        return 0
    existing_size = os.path.getsize(target_file)
    if expected_size and existing_size >= expected_size:
        return 0
    return existing_size


def _require_resume_offset(response, resume_offset: int) -> None:
    match = _CONTENT_RANGE.fullmatch(response.getheader("Content-Range", "") or "")
    if match is None:
        raise RuntimeError("Resumed download has no usable Content-Range header")
    if int(match.group(1)) != resume_offset:
        raise RuntimeError(
            f"Server resumed at byte {match.group(1)}, expected {resume_offset}"
        )


def _hash_file(path, hasher) -> None:
    with open(path, "rb") as existing:
        for chunk in iter(partial(existing.read, DOWNLOAD_CHUNK_SIZE), b""):
            hasher.update(chunk)


def _copy_body(
    response, out, start, total_size, progress_callback, hasher, max_bytes
) -> bool:
    """Write the body to `out`. Returns True, stopping early, when it passes `max_bytes`."""
    downloaded = start
    for chunk in iter(partial(response.read, DOWNLOAD_CHUNK_SIZE), b""):
        downloaded += len(chunk)
        if max_bytes is not None and downloaded > max_bytes:
            return True
        out.write(chunk)
        if hasher is not None:
            hasher.update(chunk)
        if total_size > 0:
            progress_callback(math.floor((downloaded / total_size) * 100))
    return False


def stream_to_file(
    response,
    target_file,
    total_size,
    progress_callback,
    hasher=None,
    resume_offset=0,
    *,
    max_bytes=None,
):
    """Stream `response` into `target_file`, resuming a prior partial download.

    A resume is honored only when the server answers 206 starting at
    `resume_offset`; a 206 that answers a resume request any other way deletes
    the partial file and raises RuntimeError, so the next attempt starts over.
    A 200 despite a Range request carries the whole body, so the partial bytes
    are discarded. `max_bytes` caps the file size, resumed bytes included: a
    larger body deletes the file and raises RuntimeError.
    """
    is_resuming = resume_offset > 0 and response.status == 206
    if is_resuming:
        try:
            _require_resume_offset(response, resume_offset)
        except RuntimeError:
            Path(target_file).unlink(missing_ok=True)
            raise
        if hasher is not None:
            _hash_file(target_file, hasher)
    with open(target_file, "ab" if is_resuming else "wb") as out:
        exceeded = _copy_body(
            response,
            out,
            resume_offset if is_resuming else 0,
            total_size,
            progress_callback,
            hasher,
            max_bytes,
        )
    if exceeded:
        Path(target_file).unlink(missing_ok=True)
        raise RuntimeError(f"Download is larger than the {max_bytes}-byte limit")


class VoiceInstallError(Exception):
    """Raised by a downloader's `_install` hook to signal a failed install."""


_running_downloads = {}


class BaseVoiceDownloader:
    def __init__(self, voice, success_callback):
        self.voice = voice
        self.success_callback = success_callback
        self.download_dir = os.path.join(DENGJEN_VOICES_DIR, ".downloads", voice.key)
        os.makedirs(self.download_dir, exist_ok=True)
        self.progress_dialog = None

    def update_progress(self, progress):
        self._report_progress(
            progress,
            _("Downloaded: {progress}%").format(progress=progress),
        )

    def _report_progress(self, percent, message):
        thread_unsafe_update = self.progress_dialog.Update
        wx.CallAfter(thread_unsafe_update, percent, message)

    def download(self):
        """Start the download, unless one is already running in `download_dir`."""
        if self.download_dir in _running_downloads:
            self._on_already_running()
            return
        self.progress_dialog = wx.ProgressDialog(
            title=self._progress_title(),
            message=_("Retrieving download information..."),
            parent=gui.mainFrame,
        )
        self.progress_dialog.CenterOnScreen()
        self._submit_download()

    def _submit_download(self):
        _running_downloads[self.download_dir] = self
        try:
            future = THREAD_POOL_EXECUTOR.submit(self._download_work)
        except RuntimeError:
            _running_downloads.pop(self.download_dir, None)
            self.progress_dialog.Destroy()
            raise
        future.add_done_callback(
            partial(self._done_callback_wrapper, self.done_callback)
        )

    def _on_already_running(self):
        """Called instead of starting when `download_dir` is busy.

        `done_callback` never runs for a refused attempt, so an override that
        owns a completion hook must call it here.
        """
        _running_downloads[self.download_dir].progress_dialog.Raise()
        gui.messageBox(
            _("This download is already running."),
            _("Download in progress"),
            style=wx.ICON_INFORMATION,
            parent=gui.mainFrame,
        )

    def done_callback(self, result):
        download_failed = isinstance(result, Exception)
        install_error = (
            None if download_failed else self._try_install_on_worker_thread(result)
        )
        has_error = download_failed or install_error is not None
        wx.CallAfter(self._on_download_complete, has_error, install_error, result)

    def _try_install_on_worker_thread(self, result):
        self._report_progress(0, _("Installing voice"))
        try:
            self._install(result)
        except Exception as exc:
            return exc
        return None

    def _on_download_complete(self, has_error, install_error, result):
        _running_downloads.pop(self.download_dir, None)
        self.progress_dialog.Hide()
        self.progress_dialog.Destroy()
        del self.progress_dialog
        if has_error:
            self._report_failure(install_error if install_error is not None else result)
        else:
            self._report_success()

    def _report_success(self):
        self._discard_resumable_files()
        self.success_callback()
        retval = gui.messageBox(
            self._success_message(),
            _("Voice downloaded"),
            wx.YES_NO | wx.ICON_WARNING,
            parent=gui.mainFrame,
        )
        if retval == wx.YES:
            wx.CallLater(FOREGROUND_HANDOFF_DELAY_MS, core.restart)

    def _discard_resumable_files(self):
        shutil.rmtree(self.download_dir, ignore_errors=True)

    def _report_failure(self, error):
        gui.messageBox(
            self._failure_message(),
            _("Download failed"),
            style=wx.ICON_ERROR,
            parent=gui.mainFrame,
        )
        log.error(f"Failed to download voice.\nException: {error}", exc_info=error)

    @staticmethod
    def _done_callback_wrapper(done_callback, future):
        if done_callback is None:
            return
        try:
            result = future.result()
        except Exception as exc:
            done_callback(exc)
        else:
            done_callback(result)

    def _download_work(self):
        raise NotImplementedError

    def _install(self, result):
        raise NotImplementedError

    def _progress_title(self):
        raise NotImplementedError

    def _success_message(self):
        raise NotImplementedError

    def _failure_message(self):
        raise NotImplementedError
