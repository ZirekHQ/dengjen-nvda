"""
Tests for the SynthDriver (addon/synthDrivers/dengjen_neural_voices/adapters/nvda/synth_driver.py):
construction, speech sequence handling, flush/cancel ordering, the settings
NVDA reads and writes through driver properties, and background voice loading
and switching.

Executes the real synth_driver.py under the stubs conftest.py installs, against
a fake on-disk voice and a fake backend. A voice that exists on disk but fails
to load (issue #69) must leave the previously active voice current and make
NVDA report a message instead of an error chime.
"""

import asyncio
import os
import struct
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import config
import pytest
import ui
from dengjen_neural_voices._config import DengjenConfig
from dengjen_neural_voices.adapters.nvda import (
    audio_players,
    rate_scale,
    speech_sequencer,
    speech_tasks,
)
from dengjen_neural_voices.const import FALLBACK_SPEAKER_NAME
from dengjen_neural_voices.domain import phrase_cache as phrase_cache_module
from dengjen_neural_voices.domain import tts_system
from dengjen_neural_voices.ports.tts_backend import (
    BackendUnavailableError,
    EngineRestartError,
    LoadedVoice,
    SynthOptions,
    VoiceLoadError,
)
from logHandler import log
from speech.commands import (
    BreakCommand,
    IndexCommand,
    LangChangeCommand,
    PitchCommand,
    RateCommand,
    VolumeCommand,
)

from tests.conftest import SYNTH_PKG_DIR, load_module_from_path
from tests.fake_tts_backend import FakeTTSBackend

driver_module = load_module_from_path(
    "dengjen_neural_voices.adapters.nvda.synth_driver",
    os.path.join(SYNTH_PKG_DIR, "adapters", "nvda", "synth_driver.py"),
    package="dengjen_neural_voices.adapters.nvda",
)

SynthDriver = driver_module.SynthDriver
SpeechTask = speech_tasks.SpeechTask
BreakTask = speech_tasks.BreakTask
IndexReachedTask = speech_tasks.IndexReachedTask
DoneSpeakingTask = speech_tasks.DoneSpeakingTask

VOICE_KEY = "en_US-test-medium"
SECTION = "dengjen_neural_voices"


def _index_command(index):
    cmd = IndexCommand()
    cmd.index = index
    return cmd


def _break_command(time_ms):
    cmd = BreakCommand()
    cmd.time = time_ms
    return cmd


def _lang_change_command(lang, is_default=False):
    cmd = LangChangeCommand()
    cmd.lang = lang
    cmd.isDefault = is_default
    return cmd


def _write_voice(voices_dir, key=VOICE_KEY):
    voice_dir = voices_dir / key
    voice_dir.mkdir(parents=True)
    (voice_dir / "config.json").write_text("{}", encoding="utf-8")
    return voice_dir


@pytest.fixture
def voices_dir(tmp_path, monkeypatch):
    """One fake voice on disk, wired in place of the real NVDA config dir."""
    monkeypatch.setattr(tts_system, "DENGJEN_VOICES_DIR", str(tmp_path))
    _write_voice(tmp_path)
    return tmp_path


@pytest.fixture
def configured_voice(voices_dir):
    """Point config at the on-disk voice, like a real NVDA profile would."""
    config.conf["speech"][SECTION].clear()
    config.conf["speech"][SECTION]["voice"] = VOICE_KEY
    return voices_dir


@pytest.fixture
def fake_backend(monkeypatch):
    backend = FakeTTSBackend()
    monkeypatch.setattr(driver_module, "_bootstrap_backend", lambda: backend)
    return backend


class GatedBackend(FakeTTSBackend):
    def __init__(self):
        super().__init__()
        self.release = threading.Event()

    def load_voice(self, config_path):
        assert self.release.wait(timeout=5), "load was never released"
        return super().load_voice(config_path)


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not met in time")


def wait_ready(driver):
    voice = driver.tts.speech_options.voice
    wait_until(lambda: driver._scaled_voice is voice)


@pytest.fixture
def driver(configured_voice, fake_backend):
    d = SynthDriver()
    wait_ready(d)
    yield d
    d.terminate()


def _first_player(driver):
    """Players are created on first speech, so create the current voice's now."""
    driver._sequencer.build_tasks(["hi"])
    return driver._sequencer.player


class TestConstruction:
    def test_loads_the_voice_on_disk(self, driver):
        assert [v.key for v in driver.voices] == [VOICE_KEY]

    def test_selects_the_configured_voice(self, driver):
        assert driver.tts.voice == VOICE_KEY

    def test_falls_back_to_first_voice_when_configured_voice_is_unknown(
        self, voices_dir, fake_backend
    ):
        config.conf["speech"][SECTION].clear()
        config.conf["speech"][SECTION]["voice"] = "does-not-exist"
        d = SynthDriver()
        try:
            assert d.tts.voice == VOICE_KEY
        finally:
            d.terminate()

    def test_available_voices_use_dash_separated_language_in_the_display_name(
        self, driver
    ):

        import languageHandler

        voice_id, display_name, lang = driver.availableVoices[VOICE_KEY]
        assert voice_id == VOICE_KEY
        expected_lang = languageHandler.normalizeLanguage(lang).replace("_", "-")
        assert f"({expected_lang})" in display_name

    def test_loads_voices_from_disk_only_once(
        self, configured_voice, fake_backend, monkeypatch
    ):
        """A previous version called load_all_voices_from_nvda_config_dir()
        twice back to back in __init__ for no reason."""
        real_load = driver_module.DengjenTextToSpeechSystem.load_all_voices_from_nvda_config_dir.__func__
        calls = []

        def counting_load(cls, backend):
            calls.append(1)
            return real_load(cls, backend)

        monkeypatch.setattr(
            driver_module.DengjenTextToSpeechSystem,
            "load_all_voices_from_nvda_config_dir",
            classmethod(counting_load),
        )
        d = SynthDriver()
        try:
            assert len(calls) == 1
        finally:
            d.terminate()

    def test_loads_without_an_audio_device(
        self, configured_voice, fake_backend, monkeypatch
    ):
        def no_device(_sample_rate):
            raise OSError("Couldn't open specified or default audio device")

        monkeypatch.setattr(audio_players, "create_wave_player", no_device)
        d = SynthDriver()
        try:
            assert d.tts is not None
            d.variant = d.variant
            d.spatial_audio = True
        finally:
            d.terminate()

    @pytest.mark.parametrize(
        "error", [BackendUnavailableError("no vcruntime"), OSError("spawn failed")]
    )
    def test_an_engine_that_cannot_start_fails_the_load(
        self, configured_voice, monkeypatch, error
    ):
        def _boom():
            raise error

        monkeypatch.setattr(driver_module, "_bootstrap_backend", _boom)

        with pytest.raises(driver_module.SynthUnavailableError) as raised:
            SynthDriver()

        assert raised.value.__cause__ is error

    def test_no_installed_voices_fails_the_load_and_stops_the_engine(
        self, fake_backend, monkeypatch
    ):
        monkeypatch.setattr(
            driver_module.DengjenTextToSpeechSystem,
            "load_all_voices_from_nvda_config_dir",
            classmethod(lambda cls, backend: []),
        )

        with pytest.raises(driver_module.SynthUnavailableError):
            SynthDriver()

        assert fake_backend.shutdown_calls == 1

    def test_a_failing_engine_shutdown_does_not_hide_the_failed_load(
        self, fake_backend, monkeypatch
    ):
        def _fail():
            raise BackendUnavailableError("terminate failed")

        monkeypatch.setattr(fake_backend, "shutdown", _fail)
        monkeypatch.setattr(
            driver_module.DengjenTextToSpeechSystem,
            "load_all_voices_from_nvda_config_dir",
            classmethod(lambda cls, backend: []),
        )

        with pytest.raises(driver_module.SynthUnavailableError):
            SynthDriver()

    def test_a_failure_after_the_engine_started_stops_the_engine(
        self, configured_voice, fake_backend, monkeypatch
    ):
        def _fail(*_args, **_kwargs):
            raise ValueError("bad voice list")

        monkeypatch.setattr(driver_module, "SpeechOptions", _fail)

        with pytest.raises(ValueError, match="bad voice list"):
            SynthDriver()

        assert fake_backend.shutdown_calls == 1

    def test_an_interrupt_while_starting_the_engine_is_not_wrapped(
        self, configured_voice, monkeypatch
    ):
        def _interrupt():
            raise KeyboardInterrupt

        monkeypatch.setattr(driver_module, "_bootstrap_backend", _interrupt)

        with pytest.raises(KeyboardInterrupt):
            SynthDriver()

    def test_loads_saved_settings_without_crash(
        self, monkeypatch, configured_voice, fake_backend
    ):
        """Simulate NVDA loadSettings calling setters when loading saved settings."""
        import synthDriverHandler

        orig_init = synthDriverHandler.SynthDriver.__init__

        def _init_with_load_settings(synth_self):
            orig_init(synth_self)
            # In NVDA, AutoPropertyObject.__init__ calls loadSettings(), which sets
            # supported settings from config before Dengjen's own __init__ body runs.
            synth_self._set_spatial_audio(True)
            synth_self._set_night_mode(True)

        monkeypatch.setattr(
            synthDriverHandler.SynthDriver, "__init__", _init_with_load_settings
        )

        d = SynthDriver()
        try:
            assert d.spatial_audio is True
            assert d.night_mode is True
            assert d.tts is not None
        finally:
            d.terminate()

    def test_set_spatial_audio_before_init_does_not_raise(self):
        """Calling _set_spatial_audio on an uninitialized instance must not raise."""
        d = SynthDriver.__new__(SynthDriver)
        d._set_spatial_audio(True)
        assert d.spatial_audio is True


class TestSpeechTask:
    def test_feeds_every_chunk_then_waits_for_the_player_to_drain(self, monkeypatch):
        calls = []

        async def run_inline(fn, *args):
            return fn(*args)

        class _Player:
            def feed(self, chunk):
                calls.append(("feed", chunk))

            def sync(self):
                calls.append(("sync",))

        async def _audio():
            yield b"one"
            yield b"two"

        monkeypatch.setattr(speech_tasks, "run_in_executor", run_inline)
        options = SimpleNamespace(
            voice=SimpleNamespace(key="voice", speaker=None),
            rate=50,
            volume=100,
            pitch=50,
            sentence_silence_ms=None,
        )
        task = SimpleNamespace(text="hi", speech_options=options, generate_audio=_audio)
        phrase_cache_module.phrase_cache.clear()

        asyncio.run(SpeechTask(task, _Player())())

        assert calls == [("feed", b"one"), ("feed", b"two"), ("sync",)]


