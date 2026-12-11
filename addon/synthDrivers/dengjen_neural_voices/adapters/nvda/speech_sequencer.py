import typing
from contextlib import suppress
from dataclasses import dataclass
from functools import partial

from logHandler import log
from speech.commands import (
    BreakCommand,
    IndexCommand,
    LangChangeCommand,
    PitchCommand,
    RateCommand,
    VolumeCommand,
)

from ...aio import asyncio_cancel_task
from ...const import FALLBACK_SPEAKER_NAME
from ...domain.structural_reading import split_into_segments
from ...domain.tts_system import VoiceNotFoundError
from .speech_tasks import (
    BreakTask,
    DoneSpeakingTask,
    IndexReachedTask,
    SpeechTask,
    process_speech,
)


@dataclass(frozen=True)
class TaskEffects:
    """The audio settings applied to the speech tasks built from one run of text."""

    normalize: bool
    spatial_audio: bool
    night_mode: bool
    structural_reading: bool
    pan: float


@dataclass(frozen=True)
class SequencerHooks:
    """The driver callbacks the sequencer needs.

    `scaled_voice` returns the voice the scale settings were last applied to.
    `player_for` returns the player for a sample rate. `effects` returns the
    audio effects for the next task. `watch_load` calls its ready or failed
    callback when a voice finishes loading, unless the driver has terminated
    or, for `current_only`, the voice is no longer current. `on_voice_ready`
    runs when a waiting voice has loaded. `on_index_reached` receives each
    reached NVDA index. `loudness` holds the loudness memory. `on_engine_lost`
    runs when the engine cannot restart.
    """

    scaled_voice: typing.Callable[[], typing.Any]
    player_for: typing.Callable[[int], typing.Any]
    effects: typing.Callable[[], TaskEffects]
    watch_load: typing.Callable[..., None]
    on_voice_ready: typing.Callable[[], None]
    on_index_reached: typing.Callable[[typing.Any], None]
    loudness: typing.Any = None
    on_engine_lost: typing.Callable[[], None] | None = None


