# Copyright (c) 2023 Musharraf Omer
# This file is covered by the GNU General Public License.

"""Core TTS domain logic: voices, speech options, providers.

Imports no gRPC and no I/O-heavy NVDA module -- the one accepted exception is
languageHandler.normalizeLanguage, a pure string-normalization function with
no runtime/subprocess dependency of its own. Voice loading runs on a worker
thread through the TTSBackend port.
"""

import copy
import operator
import os
import threading
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import ClassVar

from languageHandler import normalizeLanguage

from ..const import (
    DEFAULT_PITCH,
    DEFAULT_RATE,
    DEFAULT_VOLUME,
    DENGJEN_KOKORO_VOICES_DIR,
    DENGJEN_VOICES_DIR,
    FALLBACK_SPEAKER_NAME,
    IGNORED_PUNCS,
)
from ..ports.tts_backend import LoadedVoice, TTSBackend
from ..voice_migration import migrate_voices_directory
from .model_profiles import SCALE_NAMES, profile_for
from .voice_metadata import VOICE_METADATA_FILENAME
from .voice_metadata import read_or_migrate as _read_or_migrate_voice_metadata

_SAMPLE_WIDTH = 2
_PUNCTUATION_GATE_LENGTH = 10
_FAST_MARKER = "+RT"
_IMPORT_STAGING_SUFFIX = ".importing"
_LOAD_DEPENDENT = frozenset(
    {
        "config_path",
        "default_scales",
        "sample_rate",
        "speakers",
        "speaker_names",
        "is_multi_speaker",
        "default_speaker",
    }
)


class VoiceNotFoundError(LookupError):
    pass


class SpeakerNotFoundError(LookupError):
    pass


@dataclass
class Scales:
    length_scale: float
    noise_scale: float
    noise_w: float


class AudioProvider(ABC):
    @abstractmethod
    def generate_audio(self) -> bytes | AsyncIterator[bytes]:
        """Generate audio."""


# RULE-011
class SilenceProvider(AudioProvider):
    """16-bit silence lasting `time_ms` on a player with `channels` channels."""

    __slots__ = ["channels", "sample_rate", "time_ms"]

    def __init__(self, time_ms: float, sample_rate: int, channels: int = 1):
        self.time_ms = time_ms
        self.sample_rate = sample_rate
        self.channels = channels

    def generate_audio(self) -> bytes:
        frames = int((self.time_ms / 1000.0) * self.sample_rate)
        return bytes(frames * _SAMPLE_WIDTH * self.channels)


class SpeechProvider(AudioProvider):
    """A pending request to speak some text."""

    __slots__ = ["speech_options", "text"]

    def __init__(self, text: str, speech_options: "SpeechOptions"):
        self.text = text
        self.speech_options = speech_options

    def generate_audio(self) -> AsyncIterator[bytes]:
        return self.speech_options.speak_text(self.text)


# RULE-033
def _variant_keys(voice_key: str) -> tuple[str, str]:
    """Return the (standard, fast) keys for `voice_key`."""
    standard = voice_key.replace(_FAST_MARKER, "")
    parts = standard.split("-")
    if len(parts) != 3:
        return voice_key, voice_key
    language, name, quality = parts
    return standard, f"{language}-{name}{_FAST_MARKER}-{quality}"


def _default_scales(model_type: str, loaded: LoadedVoice) -> Scales:
    profile = profile_for(model_type)

    def scale(name: str) -> float:
        value = profile.read(loaded.defaults, name)
        return getattr(loaded.defaults, name) if value is None else value

    return Scales(**{name: scale(name) for name in SCALE_NAMES})


def _completed_future() -> Future:
    future = Future()
    future.set_result(None)
    return future


def _failed(future: Future) -> bool:
    return future.done() and (future.cancelled() or future.exception() is not None)


