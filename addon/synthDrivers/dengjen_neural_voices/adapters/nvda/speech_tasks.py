import asyncio as _std_asyncio
import math
from asyncio.exceptions import CancelledError as AsyncioCancelledError

from logHandler import log
from speech import sayAll

from ...aio import (
    CancelledError,
    asyncio,
    asyncio_coroutine_to_concurrent_future,
    run_in_executor,
)
from ...domain.audio_processing import AudioStreamProcessor
from ...domain.phrase_cache import phrase_cache
from ...ports.tts_backend import EngineRestartError
from .rate_scale import voice_lock, voice_scale_state

_DEFAULT_SAY_ALL_SENTENCE_SILENCE_MS = 50


async def _await_uncancellable(aw):
    """Await `aw` to completion before propagating any pending task cancellation."""
    fut = _std_asyncio.ensure_future(aw)
    cancelled = False
    while not fut.done():
        try:
            await _std_asyncio.shield(fut)
        except AsyncioCancelledError:
            if fut.done() and fut.cancelled():
                raise
            cancelled = True
    if cancelled:
        if not fut.cancelled():
            _ = fut.exception()
        raise AsyncioCancelledError
    return fut.result()


class DoneSpeakingTask:
    """Waits until every given player is idle, then reports the end of speech."""

    __slots__ = ["on_index_reached", "players"]

    def __init__(self, players, on_index_reached):
        self.players = players
        self.on_index_reached = on_index_reached

    async def __call__(self):
        for player in self.players:
            await run_in_executor(player.idle)
        await run_in_executor(self.on_index_reached, None)


class IndexReachedTask:
    __slots__ = ["callback", "index_list"]

    def __init__(self, callback, index_list):
        self.callback = callback
        self.index_list = index_list

    async def __call__(self):
        for index in self.index_list:
            await run_in_executor(self.callback, index)


