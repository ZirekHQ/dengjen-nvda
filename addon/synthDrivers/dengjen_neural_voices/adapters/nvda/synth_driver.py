import typing
from contextlib import suppress

import addonHandler
import config
import wx
from autoSettingsUtils.driverSetting import (
    BooleanDriverSetting,
    DriverSetting,
    NumericDriverSetting,
)
from logHandler import log
from nvwave import WavePlayer
from speech.commands import (
    BreakCommand,
    IndexCommand,
    LangChangeCommand,
    PitchCommand,
    RateCommand,
    VolumeCommand,
)
from synthDriverHandler import (
    SynthDriver as NvdaSynthDriver,
)
from synthDriverHandler import (
    findAndSetNextSynth,
    getSynth,
    synthDoneSpeaking,
    synthIndexReached,
)

from ... import aio
from ...domain.phrase_cache import phrase_cache
from ...domain.tts_system import DengjenTextToSpeechSystem, SpeechOptions
from ...helpers import update_displaied_params_on_voice_change
from ...ports.tts_backend import BackendUnavailableError
from .rate_scale import RateScale
from .speech_sequencer import SequencerHooks, SpeechSequencer, TaskEffects
from .voice_switch import SwitchHooks, VoiceSwitch, valid_voices

addonHandler.initTranslation()

_MAX_SENTENCE_PAUSE_MS = 500


def _bootstrap_backend():  # pragma: no cover
    """Construct and start the production TTS backend.

    A module-level function (not inline in SynthDriver.__init__) so tests can
    replace it wholesale via monkeypatch -- NVDA constructs SynthDriver()
    with zero arguments, so the backend cannot be a constructor parameter.

    Imports DengjenGrpcBackend lazily: this keeps the vendored, Windows-only
    grpc dependency out of every code path that doesn't actually need to talk
    to the engine (in particular, out of every test that monkeypatches this
    function before SynthDriver() is ever constructed).
    """
    from ..dengjen_grpc import DengjenGrpcBackend

    aio.ensure_running()
    backend = DengjenGrpcBackend()
    backend.initialize()
    version = backend.check_version()
    log.info(f"Dengjen GRPC server version: {version}")
    return backend


def _get_focus_pan() -> float:
    try:
        import api
        import wx

        obj = api.getFocusObject()
        if obj is None or obj.location is None:
            return 0.0
        loc = obj.location
        screen_width = wx.SystemSettings.GetMetric(wx.SYS_SCREEN_X)
        if screen_width <= 0:
            return 0.0
        centre_x = loc.left + loc.width / 2.0
        pan = (centre_x / screen_width) * 2.0 - 1.0
        return max(-1.0, min(1.0, pan))
    except Exception:
        return 0.0


def speaker_setting():
    """Factory function for creating speaker setting."""
    return DriverSetting(
        "speaker",
        _("&Speaker"),
        availableInSettingsRing=True,
        displayName=_("Speaker"),
    )


def create_wave_player(sample_rate, channels=1):
    return WavePlayer(channels=channels, samplesPerSec=sample_rate, bitsPerSample=16)