class _ProsodyOption:
    """A live engine value, inert for model types that cannot tune it."""

    def __set_name__(self, owner, name: str):
        self._name = name

    def __get__(self, voice, owner=None):
        if voice is None:
            return self
        profile = profile_for(voice.model_type)
        if self._name not in profile.tunable:
            return None
        voice.load()
        options = voice.backend.get_synth_options(voice.remote_id)
        return profile.read(options, self._name)

    def __set__(self, voice, value: float):
        profile = profile_for(voice.model_type)
        if self._name in profile.tunable:
            voice.load()
            voice.backend.set_synth_options(
                voice.remote_id, **profile.write_kwargs(self._name, value)
            )


@dataclass
class DengjenVoice:
    """An installed voice whose model loads in the background on first need."""

    key: str
    name: str
    language: str | None
    description: str
    location: Path
    backend: TTSBackend
    model_type: str = "piper"
    properties: Mapping[str, str] | None = field(default_factory=dict)
    remote_id: str | None = None
    supports_streaming_output: bool = False
    _load_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False, compare=False
    )
    _load_future: Future | None = field(
        default=None, init=False, repr=False, compare=False
    )

    noise_scale: ClassVar[_ProsodyOption] = _ProsodyOption()
    length_scale: ClassVar[_ProsodyOption] = _ProsodyOption()
    noise_w: ClassVar[_ProsodyOption] = _ProsodyOption()

    # RULE-034
    @classmethod
    def from_path(cls, path: str | os.PathLike, backend: TTSBackend):
        """Describe the voice installed in `path`; ValueError if it is not one."""
        path = Path(path)
        metadata = _read_or_migrate_voice_metadata(path)
        parts = path.name.split("-")
        has_quality = metadata.model_type == "piper" and len(parts) == 3
        return cls(
            key=path.name,
            name=metadata.name,
            language=normalizeLanguage(metadata.language),
            description=metadata.description,
            location=path,
            backend=backend,
            model_type=metadata.model_type,
            properties={"quality": parts[2].lower()} if has_quality else {},
        )

    @property
    def is_loaded(self) -> bool:
        return bool(self.remote_id)

    # RULE-035
    def begin_load(self) -> Future:
        """Return the one load shared by all callers; a failed load is retried."""
        with self._load_lock:
            if self.is_loaded:
                return _completed_future()
            if self._load_future is None or _failed(self._load_future):
                self._load_future = Future()
                self._start_load_thread(self._load_future)
            return self._load_future

    def load(self) -> None:
        self.begin_load().result()

    def __getattr__(self, name: str):
        if name not in _LOAD_DEPENDENT:
            raise AttributeError(name)
        self.load()
        return self.__dict__[name]

    def _start_load_thread(self, future: Future) -> None:
        worker = threading.Thread(
            target=self._run_load,
            args=(future,),
            name="dengjen-voice-load",
            daemon=True,
        )
        try:
            worker.start()
        except BaseException as exc:
            future.set_exception(exc)
            raise

    def _run_load(self, future: Future) -> None:
        try:
            self._load_blocking()
        except BaseException as exc:
            future.set_exception(exc)
            if not isinstance(exc, Exception):
                raise
        else:
            future.set_result(None)

    def _load_blocking(self) -> None:
        config_path = self._find_config_path()
        loaded = self.backend.load_voice(str(config_path))
        self.config_path = config_path
        self._apply_loaded(loaded)

    def _find_config_path(self) -> Path:
        candidates = (
            p for p in self.location.glob("*.json") if p.name != VOICE_METADATA_FILENAME
        )
        config = min(candidates, key=lambda p: p.name != "config.json", default=None)
        if config is None:
            raise RuntimeError(
                f"Could not load voice from `{os.fspath(self.location)}`"
            )
        return config

    def _apply_loaded(self, loaded: LoadedVoice) -> None:
        self.supports_streaming_output = loaded.supports_streaming_output
        self.default_scales = _default_scales(self.model_type, loaded)
        self.sample_rate = loaded.sample_rate
        self.speakers = loaded.speakers
        self.speaker_names = list(loaded.speakers.values())
        self.is_multi_speaker = bool(loaded.speakers)
        self.default_speaker = (
            loaded.defaults.speaker if self.is_multi_speaker else None
        )
        # Last: a non-empty id is what tells other threads the voice is loaded.
        self.remote_id = loaded.backend_voice_id

    @property
    def speaker(self) -> str | None:
        if not self.is_multi_speaker:
            return FALLBACK_SPEAKER_NAME
        return self.backend.get_synth_options(self.remote_id).speaker

    @speaker.setter
    def speaker(self, value: str):
        if self.is_multi_speaker:
            self.backend.set_synth_options(self.remote_id, speaker=value)

    @property
    def is_fast(self) -> bool:
        return self.model_type == "piper" and _FAST_MARKER in self.key

    @property
    def variant(self) -> str:
        return "fast" if self.is_fast else "standard"

    @property
    def standard_variant_key(self) -> str:
        return _variant_keys(self.key)[0]

    @property
    def fast_variant_key(self) -> str:
        return _variant_keys(self.key)[1]

    # RULE-017
    async def synthesize(self, text, rate, volume, pitch, sentence_silence_ms):
        if len(text) < _PUNCTUATION_GATE_LENGTH and IGNORED_PUNCS.issuperset(
            text.strip()
        ):
            return
        stream = self.backend.synthesize(
            self.remote_id,
            text,
            rate,
            volume,
            pitch,
            sentence_silence_ms,
            streaming=self.supports_streaming_output,
        )
        async for chunk in stream:
            yield chunk


