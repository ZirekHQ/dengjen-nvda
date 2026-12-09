"""Kokoro-82M download and install: the second ModelCatalog implementation.

Kokoro is one shared onnx model, one shared vocab and 54 small voice-embedding
files, installed as a single voice. Presets are picked afterwards with NVDA's
multi-speaker "Speaker" setting (see DengjenVoice.speaker in domain/tts_system.py).

Source: onnx-community/Kokoro-82M-v1.0-ONNX on HuggingFace (Apache-2.0, mirroring
hexgrad/Kokoro-82M). The config schema matches what zirekhq/dengjen-tts loads in
crates/dengjen/models/kokoro/src/config.rs.
"""

import hashlib
from collections.abc import Callable, Iterable, Mapping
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
from .kokoro_install import VoiceContents, replace_voice
from .kokoro_pins import KOKORO_REVISION, KOKORO_SHA256, KOKORO_SIZE

DEFAULT_KOKORO_DOWNLOAD_PREFIX = (
    "https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX"
    f"/resolve/{KOKORO_REVISION}"
)
# Full precision: the quantized variants crash dengjen-tts-grpc.exe.
KOKORO_MODEL_FILE = "onnx/model.onnx"
KOKORO_LOCAL_MODEL_FILENAME = "model.onnx"
KOKORO_VOCAB_FILE = "tokenizer.json"
KOKORO_VOICE_KEY = "kokoro-multilingual"
KOKORO_SAMPLE_RATE = 24000
_KOKORO_METADATA = voice_metadata.VoiceMetadata(
    model_type="kokoro",
    name="Kokoro Multilingual",
    language="en",
    description=(
        "Kokoro-82M neural voice, 54 presets across multiple "
        "languages -- pick one via the Speaker setting."
    ),
)

# First letter = language (a=American English, b=British English, e=Spanish,
# f=French, h=Hindi, i=Italian, j=Japanese, p=Brazilian Portuguese, z=Mandarin);
# second = f/m for gender.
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

# (name inside the voice folder, path in the repository), in download order.
_VOICE_FILES = (
    (KOKORO_LOCAL_MODEL_FILENAME, KOKORO_MODEL_FILE),
    (KOKORO_VOCAB_FILE, KOKORO_VOCAB_FILE),
    *((f"voices/{n}.bin", f"voices/{n}.bin") for n in KOKORO_PRESET_NAMES),
)


def build_kokoro_config(preset_names: Iterable[str]) -> dict[str, object]:
    return {
        "model_type": "kokoro",
        "model_path": KOKORO_LOCAL_MODEL_FILENAME,
        "voices_dir": "voices",
        "vocab_path": KOKORO_VOCAB_FILE,
        "sample_rate": KOKORO_SAMPLE_RATE,
        "voices": list(preset_names),
    }


def _download_to_file(relative_path: str, target_path: Path) -> None:
    """Stream one pinned file to `target_path` (RULE-065, SEC-010).

    Raise RuntimeError and delete the file when it grows past its pinned size or
    its SHA-256 differs from the pin.
    """
    prefix = hosting_url("kokoro_download_prefix", DEFAULT_KOKORO_DOWNLOAD_PREFIX)
    url = f"{prefix}/{relative_path}"
    target_path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with follow_redirects(url, relative_path, sha256_checked=True) as response:
        stream_to_file(
            response,
            target_path,
            int(response.getheader("Content-Length", 0)),
            lambda _percent: None,
            hasher=digest,
            max_bytes=KOKORO_SIZE[relative_path],
        )
    _reject_unless_pinned(relative_path, target_path, digest.hexdigest())


def _reject_unless_pinned(
    relative_path: str, target_path: Path, actual_sha256: str
) -> None:
    expected_sha256 = KOKORO_SHA256[relative_path]
    if actual_sha256 == expected_sha256:
        return
    log.error(
        f"SHA-256 mismatch for {relative_path}: "
        f"expected {expected_sha256}, got {actual_sha256}"
    )
    target_path.unlink(missing_ok=True)
    raise RuntimeError(f"SHA-256 mismatch for {relative_path}")


def _install_dir() -> Path:
    return Path(DENGJEN_KOKORO_VOICES_DIR) / KOKORO_VOICE_KEY


class KokoroVoiceDownloader(BaseVoiceDownloader):
    """Download and install the model, vocab and every preset as one voice (RULE-055)."""

    class _Descriptor:
        key = KOKORO_VOICE_KEY

    def __init__(self, success_callback: Callable[[], None]):
        super().__init__(self._Descriptor(), success_callback)

    def _progress_title(self) -> str:
        return _("Downloading Kokoro multilingual voice")

    def _success_message(self) -> str:
        return _(
            "Successfully downloaded the Kokoro multilingual voice.\n"
            "To use this voice, you need to restart NVDA.\n"
            "Do you want to restart NVDA now?"
        )

    def _failure_message(self) -> str:
        return _(
            "Cannot download the Kokoro voice.\n"
            "Please check your connection and try again."
        )

    def _download_work(self) -> dict[str, Path]:
        total = len(_VOICE_FILES)
        download_dir = Path(self.download_dir)
        result = {}
        for done, (name, relative_path) in enumerate(_VOICE_FILES):
            self._report_progress(
                int(done / total * 100),
                _("Downloading file: {file}").format(file=relative_path),
            )
            result[name] = download_dir / name
            _download_to_file(relative_path, result[name])
            self.update_progress(int((done + 1) / total * 100))
        return result

    def _install(self, result: Mapping[str, Path]) -> None:
        contents = VoiceContents(
            sources=result,
            file_names=tuple(name for name, _remote in _VOICE_FILES),
            metadata=_KOKORO_METADATA,
            config=build_kokoro_config(KOKORO_PRESET_NAMES),
        )
        try:
            replace_voice(_install_dir(), contents)
        except OSError as exc:
            log.exception("Failed to install the Kokoro voice", exc_info=True)
            raise VoiceInstallError from exc


class KokoroCatalog:
    model_type = "kokoro"

    def is_installed(self) -> bool:
        return (_install_dir() / "config.json").exists()

    def install(self, success_callback: Callable[[], None]) -> None:
        KokoroVoiceDownloader(success_callback).download()
