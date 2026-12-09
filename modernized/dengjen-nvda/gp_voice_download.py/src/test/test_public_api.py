"""Names that voice_manager.py, piper_plus_download.py and __init__.py import, plus the legacy public constants."""

import pytest

CALLER_NAMES = [
    "PiperVoice",
    "PiperVoiceFile",
    "PiperVoiceFileType",
    "PiperVoiceLanguage",
    "PiperVoiceQualityLevel",
    "PiperVoiceDownloader",
    "PiperRTVoiceDownloader",
    "install_voice_from_tar_archive",
    "get_available_voices",
    "get_local_catalog",
]


@pytest.mark.parametrize("name", CALLER_NAMES)
def test_rule059_caller_facing_name_is_exposed(vd, name):
    assert hasattr(vd.mod, name)


def test_rule063_public_constants_keep_legacy_values(vd):
    mod, src = vd.mod, vd.sources
    assert (
        mod.DEFAULT_PIPER_LIST_URL
        == f"{src.PIPER_VOICES_REPO_URL}/raw/{src.PIPER_VOICES_REVISION}/voices.json"
    )
    assert (
        mod.DEFAULT_PIPER_DOWNLOAD_PREFIX
        == f"{src.PIPER_VOICES_REPO_URL}/resolve/{src.PIPER_VOICES_REVISION}"
    )
    assert (
        mod.DEFAULT_RT_LIST_URL
        == f"{src.PIPER_RT_REPO_URL}/raw/{src.PIPER_RT_REVISION}/voices.json"
    )
    assert (
        mod.DEFAULT_RT_DOWNLOAD_PREFIX
        == f"{src.PIPER_RT_REPO_URL}/resolve/{src.PIPER_RT_REVISION}"
    )
    assert (
        mod.PIPER_SAMPLES_URL_PREFIX
        == "https://rhasspy.github.io/piper-samples/samples"
    )
    assert mod.PIPER_VOICES_JSON_LOCAL_CACHE == str(vd.cache_path)
    assert mod.BUNDLED_PIPER_VOICES_JSON == str(vd.bundled_path)


def test_rule061_melotts_constants_keep_legacy_values(vd):
    assert vd.mod.MELOTTS_MODEL_TYPE == "melotts"
    assert vd.mod.PINYIN_UNSUPPORTED_MESSAGE == (
        "This MeloTTS voice needs the pinyin phonemizer (Chinese), which the "
        "bundled dengjen-tts engine does not include."
    )