class TestBuildSpeechTasks:
    """`SpeechSequencer.build_tasks` is where flush/cancel ordering bugs have
    historically shipped: pending text must be flushed into its own task
    before a command takes effect, and index callbacks must fire after
    every task that precedes them, never before."""

    def test_plain_text_becomes_a_single_speech_task_then_done(self, driver):
        tasks = driver._sequencer.build_tasks(["hello world"])
        assert [type(t) for t in tasks] == [SpeechTask, DoneSpeakingTask]

    def test_index_commands_alone_produce_no_speech_task(self, driver):
        tasks = driver._sequencer.build_tasks([_index_command(5)])
        assert [type(t) for t in tasks] == [IndexReachedTask, DoneSpeakingTask]
        assert tasks[0].index_list == [5]

    def test_flush_order_around_a_break_and_index_commands(self, driver):
        seq = [
            _index_command(1),
            "hello ",
            "world",
            _break_command(100),
            _index_command(2),
            "after break",
        ]
        tasks = driver._sequencer.build_tasks(seq)
        assert [type(t) for t in tasks] == [
            SpeechTask,
            BreakTask,
            SpeechTask,
            IndexReachedTask,
            DoneSpeakingTask,
        ]
        assert tasks[3].index_list == [1, 2]

    def test_every_speech_task_shares_the_drivers_loudness_memory(self, driver):
        first = driver._sequencer.build_tasks(["one"])[0]
        second = driver._sequencer.build_tasks(["two"])[0]

        assert first.loudness is not None
        assert first.loudness is second.loudness

    def test_command_flushes_pending_text_into_separate_tasks(self, driver):

        seq = [
            "hello ",
            "world",
            _lang_change_command("en_US", is_default=True),
            "more",
        ]
        tasks = driver._sequencer.build_tasks(seq)
        assert [type(t) for t in tasks] == [SpeechTask, SpeechTask, DoneSpeakingTask]

    def test_a_lone_empty_string_still_produces_a_speech_task(self, driver):
        """any(text_list) is False for [""] -- an empty string is a
        legitimate collected value, not "no text", and must still flush
        into a SpeechTask."""
        tasks = driver._sequencer.build_tasks([""])
        assert [type(t) for t in tasks] == [SpeechTask, DoneSpeakingTask]

    def test_inline_volume_and_pitch_change_the_speech_options(self, driver):
        volume = VolumeCommand()
        volume.newValue = 30
        pitch = PitchCommand()
        pitch.newValue = 70

        tasks = driver._sequencer.build_tasks(["a", volume, pitch, "b"])

        assert [type(t) for t in tasks] == [SpeechTask, SpeechTask, DoneSpeakingTask]
        assert (driver.tts.volume, driver.tts.pitch) == (30, 70)

    def test_a_lone_index_zero_still_produces_an_index_reached_task(self, driver):
        """any(index_command_list) is False for [0] -- index 0 is a
        legitimate index value, not "no index commands"."""
        tasks = driver._sequencer.build_tasks([_index_command(0)])
        assert [type(t) for t in tasks] == [IndexReachedTask, DoneSpeakingTask]
        assert tasks[0].index_list == [0]

    def test_a_mid_sequence_lang_change_switches_to_the_new_voices_player(
        self, configured_voice, fake_backend
    ):
        """A voice switched to mid-sequence (e.g. NVDA's language
        auto-detection) can have a different sample rate -- Kokoro's fixed
        24000Hz differs from Piper's common rates, so this regresses easily
        once both are installed. Each task must carry its own voice's
        player, and DoneSpeakingTask must wait on every player used."""
        second_voice_dir = _write_voice(configured_voice, key="fr_FR-test-medium")
        second_config_path = str(next(second_voice_dir.glob("*.json")))
        fake_backend.voices_by_config_path[second_config_path] = LoadedVoice(
            backend_voice_id="fake-remote-id-fr",
            supports_streaming_output=False,
            sample_rate=24000,
            speakers={},
            defaults=SynthOptions(
                speaker=None, length_scale=1.0, noise_scale=0.667, noise_w=0.8
            ),
        )
        driver = SynthDriver()
        try:
            first_player = _first_player(driver)
            seq = ["hello", _lang_change_command("fr_FR"), "bonjour"]

            tasks = driver._sequencer.build_tasks(seq)

            speech_tasks = [t for t in tasks if isinstance(t, SpeechTask)]
            assert len(speech_tasks) == 2
            assert speech_tasks[0].player is first_player
            second_player = driver._player_cache.players[24000]
            assert speech_tasks[1].player is second_player
            assert second_player is not first_player
            done_task = tasks[-1]
            assert isinstance(done_task, DoneSpeakingTask)
            assert set(done_task.players) == {first_player, second_player}
        finally:
            driver.terminate()

    def test_a_later_call_resyncs_the_player_after_a_restored_synthesis_context(
        self, configured_voice, fake_backend
    ):
        """create_synthesis_context() restores tts.speech_options (and thus
        .voice) once a speak() call exits, but nothing previously resynced
        the sequencer's player to match -- a later speak() call with no
        LangChangeCommand of its own kept using whichever player a prior
        mid-sequence switch left behind: a sample-rate mismatch produces
        audible distortion, not an exception."""
        second_voice_dir = _write_voice(configured_voice, key="fr_FR-test-medium")
        second_config_path = str(next(second_voice_dir.glob("*.json")))
        fake_backend.voices_by_config_path[second_config_path] = LoadedVoice(
            backend_voice_id="fake-remote-id-fr",
            supports_streaming_output=False,
            sample_rate=24000,
            speakers={},
            defaults=SynthOptions(
                speaker=None, length_scale=1.0, noise_scale=0.667, noise_w=0.8
            ),
        )
        driver = SynthDriver()
        try:
            first_player = _first_player(driver)

            with driver.tts.create_synthesis_context():
                driver._sequencer.build_tasks(
                    ["hello", _lang_change_command("fr_FR"), "bonjour"]
                )
            assert driver.tts.speech_options.voice.key == VOICE_KEY

            tasks = driver._sequencer.build_tasks(["hi again"])

            speech_task = next(t for t in tasks if isinstance(t, SpeechTask))
            assert speech_task.player is first_player
        finally:
            driver.terminate()

    def test_a_voice_switch_drops_the_previous_voices_cached_speaker(
        self, configured_voice, fake_backend
    ):
        second_voice_dir = _write_voice(configured_voice, key="fr_FR-test-medium")
        second_config_path = str(next(second_voice_dir.glob("*.json")))
        fake_backend.voices_by_config_path[second_config_path] = LoadedVoice(
            backend_voice_id="fake-remote-id-fr",
            supports_streaming_output=False,
            sample_rate=24000,
            speakers={},
            defaults=SynthOptions(
                speaker=None, length_scale=1.0, noise_scale=0.667, noise_w=0.8
            ),
        )
        driver = SynthDriver()
        try:
            driver._current_speaker = "english-speaker"

            with driver.tts.create_synthesis_context():
                tasks = driver._sequencer.build_tasks(
                    ["hello", _lang_change_command("fr_FR"), "bonjour"]
                )

            speakers = [t.speaker for t in tasks if isinstance(t, SpeechTask)]
            assert speakers[0] == "english-speaker"
            assert speakers[1] != "english-speaker"
            assert driver._current_speaker is None
        finally:
            driver.terminate()

    def test_structural_reading_uses_cached_speaker(self, driver):
        driver.structural_reading = True
        voice = driver.tts.speech_options.voice
        voice.is_multi_speaker = True
        voice.speaker_names = ["spk1", "spk2"]
        driver.speaker = "spk1"

        # Even if remote voice.speaker would raise, task building uses cached speaker
        # Set voice as having the property on its type or instance
        voice.__class__ = type(
            "MultiSpeakerVoice",
            (voice.__class__,),
            {
                "speaker": property(
                    lambda self: (_ for _ in ()).throw(RuntimeError("timeout"))
                )
            },
        )

        tasks = driver._sequencer.build_tasks(["hello (aside) world"])
        speech_tasks = [t for t in tasks if isinstance(t, SpeechTask)]
        assert len(speech_tasks) == 3
        assert speech_tasks[1].speaker == "spk2"

    def test_non_structural_reading_uses_cached_speaker(self, driver):
        driver.structural_reading = False
        voice = driver.tts.speech_options.voice
        driver.speaker = "spk1"

        voice.__class__ = type(
            "ExplodingVoice",
            (voice.__class__,),
            {
                "speaker": property(
                    lambda self: (_ for _ in ()).throw(RuntimeError("timeout"))
                )
            },
        )

        tasks = driver._sequencer.build_tasks(["hello world"])
        speech_tasks = [t for t in tasks if isinstance(t, SpeechTask)]
        assert len(speech_tasks) == 1
        assert speech_tasks[0].speaker == "spk1"


class TestPlayerCreation:
    @pytest.fixture
    def stereo_failing(self, monkeypatch):
        real = audio_players.create_wave_player

        def install(error):
            def create(sample_rate, channels=1):
                if channels != 1:
                    raise error
                return real(sample_rate)

            monkeypatch.setattr(audio_players, "create_wave_player", create)

        return install

    @pytest.mark.parametrize("error", [TypeError("no channels"), OSError("bad format")])
    def test_a_stereo_failure_falls_back_to_a_mono_player(
        self, driver, stereo_failing, error
    ):
        stereo_failing(error)
        driver.spatial_audio = True

        player = driver._player_cache.get(22050)

        assert driver.spatial_audio is False
        assert driver._player_cache.players[22050] is player

    def test_a_stereo_failure_reuses_the_existing_mono_player(
        self, driver, stereo_failing
    ):
        driver.spatial_audio = False
        mono = driver._player_cache.get(22050)
        stereo_failing(OSError("bad format"))
        driver.spatial_audio = True

        assert driver._player_cache.get(22050) is mono
        assert list(driver._player_cache.players.values()) == [mono]

    def test_a_mono_failure_is_not_swallowed(self, driver, monkeypatch):
        def create(sample_rate, channels=1):
            raise OSError("no device")

        monkeypatch.setattr(audio_players, "create_wave_player", create)

        with pytest.raises(OSError):
            driver._player_cache.get(22050)

    def test_a_stereo_failure_keeps_the_cached_phrases(
        self, driver, stereo_failing, monkeypatch
    ):
        driver.spatial_audio = True
        stereo_failing(OSError("bad format"))
        clear = MagicMock()
        monkeypatch.setattr(phrase_cache_module.phrase_cache, "clear", clear)

        driver._player_cache.get(22050)

        assert driver.spatial_audio is False
        clear.assert_not_called()

    def test_mono_and_stereo_players_are_kept_apart(self, driver):
        driver.spatial_audio = False
        mono = driver._player_cache.get(22050)
        driver.spatial_audio = True
        stereo = driver._player_cache.get(22050)

        assert stereo is not mono
        assert driver._player_cache.get(22050) is stereo
        driver.spatial_audio = False
        assert driver._player_cache.get(22050) is mono

    def test_a_volume_change_leaves_every_cached_player_at_full_volume(
        self, driver, monkeypatch
    ):
        created = []

        def create(_sample_rate, channels=1):
            created.append(MagicMock())
            return created[-1]

        monkeypatch.setattr(audio_players, "create_wave_player", create)
        driver._player_cache.get(16000)
        driver._player_cache.get(22050)

        driver.volume = 30

        for player in created:
            player.setVolume.assert_not_called()