class SpeechSequencer:
    """Turns NVDA speech sequences into speech tasks and runs them in order.

    Speech that needs a voice which is not loaded yet waits, and runs once
    that voice is ready. Cancel and pause reach every player the running
    sequence uses.
    """

    def __init__(self, tts_getter, rate_scale, voice_switch, hooks):
        self._tts = tts_getter
        self._rate_scale = rate_scale
        self._voice_switch = voice_switch
        self._hooks = hooks
        self.current_task = None
        self.player = None
        self.active_players = set()
        self.deferred = None

    def speak(self, speech_sequence):
        if self._tts() is None:
            log.error("speak() called with no TTS backend available; dropping speech.")
            return
        needed = self._voices_needed(speech_sequence)
        if self._ready_to_speak(needed):
            self.speak_now(speech_sequence)
            return
        self.deferred = speech_sequence
        self._hooks.watch_load(
            needed[0], self._hooks.on_voice_ready, self.on_load_failed
        )
        for voice in needed[1:]:
            self._hooks.watch_load(
                voice,
                self.flush_deferred,
                partial(self._on_deferred_load_failed, speech_sequence),
                current_only=False,
            )

    def _voices_needed(self, speech_sequence):
        tts = self._tts()
        current = tts.speech_options.voice
        voices = [current]
        default_lang = tts.language
        for item in speech_sequence:
            if type(item) is not LangChangeCommand:
                continue
            lang = default_lang if item.isDefault else item.lang
            with suppress(VoiceNotFoundError):
                current = tts.voice_for_language(lang, current=current)
                voices.append(current)
        return voices

    def _ready_to_speak(self, voices):
        return (
            not self._voice_switch.in_progress
            and self._hooks.scaled_voice() is voices[0]
            and all(voice.is_loaded for voice in voices)
        )

    def flush_deferred(self):
        """Run the waiting speech if every voice it needs is now ready."""
        pending = self.deferred
        if pending is None or not self._ready_to_speak(self._voices_needed(pending)):
            return
        self.deferred = None
        self.speak_now(pending)

    def speak_now(self, speech_sequence):
        with self._tts().create_synthesis_context():
            self.cancel()
            self.current_task = process_speech(
                self.build_tasks(speech_sequence)
            ).result()

    def on_load_failed(self, error):
        """Drop the waiting speech and report the end of speech if any waited."""
        dropped, self.deferred = self.deferred, None
        log.exception("Failed to load the current voice", exc_info=error)
        if dropped is not None:
            self._hooks.on_index_reached(None)

    def _on_deferred_load_failed(self, sequence, error):
        if self.deferred is sequence:
            self.on_load_failed(error)
        else:
            log.error("Failed to load a language voice", exc_info=error)

    def build_tasks(self, speech_sequence):
        """Convert an NVDA speech sequence into executable speech and break tasks.

        Also syncs `length_scale` and sets `self.player` for the sequence.
        """
        tts = self._tts()
        self._rate_scale.sync_length_scale()
        speech_seq = []
        text_list = []
        index_command_list = []
        default_lang = tts.language
        default_raw_rate = self._rate_scale.raw_engine_rate
        capture_length_scale = any(
            type(item) in (RateCommand, LangChangeCommand) for item in speech_sequence
        )
        self.player = self._hooks.player_for(tts.speech_options.voice.sample_rate)
        players_used = {self.player}
        try:
            for item in speech_sequence:
                item_type = type(item)
                if item_type is IndexCommand:
                    index_command_list.append(item.index)
                    continue
                if item_type is str:
                    text_list.append(item)
                    continue

                if text_list:
                    speech_seq.extend(
                        self._create_speech_tasks(
                            text_list, capture_length_scale=capture_length_scale
                        )
                    )
                    text_list.clear()
                break_task = self._apply_speech_command(
                    item, default_lang, default_raw_rate
                )
                if break_task is not None:
                    speech_seq.append(break_task)
                players_used.add(self.player)
            if text_list:
                speech_seq.extend(
                    self._create_speech_tasks(
                        text_list, capture_length_scale=capture_length_scale
                    )
                )
        finally:
            if self._rate_scale.raw_engine_rate != default_raw_rate:
                self._rate_scale.restore_raw_engine_rate(
                    default_raw_rate, push_scale=False
                )
        if index_command_list:
            speech_seq.append(
                IndexReachedTask(self._hooks.on_index_reached, index_command_list)
            )
        speech_seq.append(DoneSpeakingTask(players_used, self._hooks.on_index_reached))
        self.active_players = players_used
        return speech_seq

    def _create_speech_tasks(self, text_list, *, capture_length_scale=False):
        joined_text = "\n".join(text_list)
        effects = self._hooks.effects()
        voice = self._tts().speech_options.voice
        task_ls = (
            self._rate_scale.task_length_scale(voice) if capture_length_scale else None
        )
        make_task = partial(self._speech_task, effects=effects, length_scale=task_ls)
        if (
            effects.structural_reading
            and getattr(voice, "is_multi_speaker", False)
            and len(getattr(voice, "speaker_names", [])) >= 2
        ):
            default_spk = self._active_speaker(voice)
            spk_names = voice.speaker_names
            alt_spk = spk_names[1] if spk_names[0] == default_spk else spk_names[0]
            segments = split_into_segments(
                joined_text, default_speaker=default_spk, alt_speaker=alt_spk
            )
            return [make_task(seg.text, seg.speaker_name) for seg in segments]
        return [make_task(joined_text, self._active_speaker(voice))]

    def _speech_task(self, text, speaker, *, effects, length_scale):
        return SpeechTask(
            self._tts().create_speech_provider(text),
            self.player,
            normalize=effects.normalize,
            spatial_audio=effects.spatial_audio,
            night_mode=effects.night_mode,
            pan=effects.pan,
            speaker=speaker,
            length_scale=length_scale,
            loudness=self._hooks.loudness,
            on_engine_lost=self._hooks.on_engine_lost,
            on_scale_restore_error=(
                self._rate_scale.invalidate_pushed_length_scale
                if length_scale is not None
                else None
            ),
        )

    def _active_speaker(self, voice):
        spk = self._voice_switch.current_speaker
        if spk is None:
            spk = getattr(voice, "default_speaker", None)
        if spk is None:
            with suppress(Exception):
                spk = voice.speaker
        if spk is None:
            spk = FALLBACK_SPEAKER_NAME
        self._voice_switch.current_speaker = spk
        return spk

    def _apply_speech_command(self, item, default_lang, default_raw_rate=None):
        """Apply an inline NVDA speech command; return a `BreakTask` for a break, else None."""
        tts = self._tts()
        item_type = type(item)
        if item_type is BreakCommand:
            channels = 2 if self._hooks.effects().spatial_audio else 1
            return BreakTask(
                tts.create_break_provider(item.time, channels), self.player
            )
        if item_type is LangChangeCommand:
            with suppress(VoiceNotFoundError):
                tts.language = default_lang if item.isDefault else item.lang
            self.player = self._hooks.player_for(tts.speech_options.voice.sample_rate)
            self._rate_scale.apply_rate_split(push_scale=False)
        elif item_type is RateCommand:
            if getattr(item, "isDefault", False):
                self._rate_scale.restore_raw_engine_rate(
                    default_raw_rate, push_scale=False
                )
            else:
                self._rate_scale.set_inline_rate(item.newValue)
        elif item_type is VolumeCommand:
            tts.volume = item.newValue
        elif item_type is PitchCommand:
            tts.pitch = item.newValue
        return None

    def cancel(self):
        self.deferred = None
        if self.current_task is not None:
            asyncio_cancel_task(self.current_task)
        for player in self.active_players:
            player.stop()

    def pause(self, switch):
        for player in self.active_players:
            player.pause(switch)

    def release_players(self):
        """Forget every player; the caller closes them."""
        self.player = None
        self.active_players = set()
