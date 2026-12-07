"""Voice catalog: the voice models, the cache and the order the catalog sources are tried in."""

import json
import os
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from logHandler import log

from . import DENGJEN_VOICES_DIR, DengjenGrpcBackend, DengjenTextToSpeechSystem, helpers
from .download_infra import fetch_bytes, hosting_url
from .fs_safety import write_text_atomic
from .piper_sources import (
    PIPER_RT_REPO_URL,
    PIPER_RT_REVISION,
    PIPER_VOICES_REPO_URL,
    PIPER_VOICES_REVISION,
)

DEFAULT_PIPER_LIST_URL = (
    f"{PIPER_VOICES_REPO_URL}/raw/{PIPER_VOICES_REVISION}/voices.json"
)
DEFAULT_PIPER_DOWNLOAD_PREFIX = (
    f"{PIPER_VOICES_REPO_URL}/resolve/{PIPER_VOICES_REVISION}"
)
PIPER_SAMPLES_URL_PREFIX = "https://rhasspy.github.io/piper-samples/samples"
PIPER_VOICES_JSON_LOCAL_CACHE = os.path.join(
    DENGJEN_VOICES_DIR,
    f"piper-voices-{PIPER_VOICES_REVISION[:12]}-{PIPER_RT_REVISION[:12]}.json",
)
BUNDLED_PIPER_VOICES_JSON = os.path.join(helpers.DATA_DIRECTORY, "piper-voices.json")
DEFAULT_RT_LIST_URL = f"{PIPER_RT_REPO_URL}/raw/{PIPER_RT_REVISION}/voices.json"
DEFAULT_RT_DOWNLOAD_PREFIX = f"{PIPER_RT_REPO_URL}/resolve/{PIPER_RT_REVISION}"
MAX_CATALOG_BYTES = 5 * 1024 * 1024


class PiperVoiceQualityLevel(Enum):
    XLow = "x_low"
    Low = "low"
    Medium = "medium"
    High = "high"

    def __str__(self):
        return " ".join(v.title() for v in self.value.split("_"))


class PiperVoiceFileType(Enum):
    Onnx = auto()
    Config = auto()
    ModelCard = auto()


_FILE_TYPE_BY_SUFFIX = {
    "onnx": PiperVoiceFileType.Onnx,
    "json": PiperVoiceFileType.Config,
    "": PiperVoiceFileType.ModelCard,
}


@dataclass
class PiperVoiceFile:
    file_path: str
    size_in_bytes: int
    md5hash: str

    def __post_init__(self):
        self.name = os.path.split(self.file_path)[-1]
        prefix = hosting_url("piper_download_prefix", DEFAULT_PIPER_DOWNLOAD_PREFIX)
        self.download_url = f"{prefix}/{self.file_path}"

    @property
    def type(self):
        suffix = Path(self.file_path).suffix.lstrip(".")
        if suffix not in _FILE_TYPE_BY_SUFFIX:
            raise ValueError(f"Unknown file type: {suffix}")
        return _FILE_TYPE_BY_SUFFIX[suffix]


@dataclass(eq=False)
class PiperVoiceLanguage:
    code: str
    family: str
    region: str
    name_native: str
    name_english: str
    country_english: str

    def __str__(self):
        return self.code.replace("_", "-")

    def __eq__(self, other):
        if isinstance(other, PiperVoiceLanguage):
            return self.code == other.code
        return NotImplemented

    def __hash__(self):
        return hash(self.code)

    @property
    def description(self):
        code = self.code.replace("_", "-")
        if "English" not in self.name_native:
            return f"{self.name_english} ({self.country_english}) , {code}, {self.name_native}"
        return f"{self.name_english} ({self.country_english}), {code}"


def _files_from_dict(files):
    return [
        PiperVoiceFile(
            file_path=path,
            size_in_bytes=info["size_bytes"],
            md5hash=info["md5_digest"],
        )
        for path, info in files.items()
    ]