class TestLifecycle:
    def test_speak_after_the_engine_is_gone_does_not_raise(self, driver):
        driver.tts = None

        driver.speak(["hello"])

    def test_speech_on_a_ready_voice_runs_at_once_and_is_kept_for_cancel(
        self, driver, monkeypatch
    ):
        started = []
        monkeypatch.setattr(
            speech_sequencer,
            "process_speech",
            lambda tasks: (
                started.append(tasks) or SimpleNamespace(result=lambda: "run")
            ),
        )

        driver.speak(["hello"])

        assert [[type(t) for t in tasks] for tasks in started] == [
            [SpeechTask, DoneSpeakingTask]
        ]
        assert driver._sequencer.current_task == "run"

    def test_a_reached_index_is_reported_to_nvda(self, driver):
        driver_module.synthIndexReached.notify.reset_mock()

        driver._on_index_reached(7)

        driver_module.synthIndexReached.notify.assert_called_once_with(
            synth=driver, index=7
        )

    def test_a_voice_with_no_known_speaker_uses_the_fallback_name(self, driver):
        driver._current_speaker = None

        speaker = driver._sequencer._active_speaker(
            SimpleNamespace(default_speaker=None)
        )

        assert speaker == FALLBACK_SPEAKER_NAME
        assert driver._current_speaker == FALLBACK_SPEAKER_NAME

    def test_cancel_stops_the_player(self, driver):
        _first_player(driver)
        driver._sequencer.player.stop = MagicMock()
        driver.cancel()
        driver._sequencer.player.stop.assert_called_once()

    def test_cancel_with_no_current_task_does_not_cancel_anything(
        self, driver, monkeypatch
    ):
        cancel_mock = MagicMock()
        monkeypatch.setattr(speech_sequencer, "asyncio_cancel_task", cancel_mock)
        driver.cancel()
        cancel_mock.assert_not_called()

    def test_cancel_cancels_the_current_task(self, driver, monkeypatch):
        cancel_mock = MagicMock()
        monkeypatch.setattr(speech_sequencer, "asyncio_cancel_task", cancel_mock)
        driver._sequencer.current_task = object()
        driver.cancel()
        cancel_mock.assert_called_once_with(driver._sequencer.current_task)

    def test_pause_delegates_to_the_player(self, driver):
        _first_player(driver)
        driver._sequencer.player.pause = MagicMock()
        driver.pause(True)
        driver._sequencer.player.pause.assert_called_once_with(True)

    def test_cancel_stops_every_player_from_a_mid_sequence_lang_change(
        self, configured_voice, fake_backend
    ):
        """cancel() must stop every player a just-built sequence might still
        be using, not just the sequencer's player -- build_tasks can leave
        that player pointing at a later voice than whichever task is
        actually mid-playback when cancel() fires."""
        second_voice_dir = _write_voice(configured_voice, key="fr_FR-test-medium")
        second_config_path = str(next(second_voice_dir.glob("*.json")))
        fake_backend.voices_by_config_path[second_config_path] = LoadedVoice(
            backend_voice_id="fake-remote-id-fr",
            supports_streaming_output=False,
            sample_rate=24000,
            speakers={},
            defaults=SynthOptions(
                speaker=None, length_scale=1.0, noise_scale=0.667, noise_w=0.8
            ),
        )
        driver = SynthDriver()
        try:
            first_player = _first_player(driver)
            driver._sequencer.build_tasks(
                ["hello", _lang_change_command("fr_FR"), "bonjour"]
            )
            second_player = driver._player_cache.players[24000]
            first_player.stop = MagicMock()
            second_player.stop = MagicMock()

            driver.cancel()

            first_player.stop.assert_called_once()
            second_player.stop.assert_called_once()
        finally:
            driver.terminate()

    def test_pause_pauses_every_player_from_a_mid_sequence_lang_change(
        self, configured_voice, fake_backend
    ):
        second_voice_dir = _write_voice(configured_voice, key="fr_FR-test-medium")
        second_config_path = str(next(second_voice_dir.glob("*.json")))
        fake_backend.voices_by_config_path[second_config_path] = LoadedVoice(
            backend_voice_id="fake-remote-id-fr",
            supports_streaming_output=False,
            sample_rate=24000,
            speakers={},
            defaults=SynthOptions(
                speaker=None, length_scale=1.0, noise_scale=0.667, noise_w=0.8
            ),
        )
        driver = SynthDriver()
        try:
            first_player = _first_player(driver)
            driver._sequencer.build_tasks(
                ["hello", _lang_change_command("fr_FR"), "bonjour"]
            )
            second_player = driver._player_cache.players[24000]
            first_player.pause = MagicMock()
            second_player.pause = MagicMock()

            driver.pause(True)

            first_player.pause.assert_called_once_with(True)
            second_player.pause.assert_called_once_with(True)
        finally:
            driver.terminate()

    def test_terminate_closes_every_player_and_clears_them(self, driver):
        extra_player = MagicMock()
        driver._player_cache.players["extra"] = extra_player
        real_player = _first_player(driver)
        real_player.close = MagicMock()
        driver.terminate()
        real_player.close.assert_called_once()
        extra_player.close.assert_called_once()
        assert driver._player_cache.players == {}


class TestProcessSpeechSequence:
    """_process_speech_sequence's own per-task error/cancellation handling
    (addon/synthDrivers/dengjen_neural_voices/adapters/nvda/speech_tasks.py)."""

    def test_runs_every_task_in_order_one_at_a_time(self):
        ran = []
        active = 0
        max_active = 0

        def make_task(n):
            async def task():
                nonlocal active, max_active
                active += 1
                max_active = max(max_active, active)
                await asyncio.sleep(0)
                ran.append(n)
                active -= 1

            return task

        asyncio.run(
            speech_tasks._process_speech_sequence([make_task(i) for i in range(3)])
        )
        assert ran == [0, 1, 2]

        assert max_active == 1

    def test_stops_and_debug_logs_on_cancellation(self, monkeypatch):
        ran = []

        async def cancels():
            raise asyncio.CancelledError()

        async def never_runs():
            ran.append("should not run")

        debug_mock = MagicMock()
        monkeypatch.setattr(driver_module.log, "debug", debug_mock)

        asyncio.run(speech_tasks._process_speech_sequence([cancels, never_runs]))

        assert ran == []
        debug_mock.assert_called_once()
        assert "Canceled" in debug_mock.call_args.args[0]

    def test_stops_and_exception_logs_on_a_task_error(self, monkeypatch):
        ran = []

        async def blows_up():
            raise ValueError("boom")

        async def never_runs():
            ran.append("should not run")

        exception_mock = MagicMock()
        monkeypatch.setattr(driver_module.log, "exception", exception_mock)
        # nvda_stubs aliases CancelledError to the builtin Exception (so a plain
        # raise can stand in for a real cancellation); narrow it back to the real
        # type here so a ValueError can reach the generic-exception branch under test.
        monkeypatch.setattr(speech_tasks, "CancelledError", asyncio.CancelledError)

        asyncio.run(speech_tasks._process_speech_sequence([blows_up, never_runs]))

        assert ran == []
        exception_mock.assert_called_once()

    def test_a_task_error_still_runs_the_index_and_done_notifications(
        self, monkeypatch
    ):
        ran = []

        async def blows_up():
            raise ValueError("boom")

        class _Index:
            async def __call__(self):
                ran.append("index")

        class _Done:
            async def __call__(self):
                ran.append("done")

        monkeypatch.setattr(speech_tasks, "IndexReachedTask", _Index)
        monkeypatch.setattr(speech_tasks, "DoneSpeakingTask", _Done)
        monkeypatch.setattr(driver_module.log, "exception", MagicMock())
        monkeypatch.setattr(speech_tasks, "CancelledError", asyncio.CancelledError)

        asyncio.run(
            speech_tasks._process_speech_sequence([blows_up, _Index(), _Done()])
        )

        assert ran == ["index", "done"]

    def test_a_lost_engine_is_reported_once_by_the_task_that_hit_it(self, monkeypatch):
        lost = []

        class _Task:
            on_engine_lost = staticmethod(lambda: lost.append("lost"))

            async def __call__(self):
                raise EngineRestartError("gone")

        async def never_runs():
            lost.append("should not run")

        monkeypatch.setattr(driver_module.log, "exception", MagicMock())
        monkeypatch.setattr(speech_tasks, "CancelledError", asyncio.CancelledError)

        asyncio.run(speech_tasks._process_speech_sequence([_Task(), never_runs]))

        assert lost == ["lost"]

    def test_an_ordinary_task_error_does_not_report_a_lost_engine(self, monkeypatch):
        lost = []

        class _Task:
            on_engine_lost = staticmethod(lambda: lost.append("lost"))

            async def __call__(self):
                raise ValueError("boom")

        monkeypatch.setattr(driver_module.log, "exception", MagicMock())
        monkeypatch.setattr(speech_tasks, "CancelledError", asyncio.CancelledError)

        asyncio.run(speech_tasks._process_speech_sequence([_Task()]))

        assert lost == []

    def test_a_lost_engine_on_a_task_without_a_handler_does_not_raise(
        self, monkeypatch
    ):
        class _Task:
            async def __call__(self):
                raise EngineRestartError("gone")

        monkeypatch.setattr(driver_module.log, "exception", MagicMock())
        monkeypatch.setattr(speech_tasks, "CancelledError", asyncio.CancelledError)

        asyncio.run(speech_tasks._process_speech_sequence([_Task()]))


class TestLostEngineFallsBackToAnotherSynth:
    @pytest.fixture
    def fallback(self, monkeypatch):
        fallback = MagicMock(return_value=True)
        monkeypatch.setattr(driver_module, "findAndSetNextSynth", fallback)
        return fallback

    def test_the_active_synth_hands_nvda_the_next_synth(
        self, driver, fallback, monkeypatch
    ):
        monkeypatch.setattr(driver_module, "getSynth", lambda: driver)

        driver._on_engine_lost()

        fallback.assert_called_once_with("dengjen_neural_voices")

    def test_a_synth_that_is_no_longer_active_leaves_nvda_alone(
        self, driver, fallback, monkeypatch
    ):
        monkeypatch.setattr(driver_module, "getSynth", lambda: object())

        driver._on_engine_lost()

        fallback.assert_not_called()

    def test_a_terminated_synth_leaves_nvda_alone(self, driver, fallback, monkeypatch):
        monkeypatch.setattr(driver_module, "getSynth", lambda: driver)
        driver.terminate()

        driver._on_engine_lost()

        fallback.assert_not_called()

    def test_the_driver_gives_every_speech_task_its_handler(self, driver):
        task = driver._sequencer.build_tasks(["hi"])[0]

        assert task.on_engine_lost == driver._on_engine_lost


