"""Kokoro-82M download/install: the second ModelCatalog implementation.

Unlike Piper (many independent per-voice files, browsed and downloaded one
at a time), Kokoro is one shared onnx model + one shared vocab + 54 small
per-preset voice-embedding files, installed as a single unit. Presets are
selected afterwards via NVDA's existing multi-speaker "Speaker" setting --
see domain/tts_system.py's DengjenVoice.speaker.

Source: onnx-community/Kokoro-82M-v1.0-ONNX on HuggingFace (Apache-2.0,
mirroring hexgrad/Kokoro-82M). File paths and the voice-embedding byte
layout (510 tokens x 256 dims x 4 bytes = 522240 bytes/file) are verified
against zirekhq/dengjen-tts's crates/dengjen/models/kokoro/src/{config,
voice_style}.rs, which is what actually loads this config.json.
"""

import hashlib
import json
import shutil
import uuid
from pathlib import Path

import addonHandler
from logHandler import log

addonHandler.initTranslation()

from dengjen_neural_voices.const import DENGJEN_KOKORO_VOICES_DIR
from dengjen_neural_voices.domain import voice_metadata

from .download_infra import (
    BaseVoiceDownloader,
    VoiceInstallError,
    follow_redirects,
    hosting_url,
    stream_to_file,
)
from .kokoro_pins import KOKORO_REVISION, KOKORO_SHA256

DEFAULT_KOKORO_DOWNLOAD_PREFIX = (
    "https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX"
    f"/resolve/{KOKORO_REVISION}"
)
KOKORO_MODEL_FILE = (
    "onnx/model.onnx"  # full precision -- quantized variants crash dengjen-tts-grpc.exe
)
KOKORO_LOCAL_MODEL_FILENAME = "model.onnx"  # KOKORO_MODEL_FILE's name once downloaded
KOKORO_VOCAB_FILE = "tokenizer.json"
KOKORO_VOICE_KEY = "kokoro-multilingual"
KOKORO_SAMPLE_RATE = 24000
_STAGING_PREFIX = ".kokoro-install-"
_KOKORO_METADATA = voice_metadata.VoiceMetadata(
    model_type="kokoro",
    name="Kokoro Multilingual",
    language="en",
    description=(
        "Kokoro-82M neural voice, 54 presets across multiple "
        "languages -- pick one via the Speaker setting."
    ),
)

# Verified via the HuggingFace API's model-info siblings listing (54 files
# under voices/, one per preset). First letter = language (a=American
# English, b=British English, e=Spanish, f=French, h=Hindi, i=Italian,
# j=Japanese, p=Brazilian Portuguese, z=Mandarin); second = f/m for gender.
KOKORO_PRESET_NAMES = [
    "af_alloy",
    "af_aoede",
    "af_bella",
    "af_heart",
    "af_jessica",
    "af_kore",
    "af_nicole",
    "af_nova",
    "af_river",
    "af_sarah",
    "af_sky",
    "am_adam",
    "am_echo",
    "am_eric",
    "am_fenrir",
    "am_liam",
    "am_michael",
    "am_onyx",
    "am_puck",
    "am_santa",
    "bf_alice",
    "bf_emma",
    "bf_isabella",
    "bf_lily",
    "bm_daniel",
    "bm_fable",
    "bm_george",
    "bm_lewis",
    "ef_dora",
    "em_alex",
    "em_santa",
    "ff_siwis",
    "hf_alpha",
    "hf_beta",
    "hm_omega",
    "hm_psi",
    "if_sara",
    "im_nicola",
    "jf_alpha",
    "jf_gongitsune",
    "jf_nezumi",
    "jf_tebukuro",
    "jm_kumo",
    "pf_dora",
    "pm_alex",
    "pm_santa",
    "zf_xiaobei",
    "zf_xiaoni",
    "zf_xiaoxiao",
    "zf_xiaoyi",
    "zm_yunjian",
    "zm_yunxi",
    "zm_yunxia",
    "zm_yunyang",
]


def build_kokoro_config(preset_names):
    return {
        "model_type": "kokoro",
        "model_path": KOKORO_LOCAL_MODEL_FILENAME,
        "voices_dir": "voices",
        "vocab_path": KOKORO_VOCAB_FILE,
        "sample_rate": KOKORO_SAMPLE_RATE,
        "voices": list(preset_names),
    }


def _download_to_file(relative_path, target_path):
    """Stream one file to `target_path`, never holding the whole file in memory.

    Delete it and raise RuntimeError when its SHA-256 differs from the pin.
    """
    prefix = hosting_url("kokoro_download_prefix", DEFAULT_KOKORO_DOWNLOAD_PREFIX)
    url = f"{prefix}/{relative_path}"
    target_path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with follow_redirects(url, relative_path, sha256_checked=True) as response:
        total_size = int(response.getheader("Content-Length", 0))
        stream_to_file(
            response, target_path, total_size, lambda _percent: None, hasher=digest
        )
    _reject_unless_pinned(relative_path, target_path, digest.hexdigest())


