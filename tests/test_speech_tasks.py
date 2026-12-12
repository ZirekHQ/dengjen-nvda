"""Edge cases for adapters/nvda/speech_tasks.py."""

import array
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from dengjen_neural_voices.adapters.nvda import speech_tasks as tasks_module
from dengjen_neural_voices.domain.audio_processing import LoudnessMemory
from dengjen_neural_voices.ports.tts_backend import EngineRestartError
from logHandler import log


async def _run_inline(fn, *args):
    return fn(*args)


@pytest.fixture
def inline(monkeypatch):
    monkeypatch.setattr(tasks_module, "run_in_executor", _run_inline)


class _Player:
    def __init__(self, name, calls):
        self._name = name
        self._calls = calls

    def idle(self):
        self._calls.append(("idle", self._name))

    def feed(self, chunk):
        self._calls.append(("feed", chunk))

    def sync(self):
        self._calls.append(("sync", self._name))


class TestDoneSpeakingTask:
    def test_waits_for_every_player_then_reports_done(self, inline):
        calls = []
        players = [_Player("mono", calls), _Player("stereo", calls)]
        task = tasks_module.DoneSpeakingTask(
            players, lambda index: calls.append(("done", index))
        )

        asyncio.run(task())

        assert calls == [("idle", "mono"), ("idle", "stereo"), ("done", None)]


class TestIndexReachedTask:
    def test_reports_each_index_in_order(self, inline):
        reached = []

        asyncio.run(tasks_module.IndexReachedTask(reached.append, [3, 0, 9])())

        assert reached == [3, 0, 9]


class TestBreakTask:
    def test_feeds_the_silence_then_waits_for_the_player(self, inline):
        calls = []
        silence = SimpleNamespace(generate_audio=lambda: b"\0\0")

        asyncio.run(tasks_module.BreakTask(silence, _Player("mono", calls))())

        assert calls == [("feed", b"\0\0"), ("sync", "mono")]


class TestProcessSpeech:
    def test_runs_the_sequence_as_a_task_on_the_running_loop(self, monkeypatch):
        monkeypatch.setattr(tasks_module, "asyncio", asyncio)
        ran = []

        async def step():
            ran.append("step")

        async def main():
            running = await tasks_module.process_speech([step])
            assert isinstance(running, asyncio.Task)
            await running

        asyncio.run(main())

        assert ran == ["step"]


class TestAwaitUncancellable:
    def test_an_awaitable_cancelled_while_awaited_raises_cancelled(self):
        async def main():
            loop = asyncio.get_running_loop()
            pending = loop.create_future()
            loop.call_soon(pending.cancel)
            await tasks_module._await_uncancellable(pending)

        coroutine = main()

        with pytest.raises(asyncio.CancelledError):
            asyncio.run(coroutine)

    def test_a_cancelled_caller_waits_for_the_awaitable_to_finish(self):
        async def main():
            loop = asyncio.get_running_loop()
            inner = loop.create_future()
            outer = asyncio.ensure_future(tasks_module._await_uncancellable(inner))
            await asyncio.sleep(0)
            outer.cancel()
            await asyncio.sleep(0)
            finished_early = outer.done()
            inner.set_result("restored")
            with pytest.raises(asyncio.CancelledError):
                await outer
            return finished_early, inner.cancelled(), inner.result()

        assert asyncio.run(main()) == (False, False, "restored")


class TestVolumeProcessor:
    @staticmethod
    def _task(volume, **effects):
        speech = SimpleNamespace(speech_options=SimpleNamespace(volume=volume))
        return tasks_module.SpeechTask(speech, _Player("mono", []), **effects)

    def test_a_volume_below_full_needs_a_processor_even_with_no_effects(self):
        processor = self._task(50)._create_processor()

        assert processor.process_chunk(b"\x10\x27") == b"\x88\x13"

    @pytest.mark.parametrize("volume", [100, None])
    def test_full_volume_with_no_effects_needs_no_processor(self, volume):
        assert self._task(volume)._create_processor() is None

    @pytest.mark.parametrize("effect", ["night_mode", "normalize", "spatial_audio"])
    def test_the_task_volume_reaches_the_processor_with_effects(self, effect):
        processor = self._task(40, **{effect: True})._create_processor()

        assert processor.volume == 40