class TestSettings:
    """These only work because conftest's _AutoPropertyMeta wires _get_x/
    _set_x pairs into a real `x` property, matching what NVDA's
    AutoPropertyObject does for the driver at runtime."""

    @pytest.mark.parametrize(
        "setting, field",
        [
            ("_set_night_mode", "night_mode"),
            ("_set_normalize_audio", "normalize"),
            ("_set_structural_reading", "structural_reading"),
        ],
    )
    def test_each_audio_setting_reaches_its_own_task_effect(
        self, driver, setting, field
    ):
        getattr(driver, setting)(True)

        effects = driver._task_effects()

        switched_on = [
            name
            for name in ("normalize", "night_mode", "structural_reading")
            if getattr(effects, name)
        ]
        assert switched_on == [field]
        assert (effects.spatial_audio, effects.pan) == (False, 0.0)

    def test_every_audio_setting_starts_off(self, driver):
        assert (
            driver.night_mode,
            driver.normalize_audio,
            driver.spatial_audio,
            driver.structural_reading,
            driver.sentence_pause,
        ) == (False, False, False, False, 0)

    @pytest.mark.parametrize(
        "setting", ["night_mode", "normalize_audio", "spatial_audio"]
    )
    def test_a_rendering_setting_change_clears_the_cached_phrases(
        self, driver, monkeypatch, setting
    ):
        clear = MagicMock()
        monkeypatch.setattr(phrase_cache_module.phrase_cache, "clear", clear)

        setattr(driver, setting, True)

        clear.assert_called_once_with()

    def test_a_structural_reading_change_keeps_the_cached_phrases(
        self, driver, monkeypatch
    ):
        clear = MagicMock()
        monkeypatch.setattr(phrase_cache_module.phrase_cache, "clear", clear)

        driver.structural_reading = True

        clear.assert_not_called()

    @pytest.mark.parametrize(
        "setting",
        ["night_mode", "normalize_audio", "spatial_audio", "structural_reading"],
    )
    def test_a_switch_stores_a_true_or_false_value(self, driver, setting):
        setattr(driver, setting, 1)
        assert getattr(driver, setting) is True

        setattr(driver, setting, "")
        assert getattr(driver, setting) is False

    @pytest.mark.parametrize(
        ("value", "stored", "silence_ms"),
        [(150, 100, 500), (-5, 0, None), ("30", 30, 150), (12.9, 12, 60)],
    )
    def test_the_sentence_pause_is_clamped_to_a_whole_percent(
        self, driver, value, stored, silence_ms
    ):
        driver.sentence_pause = value

        assert driver.sentence_pause == stored
        assert driver.tts.speech_options.sentence_silence_ms == silence_ms

    def test_spatial_audio_takes_the_focus_pan(self, driver, monkeypatch):
        monkeypatch.setattr(driver_module, "focus_pan", lambda: 0.3)
        driver._set_spatial_audio(True)

        effects = driver._task_effects()

        assert (effects.spatial_audio, effects.pan) == (True, 0.3)

    def test_rate_round_trips_through_percent_param(self, driver):
        driver.rate = 0
        assert driver.rate == 0
        driver.rate = 100
        assert driver.rate == 100

    def test_volume_round_trips_without_touching_the_player_gain(self, driver):
        _first_player(driver)
        driver._sequencer.player.setVolume = MagicMock()
        driver.volume = 42
        assert driver.volume == 42
        driver._sequencer.player.setVolume.assert_not_called()

    def test_a_player_created_after_a_volume_change_stays_at_full_volume(
        self, driver, monkeypatch
    ):
        driver.volume = 42
        created = MagicMock()
        monkeypatch.setattr(audio_players, "create_wave_player", lambda _rate: created)
        driver._player_cache.get(12345)
        created.setVolume.assert_not_called()

    def test_pitch_round_trips(self, driver):
        driver.pitch = 60
        assert driver.pitch == 60

    def test_speaker_defaults_to_fallback_for_a_single_speaker_voice(self, driver):
        assert driver.speaker == FALLBACK_SPEAKER_NAME

    def test_noise_scale_defaults_to_fifty(self, driver):
        assert driver.noise_scale == 50

    def test_noise_scale_round_trips_through_the_engine(self, driver):
        driver.noise_scale = 75
        assert driver.noise_scale == 75

    def test_noise_scale_reapplies_an_unchanged_value(self, driver, fake_backend):
        driver.noise_scale = 75
        fake_backend.set_synth_options_calls.clear()
        driver.noise_scale = 75
        assert len(fake_backend.set_synth_options_calls) == 1

    def test_length_scale_defaults_to_fifty(self, driver):
        assert driver.length_scale == 50

    def test_length_scale_round_trips_through_the_engine(self, driver):
        driver.length_scale = 75
        assert driver.length_scale == 75

    def test_length_scale_reapplies_an_unchanged_value(self, driver, fake_backend):
        driver.length_scale = 75
        fake_backend.set_synth_options_calls.clear()
        driver.length_scale = 75
        assert len(fake_backend.set_synth_options_calls) == 1

    def test_noise_w_defaults_to_fifty(self, driver):
        assert driver.noise_w == 50

    def test_noise_w_round_trips_through_the_engine(self, driver):
        driver.noise_w = 75
        assert driver.noise_w == 75

    def test_noise_w_skips_reapplying_an_unchanged_value(self, driver, fake_backend):

        driver.noise_w = 75
        fake_backend.set_synth_options_calls.clear()
        driver.noise_w = 75
        assert fake_backend.set_synth_options_calls == []

    def test_switching_variant_reapplies_scale_settings(self, driver, fake_backend):

        driver.noise_scale = 75
        fake_backend.set_synth_options_calls.clear()
        driver.variant = driver.variant
        calls = [kwargs for _, kwargs in fake_backend.set_synth_options_calls]
        assert any("noise_scale" in kwargs for kwargs in calls)

    def test_switching_variant_reapplies_noise_w_even_when_the_cached_value_is_unchanged(
        self, driver, fake_backend
    ):

        driver.noise_w = 75
        fake_backend.set_synth_options_calls.clear()
        driver.variant = driver.variant
        calls = [kwargs for _, kwargs in fake_backend.set_synth_options_calls]
        assert any("noise_w" in kwargs for kwargs in calls)


class _FakeVoiceInfo:
    """Stand-in for synthDriverHandler.VoiceInfo -- only .displayName is used."""

    def __init__(self, display_name):
        self.displayName = display_name


@pytest.fixture(autouse=True)
def _reset_mocks():
    ui.message.reset_mock()
    log.exception.reset_mock()
    yield


class TestEngineLostMidSession:
    """Setters swallow BackendError and log it instead of raising, so NVDA's
    loadSettings() cannot fail when the engine is gone."""

    @pytest.fixture
    def dead_engine(self, driver, fake_backend):
        fake_backend.raise_on_set_synth_options(VoiceLoadError("engine gone"))
        return driver

    def test_reapplying_the_voice_does_not_raise(self, dead_engine):
        dead_engine.voice = dead_engine.voice

    def test_switching_variant_does_not_raise(self, dead_engine):
        dead_engine.variant = dead_engine.variant

    @pytest.mark.parametrize("name", ["noise_scale", "length_scale", "noise_w"])
    def test_moving_a_scale_slider_does_not_raise(self, dead_engine, name):
        setattr(dead_engine, name, 60)

    def test_setting_the_speaker_does_not_raise(self, driver, monkeypatch):
        def fail(_self, _value):
            raise VoiceLoadError("engine gone")

        monkeypatch.setattr(
            type(driver.tts), "speaker", property(lambda _self: "x", fail)
        )
        driver.speaker = "anyone"
        assert DengjenConfig[driver.voice]["speaker"] == "anyone"

    def test_the_slider_value_is_kept_for_when_the_engine_returns(self, dead_engine):
        dead_engine.noise_scale = 60
        assert dead_engine.noise_scale == 60

    def test_the_failure_is_logged(self, dead_engine):
        log.exception.reset_mock()
        dead_engine.noise_scale = 60
        log.exception.assert_called_once()


@pytest.fixture
def kokoro_voice_dir(tmp_path, monkeypatch):
    """A second, Kokoro-shaped voice directory alongside the Piper one."""
    kokoro_dir = tmp_path / "kokoro"
    monkeypatch.setattr(tts_system, "DENGJEN_KOKORO_VOICES_DIR", str(kokoro_dir))
    voice_dir = kokoro_dir / "kokoro-multilingual"
    voice_dir.mkdir(parents=True)
    (voice_dir / "config.json").write_text("{}", encoding="utf-8")
    (voice_dir / "voice.json").write_text(
        '{"model_type": "kokoro", "name": "Kokoro", "language": "en"}',
        encoding="utf-8",
    )
    return kokoro_dir


class TestConstructionWithAKokoroVoicePresent:
    def test_does_not_crash_building_the_voice_list(
        self, configured_voice, kokoro_voice_dir, fake_backend
    ):
        d = SynthDriver()
        try:
            assert sorted(d.availableVoices) == sorted(
                [VOICE_KEY, "kokoro-multilingual"]
            )
        finally:
            d.terminate()


class TestSpeechTaskExecution:
    @pytest.fixture(autouse=True)
    def clean_cache(self, monkeypatch):
        phrase_cache = phrase_cache_module.phrase_cache
        phrase_cache.clear()

        async def _fake_run_in_executor(func, *args, **kwargs):
            return func(*args, **kwargs)

        monkeypatch.setattr(speech_tasks, "run_in_executor", _fake_run_in_executor)

        yield
        phrase_cache.clear()

    def _make_mock_task(self, text="hello world", chunks=None):
        if chunks is None:
            # 2 chunks of 16-bit PCM (e.g. 4 samples each, 8 bytes each)
            chunks = [
                b"\x00\x10\x00\x20\x00\x10\x00\x20",
                b"\x00\x05\x00\x15\x00\x05\x00\x15",
            ]

        async def _gen():
            for c in chunks:
                yield c

        mock_task = MagicMock()
        mock_task.text = text
        mock_task.generate_audio = _gen

        options = MagicMock()
        options.rate = 50
        options.volume = 100
        options.pitch = 50
        options.sentence_silence_ms = 0

        voice = MagicMock()
        voice.key = "en_US-test-voice"
        voice.speaker = "default_spk"
        options.voice = voice

        mock_task.speech_options = options
        return mock_task

    def test_plain_stream_plays_chunks_and_caches(self):
        phrase_cache = phrase_cache_module.phrase_cache
        mock_task = self._make_mock_task()
        mock_player = MagicMock()

        task = SpeechTask(mock_task, mock_player)
        asyncio.run(task())

        assert mock_player.feed.call_count == 2
        assert mock_player.sync.call_count == 1

        cached = phrase_cache.get(
            "hello world", "en_US-test-voice", 50, 100, 50, speaker="default_spk"
        )
        assert cached is not None
        assert len(cached) == 2

    def test_cache_hit_plays_cached_chunks_directly(self):
        phrase_cache = phrase_cache_module.phrase_cache
        mock_task = self._make_mock_task()
        mock_player = MagicMock()

        phrase_cache.put(
            "hello world",
            "en_US-test-voice",
            50,
            100,
            50,
            False,
            False,
            [b"cached_chunk_1", b"cached_chunk_2"],
            speaker="default_spk",
        )

        task = SpeechTask(mock_task, mock_player)
        asyncio.run(task())

        mock_player.feed.assert_any_call(b"cached_chunk_1")
        mock_player.feed.assert_any_call(b"cached_chunk_2")
        assert mock_player.sync.call_count == 1

    def test_audio_processing_options_applied(self):
        phrase_cache = phrase_cache_module.phrase_cache
        mock_task = self._make_mock_task()
        mock_player = MagicMock()

        task = SpeechTask(
            mock_task,
            mock_player,
            normalize=True,
            night_mode=True,
            spatial_audio=True,
            pan=0.5,
        )
        asyncio.run(task())

        assert mock_player.feed.called
        assert mock_player.sync.called

        # Spatial audio is not cached
        cached = phrase_cache.get("hello world", "en_US-test-voice", 50, 100, 50)
        assert cached is None

    def test_say_all_normalizes_newlines_and_sentence_silence(self, monkeypatch):
        from speech import sayAll

        monkeypatch.setattr(sayAll.SayAllHandler, "isRunning", lambda: True)

        mock_task = self._make_mock_task(text="line 1\nline 2\nline 3")
        mock_player = MagicMock()

        task = SpeechTask(mock_task, mock_player)
        asyncio.run(task())

        assert mock_task.text == "line 1 line 2 line 3"
        assert mock_task.speech_options.sentence_silence_ms == 50

    def test_speaker_switching_and_restoration(self):
        mock_task = self._make_mock_task()
        voice = mock_task.speech_options.voice
        voice.speaker = "speaker_a"
        mock_player = MagicMock()

        speakers_during_stream = []

        async def _gen():
            speakers_during_stream.append(voice.speaker)
            yield b"\x00\x10\x00\x20"

        mock_task.generate_audio = _gen

        task = SpeechTask(mock_task, mock_player, speaker="speaker_b")
        asyncio.run(task())

        assert speakers_during_stream == ["speaker_b"]
        assert voice.speaker == "speaker_a"

    def test_speaker_switching_handles_exception(self, monkeypatch):
        mock_task = self._make_mock_task()

        class BadVoice:
            key = "en_US-test-voice"

            @property
            def speaker(self):
                return "orig"

            @speaker.setter
            def speaker(self, val):
                raise ValueError("cannot change speaker")

        mock_task.speech_options.voice = BadVoice()
        mock_player = MagicMock()

        debug_mock = MagicMock()
        monkeypatch.setattr(driver_module.log, "debug", debug_mock)

        task = SpeechTask(mock_task, mock_player, speaker="new_speaker")
        asyncio.run(task())

        assert debug_mock.called
        assert mock_player.feed.called
        phrase_cache = phrase_cache_module.phrase_cache
        assert (
            phrase_cache.get(
                "hello world", "en_US-test-voice", 50, 100, 50, speaker="new_speaker"
            )
            is None
        )