@dataclass
class PiperVoice:
    key: str
    name: str
    quality: PiperVoiceQualityLevel
    num_speakers: int
    speaker_id_map: dict[str, int]
    language: PiperVoiceLanguage
    files: list[PiperVoiceFile]
    has_rt_variant: bool = False
    standard_variant_installed: bool = False
    fast_variant_installed: bool = False

    @classmethod
    def from_list_of_dicts(cls, voice_data):
        voices = [cls._from_dict(data) for data in voice_data]
        voices.sort(key=lambda v: v.language.family)
        return voices

    @classmethod
    def _from_dict(cls, data):
        return cls(
            key=data["key"],
            name=data["name"],
            quality=PiperVoiceQualityLevel(data["quality"]),
            num_speakers=data["num_speakers"],
            speaker_id_map=data["speaker_id_map"],
            language=PiperVoiceLanguage(
                **{
                    field: data["language"][field]
                    for field in (
                        "code",
                        "family",
                        "region",
                        "name_native",
                        "name_english",
                        "country_english",
                    )
                }
            ),
            files=_files_from_dict(data["files"]),
            has_rt_variant=data["has_rt_variant"],
            standard_variant_installed=data["standard_variant_installed"],
            fast_variant_installed=data["fast_variant_installed"],
        )

    def get_preview_url(self, speaker_idx=0):
        lang_path = f"{self.language.family.lower()}/{self.language.code}"
        quality = self.quality.value.lower()
        return f"{PIPER_SAMPLES_URL_PREFIX}/{lang_path}/{self.name}/{quality}/speaker_{speaker_idx}.mp3"

    def get_rt_variant_download_url(self):
        if not self.has_rt_variant:
            raise ValueError(f"Voice `{self.key}` has no RT variant")
        ___, rt_voice_key = DengjenTextToSpeechSystem.get_voice_variants(self.key)
        prefix = hosting_url("rt_download_prefix", DEFAULT_RT_DOWNLOAD_PREFIX)
        return f"{prefix}/{rt_voice_key}.tar.gz"


def _with_install_state(key, value, installed_keys):
    std_key, rt_key = DengjenTextToSpeechSystem.get_voice_variants(key)
    return {
        **value,
        "standard_variant_installed": std_key in installed_keys,
        "fast_variant_installed": rt_key in installed_keys,
    }


def _is_fully_installed(value):
    standard, fast = (
        value["standard_variant_installed"],
        value["fast_variant_installed"],
    )
    return standard and (fast or not value["has_rt_variant"])


def _select_not_installed_voices(voices):
    installed = DengjenTextToSpeechSystem.load_piper_voices_from_nvda_config_dir(
        DengjenGrpcBackend()
    )
    installed_keys = {voice.key for voice in installed}
    states = (_with_install_state(k, v, installed_keys) for k, v in voices.items())
    return [state for state in states if not _is_fully_installed(state)]


def _read_catalog_file(path=None):
    """Not-installed voices from a catalog file, or None when it is unreadable."""
    path = PIPER_VOICES_JSON_LOCAL_CACHE if path is None else path
    try:
        with open(path, "rb") as file:
            voices = json.load(file)
        return PiperVoice.from_list_of_dicts(_select_not_installed_voices(voices))
    except Exception:
        log.exception("Failed to read the voice catalog file", exc_info=True)
        return None


def _fetch_json(setting, default):
    url = hosting_url(setting, default)
    return json.loads(fetch_bytes(url, max_bytes=MAX_CATALOG_BYTES))


def _require_parsable(voice_list):
    if not voice_list:
        raise ValueError("The voice catalog is empty")
    states = [_with_install_state(k, v, set()) for k, v in voice_list.items()]
    PiperVoice.from_list_of_dicts(states)


def _refresh_voices_cache():
    std_voices = _fetch_json("piper_list_url", DEFAULT_PIPER_LIST_URL)
    rt_voice_names = {
        v["base"] for v in _fetch_json("rt_list_url", DEFAULT_RT_LIST_URL).values()
    }
    voice_list = {
        name: {**data, "has_rt_variant": name in rt_voice_names}
        for name, data in std_voices.items()
    }
    # Before the write, so a malformed catalog keeps the last good cache.
    _require_parsable(voice_list)
    write_text_atomic(
        Path(PIPER_VOICES_JSON_LOCAL_CACHE),
        json.dumps(voice_list, ensure_ascii=False, indent=2),
    )


def get_local_catalog():
    """Not-installed voices from the user cache, else the bundled snapshot; never goes online."""
    for path in (PIPER_VOICES_JSON_LOCAL_CACHE, BUNDLED_PIPER_VOICES_JSON):
        voices = _read_catalog_file(path) if os.path.exists(path) else None
        if voices is not None:
            return voices
    return []


def get_available_voices(force_online=False):
    if not force_online and os.path.exists(PIPER_VOICES_JSON_LOCAL_CACHE):
        cached = _read_catalog_file()
        if cached is not None:
            return cached
    try:
        _refresh_voices_cache()
    except Exception:
        if force_online:
            raise
        bundled = _read_catalog_file(BUNDLED_PIPER_VOICES_JSON)
        if bundled is None:
            raise
        return bundled
    voices = _read_catalog_file()
    if voices is None:
        raise RuntimeError("Failed to read the voice list cache that was just written")
    return voices
