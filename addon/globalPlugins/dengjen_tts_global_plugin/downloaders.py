"""Downloaders for Piper voice files and for fast-variant archives."""

import os
import shutil
from contextlib import contextmanager
from hashlib import md5, sha256
from pathlib import Path

import addonHandler
from logHandler import log

addonHandler.initTranslation()

from dengjen_neural_voices.domain import voice_metadata

from . import DENGJEN_VOICES_DIR
from .archive_install import install_archive
from .catalog import PiperVoice
from .download_infra import (
    BaseVoiceDownloader,
    RangeNotSatisfiableError,
    VoiceInstallError,
    follow_redirects,
    resumable_partial_size,
    stream_to_file,
)
from .fs_safety import (
    merge_into,
    require_contained_path,
    require_voice_key,
    staging_dir,
)
from .rt_pins import RT_ARCHIVE_PINS, RTArchivePin

MAX_VOICE_FILE_BYTES = 2 * 1024**3


@contextmanager
def _resumable_response(url, label, target_file, resume_offset):
    """Yield the response for `url`.

    A non-zero `resume_offset` requests the bytes from that offset on. A 416
    answer deletes `target_file` before the error propagates.
    """
    headers = {"Range": f"bytes={resume_offset}-"} if resume_offset else None
    try:
        with follow_redirects(url, label, headers=headers) as response:
            yield response
    except RangeNotSatisfiableError:
        Path(target_file).unlink(missing_ok=True)
        raise


class PiperVoiceDownloader(BaseVoiceDownloader):
    def __init__(self, voice: PiperVoice, success_callback):
        require_voice_key(voice.key)
        for file in voice.files:
            require_contained_path(file.file_path)
        super().__init__(voice, success_callback)

    def _progress_title(self):
        return _("Downloading voice {voice}").format(voice=self.voice.key)

    def _success_message(self):
        return _(
            "Successfully downloaded voice  {voice}.\n"
            "To use this voice, you need to restart NVDA.\n"
            "Do you want to restart NVDA now?"
        ).format(voice=self.voice.key)

    def _failure_message(self):
        return _(
            "Cannot download voice {voice}.\nPlease check your connection and try again."
        ).format(voice=self.voice.key)

    def _download_work(self):
        return self.download_voice_files()

    def download_voice_files(self):
        results = []
        for file in self.voice.files:
            self._report_progress(
                0, _("Downloading file: {file}").format(file=file.name)
            )
            results.append(
                self._do_download_file(file, self.download_dir, self.update_progress)
            )
        return results

    @classmethod
    def _do_download_file(cls, file, download_dir, progress_callback):
        target_file = os.path.join(download_dir, file.file_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(target_file), exist_ok=True)
        resume_offset = resumable_partial_size(target_file, file.size_in_bytes)
        hasher = md5(usedforsecurity=False)
        with _resumable_response(
            file.download_url, file.file_path, target_file, resume_offset
        ) as response:
            stream_to_file(
                response,
                target_file,
                file.size_in_bytes,
                progress_callback,
                hasher,
                resume_offset=resume_offset,
                max_bytes=min(
                    file.size_in_bytes or MAX_VOICE_FILE_BYTES, MAX_VOICE_FILE_BYTES
                ),
            )
        return (file, target_file, hasher.hexdigest())

    def _install(self, result):
        self._reject_hash_mismatches(result)
        voices_root = Path(DENGJEN_VOICES_DIR)
        with staging_dir(voices_root) as staging:
            self._stage_files(result, staging)
            merge_into(staging, voices_root / self.voice.key)

    @staticmethod
    def _reject_hash_mismatches(result):
        mismatched = [
            (file, target_file)
            for file, target_file, md5hash in result
            if file.md5hash != md5hash
        ]
        if not mismatched:
            return
        log.error(f"File hashes do not match: {[f.name for f, __ in mismatched]}")
        for __, target_file in mismatched:
            Path(target_file).unlink(missing_ok=True)
        raise VoiceInstallError

    def _stage_files(self, result, staging):
        try:
            for file, src, __ in result:
                shutil.copy(src, staging / file.name)
        except OSError:
            log.exception("Failed to copy voice file", exc_info=True)
            raise VoiceInstallError
        try:
            voice_metadata.write(
                staging,
                voice_metadata.VoiceMetadata(
                    model_type="piper",
                    name=self.voice.name,
                    language=self.voice.language.code,
                ),
            )
        except OSError:
            log.exception("Failed to write voice.json sidecar", exc_info=True)


def _pin_for(archive_name) -> RTArchivePin:
    pin = RT_ARCHIVE_PINS.get(archive_name)
    if pin is None:
        raise RuntimeError(f"No pin for archive {archive_name}")
    return pin


class PiperRTVoiceDownloader(BaseVoiceDownloader):
    def __init__(self, voice: PiperVoice, success_callback):
        require_voice_key(voice.key)
        self.rt_download_url = voice.get_rt_variant_download_url()
        super().__init__(voice, success_callback)

    def _progress_title(self):
        return _("Downloading fast variant of the voice {voice}").format(
            voice=self.voice.key
        )

    def _success_message(self):
        return _(
            "Successfully downloaded fast variant of the voice  {voice}.\n"
            "To use this voice, you need to restart NVDA.\n"
            "Do you want to restart NVDA now?"
        ).format(voice=self.voice.key)

    def _failure_message(self):
        return _(
            "Cannot download fast variant of the voice {voice}.\nPlease check your connection and try again."
        ).format(voice=self.voice.key)

    def _download_work(self):
        return self.download_voice_archive()

    def download_voice_archive(self):
        voice_name = self.rt_download_url.split("/")[-1].strip()
        self._report_progress(0, _("Downloading file: {file}").format(file=voice_name))
        return self._do_download_archive(
            self.rt_download_url, voice_name, self.download_dir, self.update_progress
        )

    @classmethod
    def _do_download_archive(
        cls, download_url, voice_name, download_dir, progress_callback
    ):
        pin = _pin_for(voice_name)
        target_file = os.path.join(download_dir, voice_name)
        resume_offset = resumable_partial_size(target_file, pin.size)
        hasher = sha256()
        with _resumable_response(
            download_url, voice_name, target_file, resume_offset
        ) as response:
            stream_to_file(
                response,
                target_file,
                pin.size,
                progress_callback,
                hasher,
                resume_offset=resume_offset,
                max_bytes=pin.size,
            )
        return target_file, hasher.hexdigest()

    def _install(self, result):
        target_file, digest = result
        if digest != _pin_for(os.path.basename(target_file)).sha256:
            log.error("Downloaded archive does not match its pinned SHA-256")
            Path(target_file).unlink(missing_ok=True)
            raise VoiceInstallError
        try:
            install_archive(target_file, DENGJEN_VOICES_DIR)
        except Exception:
            log.exception("Failed to extract voice archive", exc_info=True)
            Path(target_file).unlink(missing_ok=True)
            raise VoiceInstallError