class TestStartupPreload:
    @pytest.fixture
    def fake_backend(self, monkeypatch):
        backend = GatedBackend()
        monkeypatch.setattr(driver_module, "_bootstrap_backend", lambda: backend)
        return backend

    @pytest.fixture
    def pending_driver(self, configured_voice, fake_backend):
        d = SynthDriver()
        yield d
        fake_backend.release.set()
        d.terminate()

    def test_construction_does_not_wait_for_the_model(self, pending_driver):
        assert pending_driver.tts is not None
        assert not pending_driver.tts.speech_options.voice.is_loaded

    def test_speech_waits_for_the_load_then_plays(self, pending_driver, fake_backend):
        spoken = []
        pending_driver._sequencer.speak_now = spoken.append

        pending_driver.speak(["hi"])

        assert spoken == []
        fake_backend.release.set()
        wait_until(lambda: spoken == [["hi"]])

    def test_the_latest_deferred_utterance_wins(self, pending_driver, fake_backend):
        spoken = []
        pending_driver._sequencer.speak_now = spoken.append

        pending_driver.speak(["a"])
        pending_driver.speak(["b"])
        fake_backend.release.set()
        wait_ready(pending_driver)

        assert spoken == [["b"]]

    def test_cancel_drops_a_deferred_utterance(self, pending_driver, fake_backend):
        spoken = []
        pending_driver._sequencer.speak_now = spoken.append

        pending_driver.speak(["stale"])
        pending_driver.cancel()
        fake_backend.release.set()
        wait_ready(pending_driver)

        assert spoken == []

    def test_sliders_set_before_the_load_are_applied_after_it(
        self, pending_driver, fake_backend
    ):
        pending_driver.noise_scale = 30

        assert fake_backend.set_synth_options_calls == []
        fake_backend.release.set()
        wait_ready(pending_driver)
        assert fake_backend.set_synth_options_calls != []
        assert pending_driver.noise_scale == 30

    def test_rate_set_before_the_load_splits_once_the_voice_is_loaded(
        self, pending_driver, fake_backend
    ):
        pending_driver.rate = 100

        assert pending_driver.rate == 100
        assert pending_driver.tts.rate == 28
        fake_backend.release.set()
        wait_ready(pending_driver)
        assert pending_driver.tts.rate == 28
        assert pending_driver.tts.speech_options.voice.length_scale == pytest.approx(
            0.75
        )

    def test_speaker_set_before_the_load_is_kept_without_a_backend_call(
        self, pending_driver, fake_backend
    ):
        pending_driver.speaker = "alice"

        assert fake_backend.get_synth_options_calls == []
        assert pending_driver._current_speaker == "alice"

    def test_available_speakers_is_empty_until_loaded(self, pending_driver):
        assert pending_driver.availableSpeakers == {}

    def test_terminate_during_a_load_leaves_the_late_callback_inert(
        self, pending_driver, fake_backend
    ):
        spoken = []
        pending_driver._sequencer.speak_now = spoken.append
        pending_driver.speak(["x"])
        voice = pending_driver.tts.speech_options.voice

        pending_driver.terminate()
        fake_backend.release.set()
        done = threading.Event()
        voice.begin_load().add_done_callback(lambda _f: done.set())
        assert done.wait(timeout=5)

        assert spoken == []


class TestFailedStartupLoad:
    def test_the_next_utterance_retries_the_load(self, configured_voice, fake_backend):
        fake_backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        d = SynthDriver()
        wait_until(lambda: log.exception.called)
        fake_backend.raise_on_load_voice(None)
        spoken = []
        d._sequencer.speak_now = spoken.append

        d.speak(["again"])

        wait_until(lambda: spoken == [["again"]])
        ui.message.assert_not_called()
        d.terminate()

    def test_a_dropped_utterance_still_tells_nvda_speech_is_done(
        self, configured_voice, fake_backend
    ):
        fake_backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        d = SynthDriver()
        wait_until(lambda: log.exception.called)
        driver_module.synthDoneSpeaking.notify.reset_mock()

        d.speak(["lost"])

        wait_until(lambda: driver_module.synthDoneSpeaking.notify.called)
        d.terminate()


class TestStartupLoadFallsBackToAnotherSynth:
    @pytest.fixture
    def fallback(self, monkeypatch):
        fallback = MagicMock(return_value=True)
        monkeypatch.setattr(driver_module, "findAndSetNextSynth", fallback)
        return fallback

    @pytest.fixture
    def gated_backend(self, monkeypatch):
        backend = GatedBackend()
        monkeypatch.setattr(driver_module, "_bootstrap_backend", lambda: backend)
        return backend

    def test_a_failed_startup_load_hands_nvda_the_next_synth(
        self, configured_voice, gated_backend, fallback, monkeypatch
    ):
        gated_backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        d = SynthDriver()
        monkeypatch.setattr(driver_module, "getSynth", lambda: d)
        gated_backend.release.set()

        wait_until(lambda: fallback.called)

        fallback.assert_called_once_with("dengjen_neural_voices")
        d.terminate()

    def test_a_driver_nvda_already_replaced_does_not_switch_again(
        self, configured_voice, fake_backend, fallback
    ):
        fake_backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        d = SynthDriver()

        wait_until(lambda: log.exception.called)

        fallback.assert_not_called()
        d.terminate()

    def test_a_successful_startup_load_keeps_the_synth(
        self, configured_voice, fake_backend, fallback, monkeypatch
    ):
        d = SynthDriver()
        monkeypatch.setattr(driver_module, "getSynth", lambda: d)
        wait_ready(d)

        fallback.assert_not_called()
        d.terminate()

    def test_a_failed_retry_on_speech_keeps_the_synth(
        self, configured_voice, fake_backend, fallback
    ):
        fake_backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        d = SynthDriver()
        wait_until(lambda: log.exception.called)
        log.exception.reset_mock()

        d.speak(["again"])

        wait_until(lambda: log.exception.called)
        fallback.assert_not_called()
        d.terminate()


class TestStartupLoadRefreshesTheSpeechSettings:
    def test_the_gui_is_refreshed_and_stale_choices_dropped_when_the_voice_loads(
        self, configured_voice, monkeypatch
    ):
        backend = GatedBackend()
        monkeypatch.setattr(driver_module, "_bootstrap_backend", lambda: backend)
        refreshed = []
        monkeypatch.setattr(
            driver_module,
            "update_displaied_params_on_voice_change",
            lambda synth: refreshed.append(synth),
        )
        d = SynthDriver()
        d._availableSpeakers = {}
        backend.release.set()

        wait_until(lambda: refreshed)

        assert refreshed == [d]
        assert not hasattr(d, "_availableSpeakers")
        d.terminate()

    def test_a_gui_refresh_failure_does_not_stop_the_voice_becoming_ready(
        self, configured_voice, fake_backend, monkeypatch
    ):
        def explode(synth):
            raise RuntimeError("no dialog")

        monkeypatch.setattr(
            driver_module, "update_displaied_params_on_voice_change", explode
        )
        d = SynthDriver()

        wait_ready(d)

        d.terminate()


OTHER_KEY = "en_US-other-medium"


FRENCH_KEY = "fr_FR-durand-medium"
THIRD_KEY = "en_US-third-medium"
FAST_KEY = "en_US-test+RT-medium"


@pytest.fixture
def second_voice(voices_dir):
    _write_voice(voices_dir, OTHER_KEY)
    _write_voice(voices_dir, THIRD_KEY)
    _write_voice(voices_dir, FRENCH_KEY)
    _write_voice(voices_dir, FAST_KEY)


class TestVoiceSwitch:
    @pytest.fixture
    def fake_backend(self, monkeypatch):
        backend = GatedBackend()
        backend.release.set()
        monkeypatch.setattr(driver_module, "_bootstrap_backend", lambda: backend)
        return backend

    @pytest.fixture
    def switch_driver(self, second_voice, configured_voice, fake_backend):
        d = SynthDriver()
        wait_ready(d)
        d.availableVoices = {
            key: _FakeVoiceInfo(f"{key} (en-US)") for key in d.availableVoices
        }
        d._voice_switch.selected = VOICE_KEY
        yield d
        fake_backend.release.set()
        d.terminate()

    def test_switch_returns_before_the_new_voice_loads(
        self, switch_driver, fake_backend
    ):
        fake_backend.release.clear()

        switch_driver._set_voice(OTHER_KEY)

        assert switch_driver._voice_switch.selected == OTHER_KEY
        assert switch_driver.tts.voice == OTHER_KEY
        assert not switch_driver.tts.speech_options.voice.is_loaded

    def test_switch_completes_once_loaded(self, switch_driver, fake_backend):
        fake_backend.release.clear()
        switch_driver._set_voice(OTHER_KEY)

        fake_backend.release.set()
        wait_ready(switch_driver)

        assert switch_driver.tts.voice == OTHER_KEY
        ui.message.assert_not_called()

    def test_speech_during_a_switch_waits_for_the_new_voice(
        self, switch_driver, fake_backend
    ):
        spoken = []
        switch_driver._sequencer.speak_now = spoken.append
        fake_backend.release.clear()
        switch_driver._set_voice(OTHER_KEY)

        switch_driver.speak(["hello"])

        assert spoken == []
        fake_backend.release.set()
        wait_until(lambda: spoken == [["hello"]])
        assert switch_driver.tts.voice == OTHER_KEY

    def test_failed_load_restores_the_previous_voice_and_reports(
        self, switch_driver, fake_backend
    ):
        fake_backend.raise_on_load_voice(VoiceLoadError("corrupt"))

        switch_driver._set_voice(OTHER_KEY)

        wait_until(lambda: ui.message.called)
        assert switch_driver._voice_switch.selected == VOICE_KEY
        assert switch_driver.tts.voice == VOICE_KEY
        (message,), _ = ui.message.call_args
        assert switch_driver.availableVoices[OTHER_KEY].displayName in message
        log.exception.assert_called()

    def test_unknown_voice_falls_back_to_the_first_available(self, switch_driver):
        switch_driver._set_voice("does-not-exist")

        first = next(iter(switch_driver.availableVoices))
        assert switch_driver._voice_switch.selected == first

    def test_a_superseded_switch_applies_and_reverts_nothing(
        self, switch_driver, fake_backend
    ):
        switch = switch_driver._voice_switch
        switch._finish_switch = MagicMock()
        switch._revert_switch = MagicMock()
        fake_backend.release.clear()
        switch_driver._set_voice(OTHER_KEY)
        slow = switch_driver.tts.speech_options.voice

        switch_driver._set_voice(VOICE_KEY)
        fake_backend.release.set()
        done = threading.Event()
        slow.begin_load().add_done_callback(lambda _f: done.set())
        assert done.wait(timeout=5)

        assert switch._finish_switch.call_args_list == [call(VOICE_KEY)]
        switch._revert_switch.assert_not_called()
        assert switch_driver.tts.voice == VOICE_KEY

    def test_variant_before_the_load_does_not_block(self, switch_driver, fake_backend):
        fake_backend.release.clear()
        switch_driver._set_voice(OTHER_KEY)

        started = time.monotonic()
        switch_driver.variant = "standard"

        assert time.monotonic() - started < 1
        assert switch_driver.tts.voice == OTHER_KEY

    def test_fast_variant_switch_returns_before_its_voice_loads(
        self, switch_driver, fake_backend
    ):
        fake_backend.release.clear()

        switch_driver.variant = "fast"

        assert switch_driver.tts.voice == FAST_KEY
        assert not switch_driver.tts.speech_options.voice.is_loaded
        fake_backend.release.set()
        wait_ready(switch_driver)
        ui.message.assert_not_called()

    def test_failed_variant_load_restores_the_previous_voice_and_reports(
        self, switch_driver, fake_backend
    ):
        fake_backend.raise_on_load_voice(VoiceLoadError("corrupt"))

        switch_driver.variant = "fast"

        wait_until(lambda: ui.message.called)
        assert switch_driver.tts.voice == VOICE_KEY
        log.exception.assert_called()

    def test_a_failed_second_switch_reverts_to_the_last_loaded_voice(
        self, switch_driver, fake_backend
    ):
        fake_backend.release.clear()
        switch_driver._set_voice(OTHER_KEY)
        switch_driver._set_voice(THIRD_KEY)

        fake_backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        fake_backend.release.set()

        wait_until(lambda: ui.message.called)
        assert switch_driver.tts.voice == VOICE_KEY
        assert switch_driver._voice_switch.selected == VOICE_KEY

    def test_speech_waits_for_a_switch_back_to_a_loaded_voice(
        self, switch_driver, fake_backend, monkeypatch
    ):
        switch_driver._set_voice(OTHER_KEY)
        wait_ready(switch_driver)
        queued = []
        monkeypatch.setattr(
            driver_module.wx,
            "CallAfter",
            lambda func, *a, **kw: queued.append(lambda: func(*a, **kw)),
        )
        spoken = []
        switch_driver._sequencer.speak_now = spoken.append
        switch_driver._set_voice(VOICE_KEY)

        switch_driver.speak(["x"])

        assert spoken == []
        while queued:
            queued.pop(0)()
        assert spoken == [["x"]]

    def test_a_mid_utterance_language_change_does_not_block(
        self, switch_driver, fake_backend
    ):
        spoken = []
        switch_driver._sequencer.speak_now = spoken.append
        fake_backend.release.clear()
        sequence = ["a", _lang_change_command("fr_FR"), "b"]

        started = time.monotonic()
        switch_driver.speak(sequence)

        assert time.monotonic() - started < 1
        assert spoken == []
        fake_backend.release.set()
        wait_until(lambda: spoken == [sequence])

    def test_a_language_voice_failure_keeps_a_newer_deferred_utterance(
        self, switch_driver
    ):
        older, newer = ["a"], ["b"]
        switch_driver._sequencer.deferred = newer
        driver_module.synthDoneSpeaking.notify.reset_mock()

        switch_driver._sequencer._on_deferred_load_failed(
            older, VoiceLoadError("corrupt")
        )

        assert switch_driver._sequencer.deferred is newer
        driver_module.synthDoneSpeaking.notify.assert_not_called()

    def test_a_language_voice_failure_drops_the_utterance_that_needed_it(
        self, switch_driver
    ):
        sequence = ["a"]
        switch_driver._sequencer.deferred = sequence
        driver_module.synthDoneSpeaking.notify.reset_mock()

        switch_driver._sequencer._on_deferred_load_failed(
            sequence, VoiceLoadError("corrupt")
        )

        assert switch_driver._sequencer.deferred is None
        driver_module.synthDoneSpeaking.notify.assert_called()

    def test_a_late_load_after_the_app_is_gone_logs_nothing_at_error(
        self, switch_driver, monkeypatch, caplog
    ):
        def app_gone(*_a, **_kw):
            raise RuntimeError("wx app destroyed")

        monkeypatch.setattr(driver_module.wx, "CallAfter", app_gone)
        voice = switch_driver.tts.speech_options.voice

        switch_driver._watch_load(voice, MagicMock(), MagicMock())

        assert not [r for r in caplog.records if r.levelname == "ERROR"]


