"""Voice, variant and speaker selection for the NVDA synth driver.

A switch returns at once and the new voice loads in the background. A failed
load restores the voice that was active before the switch.
"""

from collections import OrderedDict
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from functools import partial

import addonHandler
import languageHandler
import ui
from logHandler import log
from synthDriverHandler import VoiceInfo

from ..._config import DengjenConfig
from ...domain.phrase_cache import phrase_cache
from ...domain.tts_system import (
    DengjenTextToSpeechSystem,
    SpeakerNotFoundError,
    VoiceNotFoundError,
)
from ...ports.tts_backend import BackendError

addonHandler.initTranslation()


@dataclass(frozen=True)
class SwitchHooks:
    """Driver callbacks a voice switch runs as the new voice loads."""

    watch_load: Callable
    on_voice_ready: Callable
    on_load_failed: Callable
    refresh_gui: Callable
    reapply_scale: Callable
    forget_cached_choices: Callable


def voice_id(voice_key):
    """Return the variant-independent id of `voice_key`."""
    return DengjenTextToSpeechSystem.get_voice_variants(voice_key)[0]


def _display_name(voice):
    lang = languageHandler.normalizeLanguage(voice.language).replace("_", "-")
    quality = voice.properties.get("quality")
    if quality:
        return f"{voice.name} ({lang}) - {quality}"
    return f"{voice.name} ({lang})"


def valid_voices(voices):
    """Return NVDA voice entries for `voices`, keyed by variant-independent id."""
    entries = OrderedDict()
    for voice in voices:
        key = voice_id(voice.key)
        entries[key] = VoiceInfo(key, _display_name(voice), voice.language)
    return entries