class SpeechOptions:
    __slots__ = ["pitch", "rate", "sentence_silence_ms", "voice", "volume"]

    def __init__(
        self,
        voice: DengjenVoice,
        rate: float | None = None,
        volume: float | None = None,
        pitch: float | None = None,
        sentence_silence_ms: float | None = None,
    ):
        self.set_voice(voice)
        self.rate = rate
        self.volume = volume
        self.pitch = pitch
        self.sentence_silence_ms = sentence_silence_ms

    def set_voice(self, voice: DengjenVoice) -> None:
        self.voice = voice
        voice.begin_load()

    @property
    def speaker(self) -> str | None:
        return self.voice.speaker

    @speaker.setter
    def speaker(self, value: str):
        self.voice.speaker = value

    def copy(self) -> "SpeechOptions":
        return copy.copy(self)

    def speak_text(self, text: str) -> AsyncIterator[bytes]:
        return self.voice.synthesize(
            text, self.rate, self.volume, self.pitch, self.sentence_silence_ms
        )


def _family(language: str | None) -> str | None:
    return None if language is None else language.split("_")[0]


# RULE-032
def _match_language(
    voices: Sequence[DengjenVoice], language: str
) -> DengjenVoice | None:
    exact = (v for v in voices if v.language == language)
    same_family = (v for v in voices if _family(v.language) == _family(language))
    return next(chain(exact, same_family), None)


class _DefaultedOption:
    """A speech option that reads as `default` until it is set."""

    def __init__(self, default: float):
        self._default = default

    def __set_name__(self, owner, name: str):
        self._name = name

    def __get__(self, system, owner=None):
        if system is None:
            return self
        value = getattr(system.speech_options, self._name)
        return self._default if value is None else value

    def __set__(self, system, value: float):
        setattr(system.speech_options, self._name, value)