class TestFailedStartupSwitch:
    def test_the_startup_voice_setting_fails_quietly_and_keeps_a_voice_name(
        self, configured_voice, fake_backend
    ):
        fake_backend.raise_on_load_voice(VoiceLoadError("corrupt"))
        d = SynthDriver()
        wait_until(lambda: log.exception.called)
        log.exception.reset_mock()

        d._set_voice(VOICE_KEY)

        wait_until(lambda: log.exception.called)
        ui.message.assert_not_called()
        assert d._voice_switch.selected == VOICE_KEY
        d.terminate()


class TestVoiceSwitchChoices:
    """The variant and speaker a voice switch picks from saved settings."""

    @pytest.fixture
    def fake_backend(self, monkeypatch):
        backend = FakeTTSBackend(
            default_loaded_voice=LoadedVoice(
                backend_voice_id="fake-remote-id",
                supports_streaming_output=False,
                sample_rate=22050,
                speakers={"0": "Alice", "1": "Bob"},
                defaults=SynthOptions(
                    speaker="Alice", length_scale=1.0, noise_scale=0.667, noise_w=0.8
                ),
            )
        )
        monkeypatch.setattr(driver_module, "_bootstrap_backend", lambda: backend)
        return backend

    @pytest.fixture
    def queued(self, monkeypatch):
        pending = []
        monkeypatch.setattr(
            driver_module.wx,
            "CallAfter",
            lambda func, *a, **kw: pending.append(lambda: func(*a, **kw)),
        )
        return pending

    @pytest.fixture
    def choice_driver(self, second_voice, configured_voice, fake_backend):
        d = SynthDriver()
        wait_ready(d)
        d.availableVoices = {
            key: _FakeVoiceInfo(f"{key} (en-US)") for key in d.availableVoices
        }
        yield d
        d.terminate()

    @staticmethod
    def _switch(driver, queued, key):
        driver.voice = key
        wait_until(lambda: queued)
        while queued:
            queued.pop(0)()

    def test_a_saved_fast_variant_is_loaded_for_the_voice(self, choice_driver, queued):
        DengjenConfig[VOICE_KEY] = {"variant": "fast"}

        self._switch(choice_driver, queued, VOICE_KEY)

        assert choice_driver.tts.voice == FAST_KEY
        assert choice_driver.variant == "fast"

    def test_a_saved_speaker_is_applied_once_the_voice_loads(
        self, choice_driver, queued, fake_backend
    ):
        DengjenConfig[OTHER_KEY] = {"speaker": "Bob"}

        self._switch(choice_driver, queued, OTHER_KEY)

        assert choice_driver.speaker == "Bob"
        speakers = [kw.get("speaker") for _, kw in fake_backend.set_synth_options_calls]
        assert "Bob" in speakers

    def test_without_a_saved_speaker_the_voice_default_is_used(
        self, choice_driver, queued
    ):
        self._switch(choice_driver, queued, OTHER_KEY)

        assert choice_driver.speaker == "Alice"

    def test_an_unknown_speaker_falls_back_to_the_engine_speaker_and_is_saved(
        self, choice_driver
    ):
        choice_driver.speaker = "Nobody"

        assert choice_driver.speaker == "Alice"
        assert DengjenConfig[choice_driver.voice]["speaker"] == "Alice"

    def test_available_speakers_list_a_loaded_voices_speakers(self, choice_driver):
        assert list(choice_driver.availableSpeakers) == ["Alice", "Bob"]

    def test_an_unknown_variant_changes_nothing(self, choice_driver):
        choice_driver.variant = "turbo"

        assert choice_driver.tts.voice == VOICE_KEY
        assert VOICE_KEY not in DengjenConfig

    def test_a_variant_the_voice_lacks_leaves_standard_saved(
        self, choice_driver, queued
    ):
        self._switch(choice_driver, queued, OTHER_KEY)

        choice_driver.variant = "fast"

        assert choice_driver.tts.voice == OTHER_KEY
        assert DengjenConfig[OTHER_KEY]["variant"] == "standard"

    def test_variants_offer_fast_only_where_it_is_installed(
        self, choice_driver, queued
    ):
        self._switch(choice_driver, queued, VOICE_KEY)
        with_fast = list(choice_driver._getAvailableVariants())

        self._switch(choice_driver, queued, OTHER_KEY)

        assert with_fast == ["standard", "fast"]
        assert list(choice_driver._getAvailableVariants()) == ["standard"]

    def test_a_voice_the_speech_system_cannot_find_is_reported_and_not_switched(
        self, choice_driver, monkeypatch
    ):
        def not_found(_self, key):
            raise tts_system.VoiceNotFoundError(key)

        system = type(choice_driver.tts)
        monkeypatch.setattr(system, "voice", property(system.voice.fget, not_found))

        choice_driver.voice = OTHER_KEY

        (message,), _ = ui.message.call_args
        assert OTHER_KEY in message
        assert choice_driver.tts.voice == VOICE_KEY


class TestSentencePause:
    """Tests for the configurable sentence pause driver setting."""

    def test_defaults_to_zero_with_no_sentence_silence_outside_say_all(self, driver):
        assert driver.sentence_pause == 0
        assert driver.tts.speech_options.sentence_silence_ms is None

    def test_maps_slider_percentage_to_milliseconds_on_speech_options(self, driver):
        driver.sentence_pause = 40
        assert driver.sentence_pause == 40
        assert driver.tts.speech_options.sentence_silence_ms == 200

    def test_forwards_sentence_silence_ms_to_built_speech_tasks(self, driver):
        """Ensure built speech tasks carry the configured sentence_silence_ms."""
        driver.sentence_pause = 40
        tasks = driver._sequencer.build_tasks(["First sentence. Second sentence."])
        speech_task = next(t for t in tasks if isinstance(t, SpeechTask))
        assert speech_task.task.speech_options.sentence_silence_ms == 200

    def test_returning_to_zero_clears_sentence_silence_ms(self, driver):
        driver.sentence_pause = 50
        assert driver.tts.speech_options.sentence_silence_ms == 250

        driver.sentence_pause = 0
        assert driver.tts.speech_options.sentence_silence_ms is None

    def test_changing_sentence_pause_clears_phrase_cache(self, driver):
        phrase_cache = phrase_cache_module.phrase_cache
        phrase_cache.put("hello", VOICE_KEY, 50, 100, 50, False, False, [b"\x00\x01"])
        assert phrase_cache.get("hello", VOICE_KEY, 50, 100, 50) is not None

        driver.sentence_pause = 20
        assert phrase_cache.get("hello", VOICE_KEY, 50, 100, 50) is None

    def test_the_cached_phrases_are_cleared_after_the_new_pause_applies(
        self, driver, monkeypatch
    ):
        seen = []
        monkeypatch.setattr(
            phrase_cache_module.phrase_cache,
            "clear",
            lambda: seen.append(driver.tts.speech_options.sentence_silence_ms),
        )

        driver.sentence_pause = 40

        assert seen == [200]

    @pytest.mark.parametrize(
        ("configured_ms", "expected_ms"),
        [
            (None, 50),
            (0, 50),
            (25, 50),
            (200, 200),
        ],
    )
    def test_say_all_enforces_50ms_floor_and_preserves_longer_pauses(
        self, monkeypatch, configured_ms, expected_ms
    ):
        """Ensure Say All enforces at least 50 ms while keeping longer custom pauses."""
        from speech import sayAll

        monkeypatch.setattr(sayAll.SayAllHandler, "isRunning", lambda: True)

        async def _run_inline(func, *args, **kwargs):
            return func(*args, **kwargs)

        monkeypatch.setattr(speech_tasks, "run_in_executor", _run_inline)

        async def _gen():
            yield b"\x00\x10"

        options = SimpleNamespace(
            voice=SimpleNamespace(key="en_US-test-voice", speaker="spk"),
            rate=50,
            volume=100,
            pitch=50,
            sentence_silence_ms=configured_ms,
        )
        mock_task = SimpleNamespace(
            text="line 1\nline 2", speech_options=options, generate_audio=_gen
        )
        player = MagicMock()

        asyncio.run(SpeechTask(mock_task, player)())

        assert mock_task.text == "line 1 line 2"
        assert mock_task.speech_options.sentence_silence_ms == expected_ms

    def test_setting_before_tts_is_created_applies_on_init(
        self, monkeypatch, configured_voice, fake_backend
    ):
        """Ensure a setting loaded during super().__init__() applies once tts is created."""
        import synthDriverHandler

        orig_init = synthDriverHandler.SynthDriver.__init__

        def _init_with_load_settings(synth_self):
            orig_init(synth_self)
            synth_self._set_sentence_pause(30)

        monkeypatch.setattr(
            synthDriverHandler.SynthDriver, "__init__", _init_with_load_settings
        )

        d = SynthDriver()
        try:
            assert d.sentence_pause == 30
            assert d.tts.speech_options.sentence_silence_ms == 150
        finally:
            d.terminate()

    def test_say_all_and_normal_reading_do_not_collide_in_phrase_cache(
        self, monkeypatch
    ):
        """Ensure cached 0 ms normal speech is not replayed during 50 ms Say All."""
        from speech import sayAll

        async def _run_inline(func, *args, **kwargs):
            return func(*args, **kwargs)

        monkeypatch.setattr(speech_tasks, "run_in_executor", _run_inline)
        phrase_cache_module.phrase_cache.clear()

        is_say_all = False
        monkeypatch.setattr(sayAll.SayAllHandler, "isRunning", lambda: is_say_all)

        def _make_task(chunk: bytes):
            async def _gen():
                yield chunk

            options = SimpleNamespace(
                voice=SimpleNamespace(key="en_US-cache-voice", speaker="spk"),
                rate=50,
                volume=100,
                pitch=50,
                sentence_silence_ms=None,
            )
            return SimpleNamespace(
                text="Hello. World.", speech_options=options, generate_audio=_gen
            )

        normal_player = MagicMock()
        asyncio.run(SpeechTask(_make_task(b"\x01\x01"), normal_player)())
        normal_player.feed.assert_called_once_with(b"\x01\x01")

        is_say_all = True
        say_all_player = MagicMock()
        asyncio.run(SpeechTask(_make_task(b"\x02\x02"), say_all_player)())
        say_all_player.feed.assert_called_once_with(b"\x02\x02")