class SpeechTask:
    __slots__ = [
        "length_scale",
        "loudness",
        "night_mode",
        "normalize",
        "on_engine_lost",
        "on_scale_restore_error",
        "pan",
        "player",
        "spatial_audio",
        "speaker",
        "task",
    ]

    def __init__(
        self,
        task,
        player,
        normalize=False,
        spatial_audio=False,
        night_mode=False,
        pan=0.0,
        speaker=None,
        length_scale=None,
        on_scale_restore_error=None,
        loudness=None,
        on_engine_lost=None,
    ):
        self.on_engine_lost = on_engine_lost
        self.loudness = loudness
        self.task = task
        self.player = player
        self.normalize = normalize
        self.spatial_audio = spatial_audio
        self.night_mode = night_mode
        self.pan = pan
        self.speaker = speaker
        self.length_scale = length_scale
        self.on_scale_restore_error = on_scale_restore_error

    def _check_cache(
        self, voice_key, rate, volume, pitch, speaker, sentence_silence_ms=None
    ):
        if self.spatial_audio:
            return None
        return phrase_cache.get(
            self.task.text,
            voice_key,
            rate,
            volume,
            pitch,
            normalize=self.normalize,
            night_mode=self.night_mode,
            speaker=speaker,
            sentence_silence_ms=sentence_silence_ms,
        )

    async def _play_chunks(self, chunks):
        feed_func = self.player.feed
        for chunk in chunks:
            await run_in_executor(feed_func, chunk)
        await run_in_executor(self.player.sync)

    def _create_processor(self):
        volume = self.task.speech_options.volume
        if not (
            self.night_mode
            or self.normalize
            or self.spatial_audio
            or volume not in (None, 100)
        ):
            return None
        pan = self.pan if self.spatial_audio else 0.0
        return AudioStreamProcessor(
            normalize=self.normalize,
            night_mode=self.night_mode,
            spatial_audio=self.spatial_audio,
            pan=pan,
            volume=volume,
            loudness=self._voice_loudness(),
        )

    def _voice_loudness(self):
        if self.loudness is None:
            return None
        return self.loudness.for_voice(self.task.speech_options.voice.key)

    async def _synthesize_and_stream(self, processor):
        collected = []
        feed_func = self.player.feed
        async for wave_samples in self.task.generate_audio():
            chunk = wave_samples
            if processor is not None:
                chunk = await run_in_executor(processor.process_chunk, chunk)
            if chunk:
                collected.append(chunk)
                await run_in_executor(feed_func, chunk)
        if processor is not None:
            final_chunk = await run_in_executor(processor.flush)
            if final_chunk:
                collected.append(final_chunk)
                await run_in_executor(feed_func, final_chunk)
        await run_in_executor(self.player.sync)
        return collected

    async def _apply_temporary_length_scale(self, voice, restore_box):
        """Override `voice.length_scale` for this task; return False if none applied.

        Fills `restore_box` with `[orig, start_version]` under `state.io_lock`
        as soon as the write succeeds, so a cancellation cannot skip restoration.
        """
        if self.length_scale is None:
            return False

        def _apply_ls():
            state = voice_scale_state(voice)
            with state.io_lock:
                start_version = state.version
                orig = voice.length_scale
                if orig is not None and math.isclose(
                    orig, self.length_scale, rel_tol=1e-4, abs_tol=1e-4
                ):
                    return False
                voice.length_scale = self.length_scale
                state.active_override = True
                restore_box[:] = [orig, start_version]
                return True

        return await _await_uncancellable(run_in_executor(_apply_ls))

    async def _restore_length_scale(self, voice, orig, start_version):
        """Restore `voice.length_scale` (or apply a newer persistent setting)."""

        def _set_ls():
            state = voice_scale_state(voice)
            with state.io_lock:
                target = (
                    state.persistent_length_scale
                    if state.version != start_version
                    else orig
                )
                state.active_override = False
                try:
                    voice.length_scale = target
                    return True
                except EngineRestartError:
                    raise
                except Exception:
                    log.warning(
                        "Failed restoring voice length_scale after task override",
                        exc_info=True,
                    )
                    return False

        restored = await _await_uncancellable(run_in_executor(_set_ls))
        if not restored and self.on_scale_restore_error is not None:
            self.on_scale_restore_error()

    async def _apply_temporary_speaker(self, voice, restore_box):
        """Temporarily override `voice.speaker` when requested for this task."""

        def _apply_spk():
            orig = getattr(voice, "speaker", None)
            speaker = self.speaker if self.speaker is not None else orig
            if self.speaker is None or self.speaker == orig:
                return speaker, True
            try:
                voice.speaker = self.speaker
            except EngineRestartError:
                raise
            except Exception:
                log.debug("Failed setting task speaker", exc_info=True)
                return speaker, False
            restore_box[:] = [orig]
            return speaker, True

        return await _await_uncancellable(run_in_executor(_apply_spk))

    @staticmethod
    async def _restore_speaker(voice, orig):
        def _set_spk():
            try:
                voice.speaker = orig
            except EngineRestartError:
                raise
            except Exception:
                log.warning(
                    "Failed restoring voice speaker after task override",
                    exc_info=True,
                )

        await _await_uncancellable(run_in_executor(_set_spk))

    def _should_cache(self, collected_chunks, applied_custom_ls, speaker_applied):
        return (
            not self.spatial_audio
            and not applied_custom_ls
            and bool(collected_chunks)
            and speaker_applied
        )

    async def __call__(self):
        """Synthesize and feed the task's audio to the output player."""
        if sayAll.SayAllHandler.isRunning():
            self.task.text = self.task.text.replace("\n", " ")
            self.task.speech_options.sentence_silence_ms = max(
                self.task.speech_options.sentence_silence_ms or 0,
                _DEFAULT_SAY_ALL_SENTENCE_SILENCE_MS,
            )

        voice = self.task.speech_options.voice
        voice_key = voice.key
        async with voice_lock(voice):
            speaker_restore_box = []
            ls_restore_box = []
            try:
                speaker, speaker_applied = await self._apply_temporary_speaker(
                    voice, speaker_restore_box
                )
                applied_custom_ls = await self._apply_temporary_length_scale(
                    voice, ls_restore_box
                )
                rate = self.task.speech_options.rate
                volume = self.task.speech_options.volume
                pitch = self.task.speech_options.pitch
                sentence_silence_ms = self.task.speech_options.sentence_silence_ms

                if not applied_custom_ls:
                    cached = self._check_cache(
                        voice_key, rate, volume, pitch, speaker, sentence_silence_ms
                    )
                    if cached is not None:
                        await self._play_chunks(cached)
                        return

                processor = self._create_processor()
                collected_chunks = await self._synthesize_and_stream(processor)

                if self._should_cache(
                    collected_chunks, applied_custom_ls, speaker_applied
                ):
                    phrase_cache.put(
                        self.task.text,
                        voice_key,
                        rate,
                        volume,
                        pitch,
                        self.normalize,
                        self.night_mode,
                        collected_chunks,
                        speaker=speaker,
                        sentence_silence_ms=sentence_silence_ms,
                    )
            finally:
                try:
                    if ls_restore_box:
                        await self._restore_length_scale(
                            voice, ls_restore_box[0], ls_restore_box[1]
                        )
                finally:
                    if speaker_restore_box:
                        await self._restore_speaker(voice, speaker_restore_box[0])


class BreakTask:
    __slots__ = ["player", "task"]

    def __init__(self, task, player):
        self.task = task
        self.player = player

    async def __call__(self):
        await run_in_executor(self.player.feed, self.task.generate_audio())
        await run_in_executor(self.player.sync)


def _report_lost_engine(task):
    handler = getattr(task, "on_engine_lost", None)
    if handler is not None:
        handler()


async def _process_speech_sequence(speech_seq):
    failed = False
    for task in speech_seq:
        if failed and not isinstance(task, (IndexReachedTask, DoneSpeakingTask)):
            continue
        try:
            await task()
        except (AsyncioCancelledError, CancelledError):
            log.debug(f"Canceled speech task {task}", exc_info=True)
            break
        except Exception as error:
            log.exception(f"Failed to execute speech task {task}", exc_info=True)
            failed = True
            if isinstance(error, EngineRestartError):
                _report_lost_engine(task)


@asyncio_coroutine_to_concurrent_future
async def process_speech(speech_seq):
    speech_task = _process_speech_sequence(speech_seq)
    return asyncio.get_running_loop().create_task(speech_task)