class TestLoudnessProcessor:
    @staticmethod
    def _task(voice_key, loudness):
        options = SimpleNamespace(volume=None, voice=SimpleNamespace(key=voice_key))
        speech = SimpleNamespace(speech_options=options)
        return tasks_module.SpeechTask(
            speech, _Player("mono", []), normalize=True, loudness=loudness
        )

    @staticmethod
    def _loud_chunk():
        return array.array("h", [12000, -12000] * 100).tobytes()

    def test_tasks_of_one_voice_share_the_normaliser_gain(self):
        memory = LoudnessMemory()
        self._task("amy", memory)._create_processor().process_chunk(self._loud_chunk())

        assert self._task("amy", memory)._create_processor().loudness.gain is not None

    def test_a_task_for_another_voice_starts_without_a_gain(self):
        memory = LoudnessMemory()
        self._task("amy", memory)._create_processor().process_chunk(self._loud_chunk())

        assert self._task("bob", memory)._create_processor().loudness.gain is None


class _SpeakerVoice:
    def __init__(self, speaker, error):
        self._speaker = speaker
        self._error = error

    @property
    def speaker(self):
        return self._speaker

    @speaker.setter
    def speaker(self, _value):
        raise self._error


class _LengthScaleVoice:
    def __setattr__(self, name, value):
        if name == "length_scale":
            raise EngineRestartError("helper gone")
        super().__setattr__(name, value)


class TestEngineLossDuringOptionWrites:
    def test_a_lost_engine_on_the_temporary_speaker_write_propagates(self, inline):
        task = tasks_module.SpeechTask(
            SimpleNamespace(), _Player("m", []), speaker="Bob"
        )
        voice = _SpeakerVoice("Alice", EngineRestartError("helper gone"))

        coroutine = task._apply_temporary_speaker(voice, [])

        with pytest.raises(EngineRestartError):
            asyncio.run(coroutine)

    def test_an_ordinary_error_on_the_temporary_speaker_write_is_absorbed(self, inline):
        task = tasks_module.SpeechTask(
            SimpleNamespace(), _Player("m", []), speaker="Bob"
        )
        voice = _SpeakerVoice("Alice", ValueError("bad speaker"))

        assert asyncio.run(task._apply_temporary_speaker(voice, [])) == ("Bob", False)

    def test_a_lost_engine_on_the_speaker_restore_propagates(self, inline):
        voice = _SpeakerVoice("Alice", EngineRestartError("helper gone"))

        coroutine = tasks_module.SpeechTask._restore_speaker(voice, "Alice")

        with pytest.raises(EngineRestartError):
            asyncio.run(coroutine)

    def test_a_lost_engine_on_the_length_scale_restore_propagates(self, inline):
        task = tasks_module.SpeechTask(SimpleNamespace(), _Player("m", []))

        coroutine = task._restore_length_scale(_LengthScaleVoice(), 1.0, 0)

        with pytest.raises(EngineRestartError):
            asyncio.run(coroutine)


class TestSpeechTaskEdges:
    def test_the_processor_tail_is_fed_and_kept(self, inline):
        calls = []

        async def audio():
            yield b"a"

        processor = SimpleNamespace(
            process_chunk=lambda chunk: chunk.upper(), flush=lambda: b"tail"
        )
        task = tasks_module.SpeechTask(
            SimpleNamespace(generate_audio=audio), _Player("mono", calls)
        )

        collected = asyncio.run(task._synthesize_and_stream(processor))

        assert collected == [b"A", b"tail"]
        assert calls == [("feed", b"A"), ("feed", b"tail"), ("sync", "mono")]

    def test_a_failed_speaker_restore_is_logged(self, inline, monkeypatch):
        warning = MagicMock()
        monkeypatch.setattr(log, "warning", warning)

        class _Voice:
            @property
            def speaker(self):
                return "Alice"

            @speaker.setter
            def speaker(self, _value):
                raise ValueError("engine gone")

        asyncio.run(tasks_module.SpeechTask._restore_speaker(_Voice(), "Alice"))

        warning.assert_called_once()