class DengjenTextToSpeechSystem:
    volume = _DefaultedOption(DEFAULT_VOLUME)
    rate = _DefaultedOption(DEFAULT_RATE)
    pitch = _DefaultedOption(DEFAULT_PITCH)

    get_voice_variants = staticmethod(_variant_keys)

    def __init__(
        self,
        voices: Sequence[DengjenVoice],
        speech_options: SpeechOptions | None = None,
    ):
        self.voices = voices
        if speech_options is None:
            try:
                first = voices[0]
            except IndexError:
                raise VoiceNotFoundError("No voices found") from None
            speech_options = SpeechOptions(voice=first)
        self.speech_options = speech_options

    @contextmanager
    def create_synthesis_context(self):
        saved = self.speech_options.copy()
        try:
            yield
        finally:
            self.speech_options = saved

    # RULE-024
    def shutdown(self) -> None:
        """Do nothing: the engine's adapter stops it when the process exits."""

    @property
    def voice(self) -> str:
        return self.speech_options.voice.key

    @voice.setter
    def voice(self, new_voice: str):
        match = next((v for v in self.voices if v.key == new_voice), None)
        if match is None:
            raise VoiceNotFoundError(
                f"A voice with the given key `{new_voice}` was not found"
            )
        self.speech_options.set_voice(match)

    @property
    def speaker(self) -> str:
        return self.speech_options.speaker or FALLBACK_SPEAKER_NAME

    # RULE-036
    @speaker.setter
    def speaker(self, new_speaker: str):
        voice = self.speech_options.voice
        if not voice.is_multi_speaker:
            return
        if new_speaker == FALLBACK_SPEAKER_NAME:
            new_speaker = voice.speakers[min(voice.speakers)]
        elif new_speaker not in voice.speaker_names:
            raise SpeakerNotFoundError(f"Speaker `{new_speaker}` was not found")
        self.speech_options.speaker = new_speaker

    @property
    def language(self) -> str | None:
        return self.speech_options.voice.language

    @language.setter
    def language(self, new_language: str):
        voice = self.voice_for_language(new_language)
        if voice is not self.speech_options.voice:
            self.speech_options.set_voice(voice)

    # RULE-032
    def voice_for_language(
        self, new_language: str, current: DengjenVoice | None = None
    ) -> DengjenVoice:
        """Pick `current` or a voice for `new_language`, else VoiceNotFoundError."""
        current = self.speech_options.voice if current is None else current
        language = normalizeLanguage(new_language)
        match = None
        if language is not None:
            if current.language == language:
                return current
            match = _match_language(self.voices, language)
        if match is None:
            raise VoiceNotFoundError(
                f"A voice with the given language `{new_language}` was not found"
            )
        return match

    def get_voices(self) -> Sequence[DengjenVoice]:
        return self.voices

    def get_speakers(self) -> list[str]:
        voice = self.speech_options.voice
        if voice.is_multi_speaker:
            return voice.speaker_names
        return [FALLBACK_SPEAKER_NAME]

    def create_speech_provider(self, text: str) -> SpeechProvider:
        return SpeechProvider(text, self.speech_options.copy())

    def create_break_provider(
        self, time_ms: float, channels: int = 1
    ) -> SilenceProvider:
        sample_rate = self.speech_options.voice.sample_rate
        return SilenceProvider(time_ms, sample_rate, channels)

    @classmethod
    def load_piper_voices_from_nvda_config_dir(cls, backend: TTSBackend):
        return cls._load_installed((DENGJEN_VOICES_DIR,), backend)

    @classmethod
    def load_all_voices_from_nvda_config_dir(cls, backend: TTSBackend):
        return cls._load_installed(
            (DENGJEN_VOICES_DIR, DENGJEN_KOKORO_VOICES_DIR), backend
        )

    @classmethod
    def _load_installed(
        cls, voices_directories: Iterable[str], backend: TTSBackend
    ) -> list[DengjenVoice]:
        migrate_voices_directory()
        voices = []
        for directory in voices_directories:
            Path(directory).mkdir(parents=True, exist_ok=True)
            voices.extend(cls.load_voices_from_directory(directory, backend))
        return sorted(voices, key=operator.attrgetter("key"))

    # RULE-034, RULE-071
    @classmethod
    def load_voices_from_directory(
        cls, voices_directory: str | os.PathLike, backend: TTSBackend
    ) -> list[DengjenVoice]:
        """List the voices in `voices_directory`, skipping unfinished imports."""
        voices = []
        for directory in Path(voices_directory).iterdir():
            if not directory.is_dir() or directory.name.endswith(
                _IMPORT_STAGING_SUFFIX
            ):
                continue
            try:
                voices.append(DengjenVoice.from_path(directory, backend))
            except ValueError:
                continue
        return voices