class SynthDriver(NvdaSynthDriver):
    supportedSettings = (
        NvdaSynthDriver.VoiceSetting(),
        NvdaSynthDriver.VariantSetting(),
        speaker_setting(),
        NvdaSynthDriver.RateSetting(),
        NvdaSynthDriver.RateBoostSetting(),
        NvdaSynthDriver.VolumeSetting(),
        NvdaSynthDriver.PitchSetting(),
        NumericDriverSetting("noise_scale", _("&Noise scale"), False),
        NumericDriverSetting("length_scale", _("&Length scale"), True),
        NumericDriverSetting("noise_w", _("Noise &w"), False),
        NumericDriverSetting(
            "sentence_pause",
            _("Sentence &pause (5 ms per step at normal speed)"),
            False,
            defaultVal=0,
        ),
        BooleanDriverSetting("night_mode", _("&Night mode"), defaultVal=False),
        BooleanDriverSetting(
            "normalize_audio", _("&Normalize audio volume"), defaultVal=False
        ),
        BooleanDriverSetting(
            "spatial_audio", _("&Spatial audio (stereo panning)"), defaultVal=False
        ),
        BooleanDriverSetting(
            "structural_reading",
            _("Alternate &speaker for brackets and quotes"),
            defaultVal=False,
        ),
    )
    supportedCommands: typing.ClassVar = {
        IndexCommand,
        LangChangeCommand,
        BreakCommand,
        RateCommand,
        VolumeCommand,
        PitchCommand,
    }
    supportedNotifications: typing.ClassVar = {synthIndexReached, synthDoneSpeaking}

    description = "Dengjen Neural Voices"
    name = "dengjen_neural_voices"
    cachePropertiesByDefault = False

    @classmethod
    def check(cls):
        return True

    def __init__(self):
        """Initialize driver state, backend connection, and installed voices."""
        self._sentence_pause = 0
        self._rate_scale = RateScale(
            lambda: self.tts, lambda: self.voice, self._percentToParam
        )
        self._voice_switch = VoiceSwitch(
            lambda: self.tts,
            lambda: self.availableVoices,
            SwitchHooks(
                watch_load=self._watch_load,
                on_voice_ready=self._on_voice_ready,
                on_load_failed=self._on_load_failed,
                refresh_gui=self._refresh_speech_gui,
                reapply_scale=self._reapply_scale_settings,
                forget_cached_choices=self._forget_cached_choices,
            ),
        )
        self._sequencer = SpeechSequencer(
            lambda: self.tts,
            self._rate_scale,
            self._voice_switch,
            SequencerHooks(
                scaled_voice=lambda: self._scaled_voice,
                player_for=self._get_or_create_player,
                effects=self._task_effects,
                watch_load=self._watch_load,
                on_voice_ready=self._on_voice_ready,
                on_index_reached=self._on_index_reached,
            ),
        )
        self.tts = None
        super().__init__()

        self._players = {}
        self._scaled_voice = None
        self._terminated = False
        try:
            backend = _bootstrap_backend()
        except BackendUnavailableError:
            log.exception(
                "Failed to initialize Dengjen services. Synthesizer will not be available.",
                exc_info=True,
            )
            return
        except Exception:
            log.exception(
                "Unexpected error initializing Dengjen services. Synthesizer will not be available.",
                exc_info=True,
            )
            return
        voices = DengjenTextToSpeechSystem.load_all_voices_from_nvda_config_dir(backend)
        if not any(voices):
            log.error(
                "No installed voices were found for Dengjen. Synthesizer will not be available."
            )
            return
        self.voices = voices
        try:
            voice_key = config.conf["speech"]["dengjen_neural_voices"]["voice"]
            configured_voice = next(
                filter(lambda v: v.key.startswith(voice_key), self.voices)
            )
        except (KeyError, StopIteration):
            configured_voice = self.voices[0]
        init_speech_options = SpeechOptions(voice=configured_voice)
        self.tts = DengjenTextToSpeechSystem(
            self.voices, speech_options=init_speech_options
        )
        self._apply_sentence_pause()
        # WavePlayers are created on first speech: opening one fails on a machine
        # with no audio device, and the synth must still load there.
        self.availableLanguages = {v.language for v in self.voices}
        self._voice_switch.install(self.voices)
        self.availableVoices = valid_voices(self.voices)
        self._watch_load(
            configured_voice, self._on_startup_voice_ready, self._on_startup_load_failed
        )

    def terminate(self):
        self._terminated = True
        self.cancel()
        if self.tts is not None:
            self.tts.shutdown()
        for player in self._players.values():
            player.close()
        self._players.clear()
        self._sequencer.release_players()
        self._rate_scale.pushed_length_scale = None

    def speak(self, speechSequence):
        self._sequencer.speak(speechSequence)

    def _watch_load(self, voice, on_ready, on_failed, current_only=True):
        def hand_off(future):
            try:
                wx.CallAfter(
                    self._finish_load, voice, future, on_ready, on_failed, current_only
                )
            except Exception:
                log.debug("Dropped a voice-load callback; wx is gone", exc_info=True)

        voice.begin_load().add_done_callback(hand_off)

    def _finish_load(self, voice, future, on_ready, on_failed, current_only=True):
        if self._terminated:
            return
        if current_only and self.tts.speech_options.voice is not voice:
            return
        error = future.exception()
        if error is None:
            on_ready()
        else:
            on_failed(error)

    def _on_voice_ready(self):
        voice = self.tts.speech_options.voice
        if self._scaled_voice is not voice:
            self._reapply_scale_settings()
        if self._current_speaker is None:
            self._current_speaker = voice.default_speaker
        self._sequencer.flush_deferred()

    def _on_startup_voice_ready(self):
        self._forget_cached_choices()
        self._refresh_speech_gui()
        self._on_voice_ready()

    def _refresh_speech_gui(self):
        try:
            update_displaied_params_on_voice_change(self)
        except Exception:
            log.exception("Failed to update Speech GUI", exc_info=True)

    def _on_load_failed(self, error):
        self._sequencer.on_load_failed(error)

    def _on_startup_load_failed(self, error):
        self._on_load_failed(error)
        # The constructor succeeded, so NVDA only learns of the failure from us.
        if getSynth() is self:
            findAndSetNextSynth(self.name)

    def _task_effects(self):
        spatial = self._get_spatial_audio()
        return TaskEffects(
            normalize=self._get_normalize_audio(),
            spatial_audio=spatial,
            night_mode=self._get_night_mode(),
            structural_reading=self._get_structural_reading(),
            pan=_get_focus_pan() if spatial else 0.0,
        )

    @property
    def _current_speaker(self):
        return self._voice_switch.current_speaker

    @_current_speaker.setter
    def _current_speaker(self, speaker):
        self._voice_switch.current_speaker = speaker

    def cancel(self):
        self._sequencer.cancel()

    def pause(self, switch):
        self._sequencer.pause(switch)

    def _on_index_reached(self, index):
        if index is not None:
            synthIndexReached.notify(synth=self, index=index)
        else:
            synthDoneSpeaking.notify(synth=self)

    def _get_night_mode(self):
        return getattr(self, "_night_mode_enabled", False)

    def _set_night_mode(self, value):
        self._night_mode_enabled = bool(value)
        phrase_cache.clear()

    def _get_normalize_audio(self):
        return getattr(self, "_normalize_audio_enabled", False)

    def _set_normalize_audio(self, value):
        self._normalize_audio_enabled = bool(value)
        phrase_cache.clear()

    def _get_spatial_audio(self):
        return getattr(self, "_spatial_audio_enabled", False)

    def _set_spatial_audio(self, value):
        self._spatial_audio_enabled = bool(value)
        phrase_cache.clear()

    def _get_structural_reading(self):
        return getattr(self, "_structural_reading_enabled", False)

    def _set_structural_reading(self, value):
        self._structural_reading_enabled = bool(value)

    def _get_sentence_pause(self):
        """Return the current sentence pause slider value (0-100)."""
        return self._sentence_pause

    def _set_sentence_pause(self, value):
        """Clamp and apply the sentence pause slider value (0-100)."""
        self._sentence_pause = max(0, min(100, int(value)))
        self._apply_sentence_pause()
        phrase_cache.clear()

    def _apply_sentence_pause(self):
        """Map the 0-100 slider to milliseconds on speech_options."""
        if self.tts is None:
            return
        pause = self._sentence_pause
        self.tts.speech_options.sentence_silence_ms = (
            int(self._percentToParam(pause, 0, _MAX_SENTENCE_PAUSE_MS))
            if pause > 0
            else None
        )

    def _get_or_create_player(self, sample_rate):
        channels = 2 if self._get_spatial_audio() else 1
        key = sample_rate if channels == 1 else (sample_rate, channels)
        if key not in self._players:
            player, key = self._open_player(sample_rate, channels)
            player.setVolume(all=self.tts.volume / 100)
            self._players[key] = player
        return self._players[key]

    def _open_player(self, sample_rate, channels):
        if channels == 1:
            return create_wave_player(sample_rate), sample_rate
        try:
            player = create_wave_player(sample_rate, channels=channels)
            return player, (sample_rate, channels)
        except (TypeError, OSError):
            log.warning(
                "Stereo playback is unavailable; turning spatial audio off",
                exc_info=True,
            )
            self._spatial_audio_enabled = False
            existing = self._players.get(sample_rate)
            return existing or create_wave_player(sample_rate), sample_rate

    def _get_rateBoost(self):
        return self._rate_scale.rate_boost

    def _set_rateBoost(self, enable):
        self._rate_scale.set_rate_boost(enable)

    def _get_rate(self):
        return self._rate_scale.get_rate()

    def _set_rate(self, value):
        self._rate_scale.set_rate(value)

    def _get_volume(self):
        return self.tts.volume

    def _set_volume(self, value):
        self.tts.volume = value
        for player in self._players.values():
            player.setVolume(all=value / 100)

    def _get_pitch(self):
        return self.tts.pitch

    def _set_pitch(self, value):
        self.tts.pitch = value

    def _get_voice(self):
        return self._voice_switch.current_voice_id()

    def _reapply_scale_settings(self):
        """Reapply rate split and model scale sliders after a voice finishes loading."""
        self._rate_scale.reapply()
        voice = self.tts.speech_options.voice
        if voice.is_loaded:
            self._scaled_voice = voice

    def _get_noise_scale(self):
        return self._rate_scale.get_factor("noise_scale")

    def _set_noise_scale(self, value):
        self._rate_scale.set_factor("noise_scale", value)

    def _get_length_scale(self):
        return self._rate_scale.get_factor("length_scale")

    def _set_length_scale(self, value):
        self._rate_scale.set_factor("length_scale", value)

    def _get_noise_w(self):
        return self._rate_scale.get_factor("noise_w")

    def _set_noise_w(self, value):
        self._rate_scale.set_factor("noise_w", value)

    def _set_voice(self, value):
        self._voice_switch.set_voice(value)

    def _forget_cached_choices(self):
        for attr in ("_availableVariants", "_availableSpeakers"):
            with suppress(AttributeError):
                delattr(self, attr)

    def _get_language(self):
        return self.tts.language

    def _set_language(self, value):
        self.tts.language = value

    def _get_variant(self):
        return self._voice_switch.variant()

    def _set_variant(self, value):
        self._voice_switch.set_variant(value)

    def _getAvailableVariants(self):
        return self._voice_switch.available_variants()

    def _get_speaker(self):
        return self._voice_switch.speaker()

    def _set_speaker(self, value):
        self._voice_switch.set_speaker(value)

    def _get_availableSpeakers(self):
        return self._voice_switch.available_speakers()