def _rate_command(new_value=50, *, is_default=False):
    """Build a stub NVDA RateCommand with the requested value or default flag."""
    cmd = RateCommand()
    cmd.newValue = new_value
    cmd.isDefault = is_default
    return cmd


class TestRateLengthScaleSplit:
    """Tests for routing part of NVDA speech rate through model length_scale."""

    def test_speeds_above_normal_split_between_length_scale_and_sonic(self, driver):
        driver.rate = 100  # raw engine rate 40 -> 2.5x total speed
        assert driver.rate == 100
        # Model takes up to 1 / 0.75 = 1.333x speed-up (length_scale = 0.75)
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(0.75)
        # Sonic receives the remaining 2.5 / 1.333 = 1.875x -> engine rate 28 (1.90x)
        assert driver.tts.rate == 28

    def test_speeds_at_or_below_normal_leave_length_scale_at_user_setting(self, driver):
        driver.rate = 100
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(0.75)

        driver.rate = 25  # raw engine rate 10 -> 1.0x speed
        assert driver.rate == 25
        assert driver.tts.rate == 10
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(1.0)

        driver.rate = 0  # raw engine rate 0 -> 0.5x speed
        assert driver.rate == 0
        assert driver.tts.rate == 0
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(1.0)

    def test_rate_split_multiplies_the_user_length_scale_slider(self, driver):
        driver.length_scale = 75  # 1.5x default length_scale
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(1.5)

        driver.rate = 100  # 1.333x model speed-up -> 1.5 / 1.333 = 1.125 -> 1.12
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(1.12)
        assert driver.length_scale == 75

    @pytest.mark.parametrize(
        ("rate_boost", "slider_rate", "expected_target"),
        [
            (False, 0, 0.5),
            (False, 25, 1.0),
            (False, 50, 1.5),
            (False, 75, 2.0),
            (False, 100, 2.5),
            (True, 60, 3.5),
            (True, 100, 5.5),
        ],
    )
    def test_product_of_sonic_and_model_speedup_tracks_target_speed(
        self, driver, rate_boost, slider_rate, expected_target
    ):
        """Ensure Sonic multiplier * model multiplier matches target within quantization."""
        driver.rateBoost = rate_boost
        driver.rate = slider_rate
        sonic_mul = rate_scale.rate_to_speed(driver.tts.rate)
        model_mul = 1.0 / driver.tts.speech_options.voice.length_scale
        assert sonic_mul * model_mul == pytest.approx(expected_target, abs=0.05)

    def test_rate_boost_splits_up_to_5_5x_target_and_round_trips_raw_rate(self, driver):
        """Ensure rateBoost reaches 5.5x and round-trips the user rate cleanly."""
        driver.rate = 50  # raw 20 -> 1.5x
        assert driver._rate_scale.raw_engine_rate == 20

        driver.rateBoost = True
        assert driver.rate == 50
        assert (
            driver._rate_scale.raw_engine_rate == 50
        )  # 3.0x target -> sonic 2.25x (rate 35)
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(0.75)
        assert driver.tts.rate == 35

        driver.rate = 100  # raw 100 -> 5.5x target -> sonic 4.125x (rate 72)
        assert driver.rate == 100
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(0.75)
        assert driver.tts.rate == 72

        driver.rateBoost = False
        assert driver.rate == 100
        assert driver._rate_scale.raw_engine_rate == 40
        assert driver.tts.rate == 28

    def test_rate_command_in_speech_sequence_applies_split_and_restores_rate(
        self, monkeypatch, driver, fake_backend
    ):
        """Ensure inline RateCommand splits rate per segment and restores base rate."""
        driver.rate = 25  # raw 10 -> 1.0x (length_scale=1.0, tts.rate=10)

        with driver.tts.create_synthesis_context():
            tasks = driver._sequencer.build_tasks(
                [
                    "normal start",
                    _rate_command(100),
                    "fast middle",
                    _rate_command(is_default=True),
                    "back to default",
                    _rate_command(75),
                    "unclosed fast tail",
                ]
            )

        assert driver._rate_scale.raw_engine_rate == 10
        assert driver.rate == 25
        assert driver.tts.rate == 10
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(1.0)

        spoken = [t for t in tasks if isinstance(t, SpeechTask)]
        assert [t.task.speech_options.rate for t in spoken] == [10, 28, 10, 20]
        assert spoken[0].length_scale == pytest.approx(1.0)
        assert spoken[1].length_scale == pytest.approx(0.75)
        assert spoken[2].length_scale == pytest.approx(1.0)
        assert spoken[3].length_scale == pytest.approx(0.75)

        async def _run_inline(func, *args, **kwargs):
            return func(*args, **kwargs)

        monkeypatch.setattr(speech_tasks, "run_in_executor", _run_inline)
        observed_length_scales = []
        orig_synthesize = fake_backend.synthesize

        async def _recording_synthesize(backend_voice_id, *args, **kwargs):
            opts = fake_backend.get_synth_options(backend_voice_id)
            observed_length_scales.append(opts.length_scale)
            async for chunk in orig_synthesize(backend_voice_id, *args, **kwargs):
                yield chunk

        monkeypatch.setattr(fake_backend, "synthesize", _recording_synthesize)

        asyncio.run(spoken[1]())
        assert observed_length_scales == [pytest.approx(0.75)]
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(1.0)

    def test_non_tunable_voice_passes_full_rate_to_sonic(
        self, configured_voice, kokoro_voice_dir, fake_backend
    ):
        """Ensure starting on a non-tunable voice sends full speed to Sonic."""
        config.conf["speech"][SECTION]["voice"] = "kokoro-multilingual"
        d = SynthDriver()
        wait_ready(d)
        try:
            d.rate = 100
            assert d.rate == 100
            assert d.tts.rate == 40
        finally:
            d.terminate()

    def test_voice_switch_between_tunable_and_non_tunable_preserves_raw_rate(
        self, configured_voice, kokoro_voice_dir, fake_backend
    ):
        """Ensure switching Piper <-> Kokoro keeps the raw engine rate and adapts tts.rate."""
        config.conf["speech"][SECTION]["voice"] = VOICE_KEY
        d = SynthDriver()
        wait_ready(d)
        try:
            d.rate = 100
            assert d._rate_scale.raw_engine_rate == 40
            assert d.tts.rate == 28
            assert d.tts.speech_options.voice.length_scale == pytest.approx(0.75)

            d.voice = "kokoro-multilingual"
            wait_ready(d)
            assert d._rate_scale.raw_engine_rate == 40
            assert d.rate == 100
            assert d.tts.rate == 40

            d.voice = VOICE_KEY
            wait_ready(d)
            assert d._rate_scale.raw_engine_rate == 40
            assert d.rate == 100
            assert d.tts.rate == 28
            assert d.tts.speech_options.voice.length_scale == pytest.approx(0.75)
        finally:
            d.terminate()

    def test_unchanged_effective_length_scale_and_inline_commands_keep_phrase_cache(
        self, driver
    ):
        """Ensure inline RateCommands and unchanged effective length_scale preserve PhraseCache."""
        cache = phrase_cache_module.phrase_cache
        cache.put("ok", VOICE_KEY, 50, 100, 50, False, False, [b"\x01\x02"])

        driver.rate = 10
        driver.rate = 25
        assert cache.get("ok", VOICE_KEY, 50, 100, 50) == [b"\x01\x02"]

        driver.rate = 80
        assert cache.get("ok", VOICE_KEY, 50, 100, 50) is None
        cache.put("ok", VOICE_KEY, 50, 100, 50, False, False, [b"\x01\x02"])

        driver.rate = 100
        assert cache.get("ok", VOICE_KEY, 50, 100, 50) == [b"\x01\x02"]

        with driver.tts.create_synthesis_context():
            driver._sequencer.build_tasks(
                [
                    "normal",
                    _rate_command(25),
                    "slow",
                    _rate_command(is_default=True),
                    "fast again",
                ]
            )
        assert cache.get("ok", VOICE_KEY, 50, 100, 50) == [b"\x01\x02"]

    def test_failed_length_scale_write_fails_task_and_restores_speaker(
        self, monkeypatch
    ):
        """Ensure a rejected task length_scale fails without synthesizing or leaking speaker."""

        async def _run_inline(func, *args, **kwargs):
            return func(*args, **kwargs)

        monkeypatch.setattr(speech_tasks, "run_in_executor", _run_inline)
        phrase_cache_module.phrase_cache.clear()

        class _RejectingScaleVoice:
            key = "en_US-reject-ls"

            def __init__(self):
                self.speaker = "default_spk"

            @property
            def length_scale(self):
                return 1.0

            @length_scale.setter
            def length_scale(self, _value):
                raise RuntimeError("scale write rejected")

        voice = _RejectingScaleVoice()
        synthesized = False

        async def _gen():
            nonlocal synthesized
            synthesized = True
            yield b"\x01\x02"

        options = SimpleNamespace(
            voice=voice,
            rate=28,
            volume=100,
            pitch=50,
            sentence_silence_ms=None,
        )
        provider = SimpleNamespace(
            text="should fail", speech_options=options, generate_audio=_gen
        )
        player = MagicMock()

        task = SpeechTask(
            provider,
            player,
            speaker="alt_spk",
            length_scale=0.75,
        )
        coro = task()
        with pytest.raises(RuntimeError, match="scale write rejected"):
            asyncio.run(coro)

        assert not synthesized
        player.feed.assert_not_called()
        assert voice.speaker == "default_spk"
        assert (
            phrase_cache_module.phrase_cache.get(
                "should fail", voice.key, 28, 100, 50, speaker="alt_spk"
            )
            is None
        )

    def test_failed_length_scale_restore_logs_and_resyncs_before_next_task(
        self, monkeypatch, driver, fake_backend
    ):
        """Ensure a failed restore invalidates the pushed length_scale so the next task resyncs."""

        async def _run_inline(func, *args, **kwargs):
            return func(*args, **kwargs)

        monkeypatch.setattr(speech_tasks, "run_in_executor", _run_inline)
        driver.rate = 25  # base length_scale = 1.0

        with driver.tts.create_synthesis_context():
            tasks = driver._sequencer.build_tasks([_rate_command(100), "fast segment"])
        fast_task = next(t for t in tasks if isinstance(t, SpeechTask))

        orig_set = fake_backend.set_synth_options
        fail_restore = False

        def _flaky_set(backend_voice_id, **kwargs):
            if fail_restore and kwargs.get("length_scale") == pytest.approx(1.0):
                raise RuntimeError("transient restore failure")
            return orig_set(backend_voice_id, **kwargs)

        orig_synth = fake_backend.synthesize

        async def _arm_restore_failure(backend_voice_id, *args, **kwargs):
            nonlocal fail_restore
            async for chunk in orig_synth(backend_voice_id, *args, **kwargs):
                yield chunk
            fail_restore = True

        monkeypatch.setattr(fake_backend, "set_synth_options", _flaky_set)
        monkeypatch.setattr(fake_backend, "synthesize", _arm_restore_failure)

        log.warning.reset_mock()
        asyncio.run(fast_task())

        assert log.warning.called
        assert driver._rate_scale.pushed_length_scale is None
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(0.75)

        # Next ordinary speech resynchronizes length_scale back to 1.0 automatically.
        fail_restore = False
        with driver.tts.create_synthesis_context():
            driver._sequencer.build_tasks(["ordinary speech"])
        voice = driver.tts.speech_options.voice
        assert voice.length_scale == pytest.approx(1.0)
        assert driver._rate_scale.pushed_length_scale == (
            voice,
            voice.default_scales,
            pytest.approx(1.0),
        )

    def test_rate_boost_reads_back_what_was_set(self, driver):
        assert driver.rateBoost is False
        driver.rateBoost = True
        assert driver.rateBoost is True

    def test_rate_boost_set_to_its_current_value_leaves_the_rate_alone(self, driver):
        driver.rateBoost = False
        assert driver._rate_scale.raw_engine_rate is None

    def test_default_rate_command_without_a_user_rate_restores_the_engine_default(
        self, driver
    ):
        default_rate = driver.tts.rate
        with driver.tts.create_synthesis_context():
            tasks = driver._sequencer.build_tasks(
                ["a", _rate_command(100), "b", _rate_command(is_default=True), "c"]
            )

        speech_tasks = [t for t in tasks if isinstance(t, SpeechTask)]
        assert [t.task.speech_options.rate for t in speech_tasks] == [None, 28, None]
        assert driver.tts.rate == default_rate
        assert driver.tts.speech_options.voice.length_scale == pytest.approx(1.0)

    def test_noise_sliders_scale_the_voice_default(self, driver):
        voice = driver.tts.speech_options.voice
        default_noise = voice.default_scales.noise_scale
        default_noise_w = voice.default_scales.noise_w

        driver.noise_scale = 25
        driver.noise_w = 75

        assert driver.noise_scale == 25
        assert driver.noise_w == 75
        assert voice.noise_scale == pytest.approx(
            round(0.1 + (default_noise - 0.1) * 0.5, 2)
        )
        assert voice.noise_w == pytest.approx(round(default_noise_w * 2, 2))

    def test_scale_sliders_start_from_the_saved_voice_settings(
        self, configured_voice, fake_backend
    ):
        DengjenConfig[VOICE_KEY] = {"noise_scale": 20, "length_scale": 70}
        d = SynthDriver()
        wait_ready(d)
        try:
            assert d.noise_scale == 20
            assert d.length_scale == 70
            assert d.noise_w == 50
            assert d.tts.speech_options.voice.length_scale == pytest.approx(1.4)
        finally:
            d.terminate()

    def test_clamped_length_scale_slider_preserves_full_sonic_speedup(self, driver):
        """Ensure Sonic receives full speedup when length_scale is already clamped at 0.10."""
        driver.length_scale = 0  # base scale = 0.10 (lower clamp)
        driver.rate = 100  # 2.50x target speedup; model stays at 0.10 (1.0x additional)

        voice = driver.tts.speech_options.voice
        assert voice.length_scale == pytest.approx(0.10)
        assert driver.tts.rate == 40

        # Restoring slider to 50 while rate=100 re-splits speedup across model and Sonic.
        driver.length_scale = 50
        assert voice.length_scale == pytest.approx(0.75)
        assert driver.tts.rate == 28

    def test_persistent_scale_update_during_task_override_is_preserved_after_restore(
        self, monkeypatch, driver, fake_backend
    ):
        """Ensure a driver scale/rate update mid-task is not overwritten by task restore."""
        driver.rate = 25  # persistent length_scale = 1.0
        with driver.tts.create_synthesis_context():
            tasks = driver._sequencer.build_tasks([_rate_command(100), "inline fast"])
        fast_task = next(t for t in tasks if isinstance(t, SpeechTask))

        voice = driver.tts.speech_options.voice
        observed_in_synth = []

        async def _scenario():
            in_synth = asyncio.Event()
            resume_synth = asyncio.Event()

            async def _fake_executor(func, *args, **kwargs):
                return func(*args, **kwargs)

            monkeypatch.setattr(speech_tasks, "run_in_executor", _fake_executor)
            orig_synth = fake_backend.synthesize

            async def _pausing_synth(backend_voice_id, *args, **kwargs):
                observed_in_synth.append(voice.length_scale)
                in_synth.set()
                await resume_synth.wait()
                async for chunk in orig_synth(backend_voice_id, *args, **kwargs):
                    yield chunk

            monkeypatch.setattr(fake_backend, "synthesize", _pausing_synth)

            running = asyncio.create_task(fast_task())
            await in_synth.wait()

            # User sets Length scale slider to 60 (effective = 1.20) while task runs.
            driver.length_scale = 60
            assert voice.length_scale == pytest.approx(0.75)

            resume_synth.set()
            await running

        asyncio.run(_scenario())

        assert observed_in_synth == [pytest.approx(0.75)]
        assert voice.length_scale == pytest.approx(1.20)
        assert driver._rate_scale.pushed_length_scale == (
            voice,
            voice.default_scales,
            pytest.approx(1.20),
        )

    def test_float32_backend_length_scale_matches_without_redundant_override(
        self, monkeypatch
    ):
        """Ensure proto float32 round-trip (e.g. 0.67f) skips override and caches audio."""

        async def _run_inline(func, *args, **kwargs):
            return func(*args, **kwargs)

        monkeypatch.setattr(speech_tasks, "run_in_executor", _run_inline)
        phrase_cache_module.phrase_cache.clear()

        float32_067 = struct.unpack("f", struct.pack("f", 0.67))[0]
        assert float32_067 != 0.67
        writes = []

        class _Float32Voice:
            key = "en_US-float32-voice"
            speaker = "base"

            @property
            def length_scale(self):
                return float32_067

            @length_scale.setter
            def length_scale(self, value):
                writes.append(value)

        voice = _Float32Voice()

        async def _gen():
            yield b"\x11\x22"

        provider = SimpleNamespace(
            text="float32 test",
            speech_options=SimpleNamespace(
                voice=voice,
                rate=20,
                volume=100,
                pitch=50,
                sentence_silence_ms=None,
            ),
            generate_audio=_gen,
        )
        asyncio.run(SpeechTask(provider, MagicMock(), length_scale=0.67)())

        assert writes == []
        assert phrase_cache_module.phrase_cache.get(
            "float32 test", voice.key, 20, 100, 50, speaker="base"
        ) == [b"\x11\x22"]

    def test_cancel_during_temporary_length_scale_write_still_restores(
        self, monkeypatch
    ):
        """Ensure cancel() landing during _apply_temporary_length_scale restores state."""
        events = []

        class _Voice:
            key = "en_US-cancel-mid-apply"

            def __init__(self):
                self._ls = 1.0
                self._spk = "base"

            @property
            def speaker(self):
                return self._spk

            @speaker.setter
            def speaker(self, value):
                self._spk = value
                events.append(("set_spk", value))

            @property
            def length_scale(self):
                return self._ls

            @length_scale.setter
            def length_scale(self, value):
                self._ls = value
                events.append(("set_ls", value))

        voice = _Voice()

        async def _scenario():
            apply_started = asyncio.Event()
            finish_apply = asyncio.Event()

            async def _fake_executor(func, *args, **kwargs):
                if getattr(func, "__name__", "") == "_apply_ls":
                    res = func(*args, **kwargs)
                    apply_started.set()
                    await finish_apply.wait()
                    return res
                return func(*args, **kwargs)

            monkeypatch.setattr(speech_tasks, "run_in_executor", _fake_executor)

            async def _gen():
                yield b"\x00\x00"

            task = SpeechTask(
                SimpleNamespace(
                    text="cancel me",
                    speech_options=SimpleNamespace(
                        voice=voice,
                        rate=28,
                        volume=100,
                        pitch=50,
                        sentence_silence_ms=None,
                    ),
                    generate_audio=_gen,
                ),
                MagicMock(),
                speaker="alt",
                length_scale=0.75,
            )

            running = asyncio.create_task(task())
            await apply_started.wait()
            running.cancel()
            await asyncio.sleep(0)
            finish_apply.set()
            with pytest.raises(asyncio.CancelledError):
                await running

        asyncio.run(_scenario())
        assert voice.length_scale == pytest.approx(1.0)
        assert voice.speaker == "base"
        assert ("set_ls", 0.75) in events
        assert ("set_ls", 1.0) in events

    def test_reloaded_voice_generation_triggers_fresh_length_scale_push(
        self, driver, fake_backend
    ):
        """Ensure _sync_rate_length_scale re-pushes if a voice reloads (even with same remote_id)."""
        driver.rate = 100
        voice = driver.tts.speech_options.voice
        assert voice.length_scale == pytest.approx(0.75)
        old_scales = voice.default_scales

        # Simulate reloading the same voice object onto a fresh backend session.
        reloaded = fake_backend.load_voice(str(voice.config_path))
        fake_backend.set_synth_options(reloaded.backend_voice_id, length_scale=1.0)
        voice._apply_loaded(reloaded)
        assert voice.default_scales is not old_scales
        assert voice.length_scale == pytest.approx(1.0)

        with driver.tts.create_synthesis_context():
            driver._sequencer.build_tasks(["after reload"])
        assert voice.length_scale == pytest.approx(0.75)
        assert driver._rate_scale.pushed_length_scale == (
            voice,
            voice.default_scales,
            pytest.approx(0.75),
        )

    def test_cancelled_task_finishes_scale_restore_before_next_task_runs(
        self, monkeypatch
    ):
        """Ensure per-voice lock serializes cancel restore before a subsequent task starts."""
        events = []

        class _TrackedVoice:
            key = "en_US-serialized-voice"
            speaker = "base"

            def __init__(self):
                self._ls = 1.0

            @property
            def length_scale(self):
                return self._ls

            @length_scale.setter
            def length_scale(self, value):
                self._ls = value
                events.append(("set_ls", value))

        voice = _TrackedVoice()
        in_synth = None

        async def _scenario():
            nonlocal in_synth
            in_synth = asyncio.Event()
            restore_gate = asyncio.Event()

            async def _fake_executor(func, *args, **kwargs):
                if func is setattr and args == (voice, "length_scale", 0.75):
                    return func(*args, **kwargs)
                if getattr(func, "__name__", "") == "_set_ls":
                    events.append("restore_waiting")
                    await restore_gate.wait()
                    res = func(*args, **kwargs)
                    events.append("restore_done")
                    return res
                return func(*args, **kwargs)

            monkeypatch.setattr(speech_tasks, "run_in_executor", _fake_executor)

            async def _blocking_gen():
                events.append(("synth_task1", voice.length_scale))
                in_synth.set()
                await asyncio.sleep(10)
                yield b"\x00\x00"

            observed_task2 = []

            async def _task2_gen():
                observed_task2.append(voice.length_scale)
                yield b"\x01\x01"

            t1 = SpeechTask(
                SimpleNamespace(
                    text="one",
                    speech_options=SimpleNamespace(
                        voice=voice,
                        rate=28,
                        volume=100,
                        pitch=50,
                        sentence_silence_ms=None,
                    ),
                    generate_audio=_blocking_gen,
                ),
                MagicMock(),
                length_scale=0.75,
            )
            t2 = SpeechTask(
                SimpleNamespace(
                    text="two",
                    speech_options=SimpleNamespace(
                        voice=voice,
                        rate=10,
                        volume=100,
                        pitch=50,
                        sentence_silence_ms=None,
                    ),
                    generate_audio=_task2_gen,
                ),
                MagicMock(),
                length_scale=None,
            )

            running1 = asyncio.create_task(t1())
            await in_synth.wait()
            running1.cancel()
            await asyncio.sleep(0)

            # Start task 2 while task 1's restore is still blocked in executor.
            running2 = asyncio.create_task(t2())
            await asyncio.sleep(0)
            assert observed_task2 == []

            restore_gate.set()
            with pytest.raises(asyncio.CancelledError):
                await running1
            await running2
            assert observed_task2 == [pytest.approx(1.0)]
            assert voice.length_scale == pytest.approx(1.0)

        asyncio.run(_scenario())
        assert "restore_waiting" in events
        assert "restore_done" in events
