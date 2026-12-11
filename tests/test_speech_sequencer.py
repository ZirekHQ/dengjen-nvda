"""
Tests for adapters/nvda/speech_sequencer.py: speech that waits for its voices,
task building from the driver's audio settings, and cancel. The driver-level
behaviour is pinned in test_synth_driver.py.
"""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from dengjen_neural_voices.adapters.nvda import speech_sequencer
from dengjen_neural_voices.adapters.nvda.speech_sequencer import (
    SequencerHooks,
    SpeechSequencer,
    TaskEffects,
)
from dengjen_neural_voices.adapters.nvda.speech_tasks import (
    DoneSpeakingTask,
    SpeechTask,
)
from dengjen_neural_voices.domain.tts_system import SilenceProvider
from speech.commands import BreakCommand, LangChangeCommand

PLAIN = TaskEffects(
    normalize=False,
    spatial_audio=False,
    night_mode=False,
    structural_reading=False,
    pan=0.0,
)


def _voice(key, *, is_loaded=True, sample_rate=22050):
    return SimpleNamespace(
        key=key,
        is_loaded=is_loaded,
        sample_rate=sample_rate,
        default_speaker="Alice",
        is_multi_speaker=False,
    )


def _tts(voice, by_language=None):
    tts = MagicMock()
    tts.speech_options.voice = voice
    tts.language = "en"
    tts.voice_for_language.side_effect = lambda lang, current: by_language[lang]
    return tts


def _sequencer(tts, *, scaled=None, effects=PLAIN, watched=None, reached=None):
    rate_scale = MagicMock(raw_engine_rate=10)
    hooks = SequencerHooks(
        scaled_voice=lambda: scaled,
        player_for=lambda rate: f"player-{rate}",
        effects=lambda: effects,
        watch_load=lambda *args, **kwargs: watched.append((args, kwargs)),
        on_voice_ready=MagicMock(),
        on_index_reached=(reached.append if reached is not None else MagicMock()),
    )
    switch = SimpleNamespace(in_progress=False, current_speaker=None)
    return SpeechSequencer(lambda: tts, rate_scale, switch, hooks)


def _lang_change(lang):
    command = LangChangeCommand()
    command.lang = lang
    command.isDefault = False
    return command


class TestWaitingSpeech:
    def test_speech_for_a_voice_still_loading_waits_for_every_voice_it_needs(self):
        english = _voice("en", is_loaded=False)
        french = _voice("fr", is_loaded=False)
        watched = []
        sequencer = _sequencer(
            _tts(english, {"fr": french}), scaled=english, watched=watched
        )
        sequence = ["hello", _lang_change("fr"), "bonjour"]

        sequencer.speak(sequence)

        assert sequencer.deferred is sequence
        assert [args[0] for args, _ in watched] == [english, french]
        assert [kwargs for _, kwargs in watched] == [{}, {"current_only": False}]

    def test_speech_before_the_scale_settings_land_waits(self):
        english = _voice("en")
        watched = []
        sequencer = _sequencer(_tts(english), scaled=None, watched=watched)

        sequencer.speak(["hello"])

        assert sequencer.deferred == ["hello"]

    def test_a_language_voice_failing_for_older_speech_keeps_the_newer_speech(self):
        reached = []
        sequencer = _sequencer(_tts(_voice("en")), reached=reached)
        sequencer.deferred = ["newer"]

        sequencer._on_deferred_load_failed(["older"], RuntimeError("corrupt"))

        assert sequencer.deferred == ["newer"]
        assert reached == []

    def test_a_failed_load_drops_the_waiting_speech_and_reports_done(self):
        reached = []
        sequencer = _sequencer(_tts(_voice("en")), reached=reached)
        sequencer.deferred = ["hello"]

        sequencer.on_load_failed(RuntimeError("corrupt"))

        assert sequencer.deferred is None
        assert reached == [None]

    def test_a_failed_load_with_nothing_waiting_reports_nothing(self):
        reached = []
        sequencer = _sequencer(_tts(_voice("en")), reached=reached)

        sequencer.on_load_failed(RuntimeError("corrupt"))

        assert reached == []


class TestBuildTasks:
    def test_the_audio_settings_reach_every_speech_task(self):
        effects = TaskEffects(
            normalize=True,
            spatial_audio=True,
            night_mode=True,
            structural_reading=False,
            pan=-0.5,
        )
        sequencer = _sequencer(_tts(_voice("en", sample_rate=16000)), effects=effects)

        speech, done = sequencer.build_tasks(["hello"])

        assert isinstance(speech, SpeechTask)
        assert isinstance(done, DoneSpeakingTask)
        assert (
            speech.normalize,
            speech.spatial_audio,
            speech.night_mode,
            speech.pan,
            speech.player,
        ) == (True, True, True, -0.5, "player-16000")
        assert speech.speaker == "Alice"


def _break(time_ms):
    command = BreakCommand()
    command.time = time_ms
    return command


def _pause_bytes(*, spatial_audio):
    effects = replace(PLAIN, spatial_audio=spatial_audio)
    tts = _tts(_voice("en", sample_rate=1000))
    tts.create_break_provider.side_effect = lambda time_ms, channels=1: SilenceProvider(
        time_ms, 1000, channels
    )
    pause, _done = _sequencer(tts, effects=effects).build_tasks([_break(100)])
    return pause.task.generate_audio()


class TestPauses:
    def test_a_pause_on_a_mono_player_lasts_the_requested_time(self):
        assert len(_pause_bytes(spatial_audio=False)) == 100 * 2

    def test_a_pause_on_a_stereo_player_lasts_the_requested_time(self):
        assert len(_pause_bytes(spatial_audio=True)) == 100 * 2 * 2


class TestCancel:
    def test_cancel_drops_waiting_speech_and_stops_the_running_sequence(
        self, monkeypatch
    ):
        cancelled = []
        monkeypatch.setattr(speech_sequencer, "asyncio_cancel_task", cancelled.append)
        sequencer = _sequencer(_tts(_voice("en")))
        players = [MagicMock(), MagicMock()]
        sequencer.deferred = ["hello"]
        sequencer.current_task = "running"
        sequencer.active_players = set(players)

        sequencer.cancel()

        assert sequencer.deferred is None
        assert cancelled == ["running"]
        for player in players:
            player.stop.assert_called_once_with()

    def test_new_speech_cancels_the_running_sequence_before_it_starts(
        self, monkeypatch
    ):
        events = []
        monkeypatch.setattr(
            speech_sequencer,
            "asyncio_cancel_task",
            lambda task: events.append(("cancel", task)),
        )
        monkeypatch.setattr(
            speech_sequencer,
            "process_speech",
            lambda tasks: (
                events.append(("start", len(tasks)))
                or SimpleNamespace(result=lambda: "new")
            ),
        )
        sequencer = _sequencer(_tts(_voice("en")))
        sequencer.current_task = "old"

        sequencer.speak_now(["hello"])

        assert events == [("cancel", "old"), ("start", 2)]
        assert sequencer.current_task == "new"

    def test_released_players_are_no_longer_stopped_or_paused(self):
        sequencer = _sequencer(_tts(_voice("en")))
        player = MagicMock()
        sequencer.player = player
        sequencer.active_players = {player}

        sequencer.release_players()
        sequencer.pause(True)
        sequencer.cancel()

        assert sequencer.player is None
        player.pause.assert_not_called()
        player.stop.assert_not_called()


@pytest.fixture(autouse=True)
def _no_real_cancel(monkeypatch):
    monkeypatch.setattr(speech_sequencer, "asyncio_cancel_task", MagicMock())