class VoiceSwitch:
    """The selected voice, variant and speaker, and switches between voices."""

    def __init__(self, tts, available_voices, hooks):
        self._tts = tts
        self._available_voices = available_voices
        self._hooks = hooks
        self._voice_map = {}
        self._standard_voice_map = {}
        self._speaker_cache = (None, None)
        self.origin = None
        self.selected = None
        self._pending_variants = {}

    def install(self, voices):
        """Index the installed `voices` by key and by standard-variant key."""
        self._voice_map = {v.key: v for v in voices}
        self._standard_voice_map = {v.standard_variant_key: v for v in voices}

    @property
    def in_progress(self):
        """True while a switched-to voice is still loading."""
        return self.origin is not None

    def _current_voice_key(self):
        options = getattr(self._tts(), "speech_options", None)
        return getattr(getattr(options, "voice", None), "key", None)

    @property
    def current_speaker(self):
        """The speaker chosen for the current voice, or None when none is chosen."""
        key, speaker = self._speaker_cache
        return speaker if key == self._current_voice_key() else None

    @current_speaker.setter
    def current_speaker(self, speaker):
        self._speaker_cache = (self._current_voice_key(), speaker)

    def current_voice_id(self):
        """Return the variant-independent id of the current voice."""
        return voice_id(self._tts().voice)

    def set_voice(self, value):
        """Start a switch to voice id `value`, or to the first voice if it is unknown."""
        if value not in self._available_voices():
            value = next(iter(self._available_voices()))
        try:
            self._begin_switch(value, self._target_voice_key(value))
        except VoiceNotFoundError:
            log.exception(f"Failed to load voice `{value}`")
            self._announce_switch_failure(value)

    def _begin_switch(self, value, voice_key, variant=None):
        tts = self._tts()
        origin = self.origin or (tts.voice, self.selected)
        tts.voice = voice_key
        self.origin = origin
        self.selected = value
        if variant is not None:
            self._pending_variants[value] = variant
        self._hooks.forget_cached_choices()
        finish = partial(self._finish_switch, value)
        if variant is not None:
            finish = partial(self._finish_switch, value, variant)
        self._hooks.watch_load(
            tts.speech_options.voice,
            finish,
            partial(self._revert_switch, value, origin),
        )

    def _target_voice_key(self, value):
        standard = self._standard_voice_map[value]
        saved = (
            DengjenConfig[value].get("variant", "standard")
            if value in DengjenConfig
            else "standard"
        )
        variant = self._pending_variants.get(value, saved)
        if variant.lower() == "fast" and standard.fast_variant_key in self._voice_map:
            return standard.fast_variant_key
        return standard.key

    def _announce_switch_failure(self, value):
        ui.message(
            _("Failed to load voice {voice}. Keeping the previous voice.").format(
                voice=self._available_voices()[value].displayName
            )
        )

    def _finish_switch(self, value, variant=None):
        self.origin = None
        pending = self._pending_variants.pop(value, None)
        self._hooks.forget_cached_choices()
        phrase_cache.clear()
        self._settle_variant(value, variant if variant is not None else pending)
        self._apply_voice_speaker(value)
        self._hooks.refresh_gui()
        self._hooks.on_voice_ready()

    def _settle_variant(self, value, loaded_variant):
        if loaded_variant is not None:
            DengjenConfig.setdefault(value, {})["variant"] = loaded_variant
        elif value in DengjenConfig:
            self.set_variant(DengjenConfig[value].get("variant", self.variant()))
        else:
            self.set_variant(self._standard_voice_map[value].variant)

    def _apply_voice_speaker(self, value):
        speaker = (
            DengjenConfig[value].get("speaker") if value in DengjenConfig else None
        )
        if speaker is not None:
            self.set_speaker(speaker)
        else:
            self.current_speaker = self._tts().speech_options.voice.default_speaker

    def _revert_switch(self, value, previous, error):
        previous_key, previous_value = previous
        self.origin = None
        self._pending_variants.pop(value, None)
        log.exception(f"Failed to load voice `{value}`", exc_info=error)
        tts = self._tts()
        with suppress(VoiceNotFoundError):
            tts.voice = previous_key
        self.selected = previous_value or self.current_voice_id()
        self._hooks.forget_cached_choices()
        if previous_value is not None:
            self._announce_switch_failure(value)
        self._hooks.watch_load(
            tts.speech_options.voice,
            self._hooks.on_voice_ready,
            self._hooks.on_load_failed,
        )

    def variant(self):
        return self._tts().speech_options.voice.variant

    def _variant_key(self, variant):
        voice = self._tts().speech_options.voice
        if variant == "standard":
            return voice.standard_variant_key
        if variant == "fast":
            return voice.fast_variant_key
        log.info(f"Unknown voice variant: {variant}")
        return None

    def set_variant(self, value):
        """Switch to installed variant `value`.

        Another voice's variant is saved once it has loaded. The current
        voice's variant is saved at once.
        """
        voice_key = self._variant_key(value.lower())
        if voice_key not in self._voice_map:
            return
        if voice_key != self._tts().voice:
            self._begin_switch(self.current_voice_id(), voice_key, value)
            return
        if self.in_progress:
            return
        DengjenConfig.setdefault(self.current_voice_id(), {})["variant"] = value
        self._hooks.reapply_scale()

    def available_variants(self):
        """Return the installed variants of the selected voice."""
        std_key, fast_key = DengjenTextToSpeechSystem.get_voice_variants(self.selected)
        language = self._tts().language
        variants = OrderedDict()
        if std_key in self._voice_map:
            variants["standard"] = VoiceInfo("standard", "Standard", language)
        if fast_key != std_key and fast_key in self._voice_map:
            variants["fast"] = VoiceInfo("fast", "Fast", language)
        return variants

    def speaker(self):
        """Return the current speaker, or None while the voice is not loaded.

        The first read from a loaded voice is remembered.
        """
        if self.current_speaker is not None:
            return self.current_speaker
        tts = self._tts()
        if not tts.speech_options.voice.is_loaded:
            return None
        speaker = tts.speaker
        self.current_speaker = speaker
        return speaker

    def _save_speaker(self, speaker):
        self.current_speaker = speaker
        DengjenConfig.setdefault(self.current_voice_id(), {})["speaker"] = speaker

    def set_speaker(self, value):
        """Apply and save speaker `value`.

        A voice that is not loaded, or an engine that is unreachable, saves
        `value` without applying it. An unknown speaker saves the engine's
        speaker instead.
        """
        tts = self._tts()
        if not tts.speech_options.voice.is_loaded:
            self._save_speaker(value)
            return
        try:
            tts.speaker = value
            self._save_speaker(value)
        except SpeakerNotFoundError:
            self._save_speaker(tts.speaker)
        except BackendError:
            log.exception(
                "Could not apply the speaker: the speech engine is unreachable"
            )
            self._save_speaker(value)
        phrase_cache.clear()

    def available_speakers(self):
        """Return the loaded voice's speakers, or none while it loads."""
        tts = self._tts()
        if not tts.speech_options.voice.is_loaded:
            return {}
        return {spk: VoiceInfo(spk, spk, None) for spk in tts.get_speakers()}
