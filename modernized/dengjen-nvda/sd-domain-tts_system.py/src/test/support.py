"""Fake TTSBackend and helpers. conftest.py loads the modules imported here."""

import asyncio
import dataclasses
import json
import sys
import threading
from concurrent.futures import Future
from pathlib import Path

tts = sys.modules["dengjen_neural_voices.domain.tts_system"]
port = sys.modules["dengjen_neural_voices.ports.tts_backend"]
migration = sys.modules["dengjen_neural_voices.voice_migration"]
const = sys.modules["dengjen_neural_voices.const"]

# Captured at import, before the autouse fixture replaces them.
ORIGINAL_MIGRATE = tts.migrate_voices_directory
ORIGINAL_VOICES_DIR = tts.DENGJEN_VOICES_DIR
ORIGINAL_KOKORO_DIR = tts.DENGJEN_KOKORO_VOICES_DIR

TIMEOUT = 10


def options(
    speaker=None, length_scale=1.0, noise_scale=0.667, noise_w=0.8, parameters=None
):
    return port.SynthOptions(
        speaker, length_scale, noise_scale, noise_w, parameters or {}
    )


class FakeBackend:
    def __init__(
        self,
        *,
        sample_rate=22050,
        speakers=None,
        defaults=None,
        streaming=False,
        load_errors=(),
    ):
        self.sample_rate = sample_rate
        self.speakers = speakers or {}
        self.defaults = defaults or options()
        self.streaming = streaming
        self.load_errors = list(load_errors)
        self.gate = threading.Event()
        self.gate.set()
        self.entered = threading.Event()
        self.load_calls = []
        self.load_threads = []
        self.live = {}
        self.get_calls = []
        self.set_calls = []
        self.synth_calls = []
        self.shutdown_calls = 0
        self.chunks = [b"\x01\x02", b"\x03\x04"]

    def shutdown(self):
        self.shutdown_calls += 1

    def load_voice(self, config_path):
        self.load_calls.append(config_path)
        self.load_threads.append(threading.current_thread())
        self.entered.set()
        if not self.gate.wait(TIMEOUT):
            raise AssertionError("load gate was never released")
        if self.load_errors:
            raise self.load_errors.pop(0)
        return port.LoadedVoice(
            backend_voice_id=f"id-{Path(config_path).parent.name}",
            supports_streaming_output=self.streaming,
            sample_rate=self.sample_rate,
            speakers=self.speakers,
            defaults=self.defaults,
        )

    def get_synth_options(self, backend_voice_id):
        self.get_calls.append(backend_voice_id)
        return self.live.get(backend_voice_id, self.defaults)

    def set_synth_options(self, backend_voice_id, **kwargs):
        self.set_calls.append((backend_voice_id, kwargs))
        if "speaker" in kwargs:
            current = self.live.get(backend_voice_id, self.defaults)
            self.live[backend_voice_id] = dataclasses.replace(
                current, speaker=kwargs["speaker"]
            )

    async def synthesize(
        self,
        backend_voice_id,
        text,
        rate,
        volume,
        pitch,
        sentence_silence_ms,
        streaming,
    ):
        self.synth_calls.append(
            (
                backend_voice_id,
                text,
                rate,
                volume,
                pitch,
                sentence_silence_ms,
                streaming,
            )
        )
        for chunk in self.chunks:
            yield chunk


def collect(stream):
    async def drain():
        return [chunk async for chunk in stream]

    return asyncio.run(drain())


def in_thread(func):
    outcome = Future()

    def run():
        try:
            outcome.set_result(func())
        except BaseException as exc:
            outcome.set_exception(exc)

    threading.Thread(target=run, daemon=True).start()
    return outcome


def make_dir(parent, name, sidecar=None):
    directory = Path(parent) / name
    directory.mkdir(parents=True)
    if sidecar is not None:
        text = sidecar if isinstance(sidecar, str) else json.dumps(sidecar)
        (directory / "voice.json").write_text(text, encoding="utf-8")
    return directory


def sidecar(model_type="piper", name="amy", language="en_US", description=""):
    return {
        "model_type": model_type,
        "name": name,
        "language": language,
        "description": description,
    }


def read_sidecar(directory):
    return json.loads((directory / "voice.json").read_text(encoding="utf-8"))
