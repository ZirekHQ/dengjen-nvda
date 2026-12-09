"""RULE-049: a restarted engine starts empty, so the adapter replays the voices it loaded.

Approved behaviour (target only): the retried utterance finds its voice again, with the
synthesis options the caller had set.
"""

import types

import pytest
from support import Synth, SynthesisError, VoiceLoadError, listening, run_synthesize

target_only = pytest.mark.target_only


def voice_info(key="fake-voice"):
    return types.SimpleNamespace(
        voice_key=key,
        supports_streaming_output=False,
        audio=types.SimpleNamespace(sample_rate=22050),
        speakers={},
        synthesis_options=types.SimpleNamespace(
            speaker=None, length_scale=1.0, noise_scale=0.5, noise_w=0.25, parameters={}
        ),
    )


def names(world):
    return [name for name, _ in world.script.calls]


def crash_then_speak(world, backend, voice="fake-voice"):
    world.popen.instances[0].die(1)
    world.popen.scripts = [listening(50400)]
    world.script.synth = [
        Synth([], RuntimeError("Connection refused")),
        Synth([b"pcm"]),
    ]
    return run_synthesize(backend, backend_voice_id=voice)


@target_only
def test_rule049_target_loaded_voice_is_reloaded_before_the_retry(ready, world):
    world.script.unary["LoadVoice"] = voice_info()
    ready.load_voice("/fake/voices/a.onnx.json")
    assert crash_then_speak(world, ready) == [b"pcm"]
    assert names(world) == [
        "LoadVoice",
        "SynthesizeUtterance",
        "LoadVoice",
        "SynthesizeUtterance",
    ]
    reload_request = [r for n, r in world.script.calls if n == "LoadVoice"][-1]
    assert reload_request.kw == {"path": "/fake/voices/a.onnx.json"}


@target_only
def test_rule049_target_every_loaded_voice_is_reloaded(ready, world):
    keys = {"/fake/one.json": "v1", "/fake/two.json": "v2"}
    world.script.unary["LoadVoice"] = lambda request: voice_info(
        keys[request.kw["path"]]
    )
    ready.load_voice("/fake/one.json")
    ready.load_voice("/fake/two.json")
    crash_then_speak(world, ready, voice="v1")
    paths = [r.kw["path"] for n, r in world.script.calls if n == "LoadVoice"]
    assert paths[2:] == ["/fake/one.json", "/fake/two.json"]


@target_only
def test_rule049_target_synthesis_options_are_set_again_after_the_reload(ready, world):
    world.script.unary["LoadVoice"] = voice_info()
    world.script.unary["SetSynthesisOptions"] = object()
    ready.load_voice("/fake/a.json")
    ready.set_synth_options("fake-voice", length_scale=1.5)
    ready.set_synth_options("fake-voice", noise_w=0.1)
    crash_then_speak(world, ready)
    assert names(world)[-3:] == [
        "LoadVoice",
        "SetSynthesisOptions",
        "SynthesizeUtterance",
    ]
    replay = [r for n, r in world.script.calls if n == "SetSynthesisOptions"][-1]
    settings = replay.kw["synthesis_options"].kw
    assert (replay.kw["voice_key"], settings["length_scale"], settings["noise_w"]) == (
        "fake-voice",
        1.5,
        0.1,
    )


@target_only
def test_rule049_target_voice_that_returns_under_another_key_fails_the_utterance(
    ready, world
):
    world.script.unary["LoadVoice"] = voice_info("old-key")
    ready.load_voice("/fake/a.json")
    world.script.unary["LoadVoice"] = voice_info("new-key")
    with pytest.raises(SynthesisError, match="new-key"):
        crash_then_speak(world, ready, voice="old-key")


@target_only
def test_rule049_target_failed_voice_reload_fails_the_utterance(ready, world):
    world.script.unary["LoadVoice"] = voice_info()
    ready.load_voice("/fake/a.json")
    world.script.unary["LoadVoice"] = RuntimeError("model file missing")
    with pytest.raises(SynthesisError, match="model file missing"):
        crash_then_speak(world, ready)


@target_only
def test_rule049_target_failed_load_is_not_remembered(ready, world):
    world.script.unary["LoadVoice"] = RuntimeError("corrupt")
    with pytest.raises(VoiceLoadError):
        ready.load_voice("/fake/bad.json")
    crash_then_speak(world, ready)
    assert names(world).count("LoadVoice") == 1


@target_only
def test_rule049_target_voices_do_not_survive_an_explicit_shutdown(vm, ready, world):
    world.script.unary["LoadVoice"] = voice_info()
    ready.load_voice("/fake/a.json")
    vm.terminate()
    world.popen.scripts = [listening(50401)]
    ready.initialize()
    world.popen.instances[-1].die(1)
    world.popen.scripts = [listening(50402)]
    world.script.synth = [Synth([], RuntimeError("down")), Synth([b"pcm"])]
    run_synthesize(ready)
    assert names(world).count("LoadVoice") == 1


@target_only
def test_rule049_target_a_voice_that_cannot_be_restored_does_not_block_the_others(
    ready, world
):
    keys = {"/fake/old.json": "old", "/fake/new.json": "new"}
    world.script.unary["LoadVoice"] = lambda request: voice_info(
        keys[request.kw["path"]]
    )
    ready.load_voice("/fake/old.json")
    ready.load_voice("/fake/new.json")

    def reload(request):
        if request.kw["path"] == "/fake/old.json":
            raise RuntimeError("model file missing")
        return voice_info("new")

    world.script.unary["LoadVoice"] = reload
    assert crash_then_speak(world, ready, voice="new") == [b"pcm"]
    paths = [r.kw["path"] for n, r in world.script.calls if n == "LoadVoice"]
    assert paths[2:] == ["/fake/old.json", "/fake/new.json"]
