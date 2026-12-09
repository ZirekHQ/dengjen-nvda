"""wx-free decisions behind the voice manager UI.

Imports nothing from wx, gui, winsound, miniaudio or synthDriverHandler, so the module
is importable and testable on any platform.
"""

import dataclasses
import operator
from collections.abc import Iterable, Sequence
from typing import Any

DENGJEN_SYNTH_NAME = "dengjen_neural_voices"


def installed_voice_display_name(voice: Any) -> str:
    return f"{voice.name} ({voice.variant})"


def sanitize_model_card(content: str) -> str:
    return content.replace("#", "").replace("*", "")


def voice_id_from_key(voice_key: str) -> str:
    return voice_key.replace("+RT", "")


def is_active_voice(synth_name: str, synth_voice: str, voice_key: str) -> bool:
    """RULE-069: the voice in use, in either variant, cannot be removed."""
    return synth_name == DENGJEN_SYNTH_NAME and synth_voice == voice_id_from_key(
        voice_key
    )


def group_voices_by_language(
    voices: Iterable[Any],
) -> tuple[list[Any], dict[Any, list[Any]]]:
    by_language: dict[Any, list[Any]] = {}
    for voice in voices:
        by_language.setdefault(voice.language, []).append(voice)
    for group in by_language.values():
        group.sort(key=operator.attrgetter("key"))
    languages = sorted(by_language, key=operator.attrgetter("name_english"))
    return languages, by_language


def first_language_index(languages: Sequence[Any], family: str | None) -> int | None:
    return next(
        (i for i, language in enumerate(languages) if language.family == family), None
    )


@dataclasses.dataclass(frozen=True)
class InstalledListState:
    buttons_enabled: bool
    remove_enabled: bool
    is_dengjen_synth: bool


def installed_list_state(voices: Sequence[Any], synth_name: str) -> InstalledListState:
    """RULE-069: Remove needs two voices. The synth test is a substring match, unlike is_active_voice."""
    return InstalledListState(
        buttons_enabled=bool(voices),
        remove_enabled=len(voices) >= 2,
        is_dengjen_synth="dengjen" in synth_name.lower(),
    )


@dataclasses.dataclass(frozen=True)
class DownloadButtonState:
    std_enabled: bool
    rt_enabled: bool
    speaker_enabled: bool
    speakers: tuple[Any, ...]


def download_button_state(voice: Any) -> DownloadButtonState:
    """RULE-064: a variant that is installed cannot be downloaded again."""
    multi_speaker = voice.num_speakers > 1
    return DownloadButtonState(
        std_enabled=not voice.standard_variant_installed,
        rt_enabled=voice.has_rt_variant and not voice.fast_variant_installed,
        speaker_enabled=multi_speaker,
        speakers=tuple(voice.speaker_id_map) if multi_speaker else (),
    )
