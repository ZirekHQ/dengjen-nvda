"""
Tests for the speech tasks a built speech sequence runs: the done, index and
break tasks, the sequence runner, and the SpeechTask edges the driver-level
tests in test_synth_driver.py do not reach.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from dengjen_neural_voices.adapters.nvda import speech_tasks as tasks_module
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

        with pytest.raises(asyncio.CancelledError):
            asyncio.run(main())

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
