"""Voice acquisition facade: the names the rest of the global plugin imports."""

from .archive_install import (
    DEFAULT_MAX_ARCHIVE_MEMBERS,
    DEFAULT_MAX_ARCHIVE_TOTAL_BYTES,
    MELOTTS_MODEL_TYPE,
    PINYIN_UNSUPPORTED_MESSAGE,
    ArchiveLimitError,
    ArchiveLimits,
    ReplaceDeclinedError,
    install_archive,
)
from .catalog import (
    BUNDLED_PIPER_VOICES_JSON,
    DEFAULT_PIPER_DOWNLOAD_PREFIX,
    DEFAULT_PIPER_LIST_URL,
    DEFAULT_RT_DOWNLOAD_PREFIX,
    DEFAULT_RT_LIST_URL,
    PIPER_SAMPLES_URL_PREFIX,
    PIPER_VOICES_JSON_LOCAL_CACHE,
    PiperVoice,
    PiperVoiceFile,
    PiperVoiceFileType,
    PiperVoiceLanguage,
    PiperVoiceQualityLevel,
    get_available_voices,
    get_local_catalog,
)
from .downloaders import PiperRTVoiceDownloader, PiperVoiceDownloader

__all__ = [
    "BUNDLED_PIPER_VOICES_JSON",
    "DEFAULT_PIPER_DOWNLOAD_PREFIX",
    "DEFAULT_PIPER_LIST_URL",
    "DEFAULT_RT_DOWNLOAD_PREFIX",
    "DEFAULT_RT_LIST_URL",
    "MAX_ARCHIVE_MEMBERS",
    "MAX_ARCHIVE_TOTAL_BYTES",
    "MELOTTS_MODEL_TYPE",
    "PINYIN_UNSUPPORTED_MESSAGE",
    "PIPER_SAMPLES_URL_PREFIX",
    "PIPER_VOICES_JSON_LOCAL_CACHE",
    "ArchiveLimitError",
    "PiperRTVoiceDownloader",
    "PiperVoice",
    "PiperVoiceDownloader",
    "PiperVoiceFile",
    "PiperVoiceFileType",
    "PiperVoiceLanguage",
    "PiperVoiceQualityLevel",
    "ReplaceDeclinedError",
    "get_available_voices",
    "get_local_catalog",
    "install_voice_from_tar_archive",
]

MAX_ARCHIVE_MEMBERS = DEFAULT_MAX_ARCHIVE_MEMBERS
MAX_ARCHIVE_TOTAL_BYTES = DEFAULT_MAX_ARCHIVE_TOTAL_BYTES


def install_voice_from_tar_archive(tar_path, voices_dir, *, confirm_replace=None):
    """Install a voice archive and return its key.

    Replacing an installed MeloTTS voice needs `confirm_replace(voice_key)` to return True;
    without it the install raises `ReplaceDeclinedError`.
    """
    limits = ArchiveLimits(MAX_ARCHIVE_MEMBERS, MAX_ARCHIVE_TOTAL_BYTES)
    return install_archive(tar_path, voices_dir, confirm_replace, limits)