def _reject_unless_pinned(relative_path, target_path, actual_sha256):
    expected_sha256 = KOKORO_SHA256[relative_path]
    if actual_sha256 == expected_sha256:
        return
    log.error(
        f"SHA-256 mismatch for {relative_path}: "
        f"expected {expected_sha256}, got {actual_sha256}"
    )
    target_path.unlink(missing_ok=True)
    raise RuntimeError(f"SHA-256 mismatch for {relative_path}")


def _stage_voice(staged_dir, result):
    (staged_dir / "voices").mkdir(parents=True)
    shutil.copy(
        result[KOKORO_LOCAL_MODEL_FILENAME], staged_dir / KOKORO_LOCAL_MODEL_FILENAME
    )
    shutil.copy(result[KOKORO_VOCAB_FILE], staged_dir / KOKORO_VOCAB_FILE)
    for name in KOKORO_PRESET_NAMES:
        shutil.copy(result[f"voices/{name}.bin"], staged_dir / "voices" / f"{name}.bin")
    voice_metadata.write(staged_dir, _KOKORO_METADATA)
    (staged_dir / "config.json").write_text(
        json.dumps(build_kokoro_config(KOKORO_PRESET_NAMES)), encoding="utf-8"
    )


def _swap_in(staged_dir, install_dir, backup_dir):
    """Move `staged_dir` to `install_dir`, restoring the previous one on failure.

    A previous voice that cannot be restored stays in `backup_dir`.
    """
    has_previous = install_dir.exists()
    if has_previous:
        install_dir.rename(backup_dir)
    try:
        staged_dir.rename(install_dir)
    except OSError:
        if has_previous:
            backup_dir.rename(install_dir)
        raise


def _discard(path):
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        return
    except OSError:
        log.warning(f"Could not remove {path}", exc_info=True)


def _recover_interrupted_install(install_dir, backup_dir):
    """Restore a stranded backup, then remove what earlier attempts left behind."""
    if backup_dir.exists() and not install_dir.exists():
        backup_dir.rename(install_dir)
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    for leftover in backup_dir.parent.glob(f"{_STAGING_PREFIX}*"):
        _discard(leftover)


def _replace_voice(install_dir, result):
    """Install `result` as `install_dir`.

    The staging and backup folders sit outside the Kokoro voices folder, so voice
    listing never sees them, but on the same filesystem, so each swap is a rename.
    """
    install_dir.parent.mkdir(parents=True, exist_ok=True)
    work_root = install_dir.parent.parent
    backup_dir = work_root / ".kokoro-previous"
    _recover_interrupted_install(install_dir, backup_dir)
    staged_dir = work_root / f"{_STAGING_PREFIX}{uuid.uuid4().hex}"
    try:
        _stage_voice(staged_dir, result)
        _swap_in(staged_dir, install_dir, backup_dir)
    finally:
        _discard(staged_dir)
    _discard(backup_dir)


class KokoroVoiceDownloader(BaseVoiceDownloader):
    """Downloads the shared model + vocab + every preset embedding in one
    install. `voice` is unused by the base class beyond `.key` (used in
    progress/success/failure message formatting)."""

    class _Descriptor:
        key = KOKORO_VOICE_KEY

    def __init__(self, success_callback):
        super().__init__(self._Descriptor(), success_callback)

    def _progress_title(self):
        return _("Downloading Kokoro multilingual voice")

    def _success_message(self):
        return _(
            "Successfully downloaded the Kokoro multilingual voice.\n"
            "To use this voice, you need to restart NVDA.\n"
            "Do you want to restart NVDA now?"
        )

    def _failure_message(self):
        return _(
            "Cannot download the Kokoro voice.\n"
            "Please check your connection and try again."
        )

    def _download_work(self):
        files_to_download = [
            (KOKORO_LOCAL_MODEL_FILENAME, KOKORO_MODEL_FILE),
            (KOKORO_VOCAB_FILE, KOKORO_VOCAB_FILE),
            *(
                (f"voices/{name}.bin", f"voices/{name}.bin")
                for name in KOKORO_PRESET_NAMES
            ),
        ]
        total_files = len(files_to_download)
        download_dir = Path(self.download_dir)
        result = {}
        for files_done, (result_key, relative_path) in enumerate(
            files_to_download, start=1
        ):
            self._report_progress(
                int((files_done - 1) / total_files * 100),
                _("Downloading file: {file}").format(file=relative_path),
            )
            target_path = download_dir / result_key
            _download_to_file(relative_path, target_path)
            result[result_key] = target_path
            self.update_progress(int(files_done / total_files * 100))
        return result

    def _install(self, result):
        install_dir = Path(DENGJEN_KOKORO_VOICES_DIR) / KOKORO_VOICE_KEY
        try:
            _replace_voice(install_dir, result)
        except OSError as exc:
            log.exception("Failed to install the Kokoro voice", exc_info=True)
            raise VoiceInstallError from exc


class KokoroCatalog:
    model_type = "kokoro"

    def is_installed(self) -> bool:
        config_path = Path(DENGJEN_KOKORO_VOICES_DIR) / KOKORO_VOICE_KEY / "config.json"
        return config_path.exists()

    def install(self, success_callback) -> None:
        KokoroVoiceDownloader(success_callback).download()
