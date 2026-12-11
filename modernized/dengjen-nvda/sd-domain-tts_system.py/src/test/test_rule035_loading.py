import threading
from concurrent.futures import Future

import pytest
from support import TIMEOUT, in_thread, options, port, tts

LAZY = (
    "config_path",
    "default_scales",
    "sample_rate",
    "speakers",
    "speaker_names",
    "is_multi_speaker",
    "default_speaker",
)


class Abort(BaseException):
    pass


def test_rule035_new_voice_is_not_loaded_and_nothing_loads_eagerly(make_voice, backend):
    voice = make_voice()

    assert voice.is_loaded is False
    assert voice.remote_id is None
    assert voice.supports_streaming_output is False
    repr(voice)
    assert (voice.key, voice.is_fast, voice.variant) == (
        "en_US-amy-low",
        False,
        "standard",
    )
    assert backend.load_calls == []


def test_rule035_unknown_attribute_raises_without_loading(make_voice, backend):
    voice = make_voice()

    with pytest.raises(AttributeError):
        _ = voice.no_such_attribute
    assert backend.load_calls == []


@pytest.mark.parametrize("name", LAZY)
def test_rule035_reading_load_dependent_attribute_loads_once(name, make_voice, backend):
    voice = make_voice()
    expected = {
        "config_path": voice.location / "config.json",
        "default_scales": tts.Scales(1.0, 0.667, 0.8),
        "sample_rate": 22050,
        "speakers": {},
        "speaker_names": [],
        "is_multi_speaker": False,
        "default_speaker": None,
    }[name]

    assert getattr(voice, name) == expected
    assert getattr(voice, name) == expected
    assert voice.is_loaded is True
    assert voice.remote_id == "id-en_US-amy-low"
    assert backend.load_calls == [str(voice.location / "config.json")]


def test_rule035_load_applies_backend_answer(make_voice, make_backend):
    backend = make_backend(
        sample_rate=16000,
        speakers={5: "bob", 2: "alice"},
        defaults=options(speaker="alice"),
        streaming=True,
    )
    voice = make_voice(voice_backend=backend)

    voice.load()

    assert voice.sample_rate == 16000
    assert voice.speakers == {5: "bob", 2: "alice"}
    assert voice.speaker_names == ["bob", "alice"]
    assert voice.is_multi_speaker is True
    assert voice.default_speaker == "alice"
    assert voice.supports_streaming_output is True


def test_rule035_one_speaker_in_the_map_counts_as_multi_speaker(
    make_voice, make_backend
):
    backend = make_backend(speakers={0: "solo"}, defaults=options(speaker="solo"))
    voice = make_voice(voice_backend=backend)

    assert voice.is_multi_speaker is True
    assert voice.default_speaker == "solo"


def test_rule035_default_speaker_is_none_without_speakers(make_voice, make_backend):
    backend = make_backend(defaults=options(speaker="ghost"))

    assert make_voice(voice_backend=backend).default_speaker is None


def test_rule035_begin_load_returns_at_once_with_a_pending_future(make_voice, backend):
    voice = make_voice()
    backend.gate.clear()

    future = voice.begin_load()

    assert isinstance(future, Future)
    assert backend.entered.wait(TIMEOUT)
    assert future.done() is False
    assert voice.is_loaded is False
    loader = backend.load_threads[0]
    assert loader is not threading.current_thread()
    assert loader.daemon is True
    backend.gate.set()
    assert future.result(TIMEOUT) is None
    assert voice.is_loaded is True


def test_rule035_voice_is_loaded_when_the_future_completes(make_voice, backend):
    voice = make_voice()
    backend.gate.clear()
    seen = Future()
    voice.begin_load().add_done_callback(
        lambda _: seen.set_result((voice.is_loaded, voice.remote_id))
    )

    backend.gate.set()

    assert seen.result(TIMEOUT) == (True, "id-en_US-amy-low")


def test_rule035_remote_id_is_assigned_after_every_other_value(make_voice, monkeypatch):
    voice = make_voice()
    assigned = []

    def record(self, name, value):
        assigned.append(name)
        object.__setattr__(self, name, value)

    monkeypatch.setattr(tts.DengjenVoice, "__setattr__", record)

    voice.load()

    assert set(LAZY) <= set(assigned)
    assert assigned[-1] == "remote_id"


def test_rule035_requests_during_a_load_share_one_future(make_voice, backend):
    voice = make_voice()
    backend.gate.clear()

    first = voice.begin_load()
    second = voice.begin_load()

    assert second is first
    backend.gate.set()
    first.result(TIMEOUT)
    assert len(backend.load_calls) == 1


def test_rule035_simultaneous_callers_share_one_background_load(make_voice, backend):
    voice = make_voice()
    backend.gate.clear()
    barrier = threading.Barrier(8, timeout=TIMEOUT)

    def request():
        barrier.wait()
        return voice.begin_load()

    calls = [in_thread(request) for _ in range(8)]
    futures = [call.result(TIMEOUT) for call in calls]

    assert all(future is futures[0] for future in futures)
    assert futures[0].done() is False
    backend.gate.set()
    futures[0].result(TIMEOUT)
    assert len(backend.load_calls) == 1


def test_rule035_blocking_load_and_attribute_reads_wait_for_the_shared_load(
    make_voice, backend
):
    voice = make_voice()
    backend.gate.clear()
    voice.begin_load()
    assert backend.entered.wait(TIMEOUT)

    def load():
        voice.load()
        return backend.gate.is_set(), voice.is_loaded

    def read():
        return voice.sample_rate, backend.gate.is_set()

    loaders = [in_thread(load) for _ in range(3)]
    readers = [in_thread(read) for _ in range(3)]
    backend.gate.set()

    assert [call.result(TIMEOUT) for call in loaders] == [(True, True)] * 3
    assert [call.result(TIMEOUT) for call in readers] == [(22050, True)] * 3
    assert len(backend.load_calls) == 1


def test_rule035_load_of_a_loaded_voice_is_already_complete(make_voice, backend):
    voice = make_voice()
    voice.load()

    future = voice.begin_load()
    voice.load()

    assert future.done() is True
    assert future.result(0) is None
    assert len(backend.load_calls) == 1


def test_rule035_voice_given_a_remote_id_never_calls_the_backend(make_voice, backend):
    voice = make_voice()
    voice.remote_id = "preset"

    assert voice.is_loaded is True
    assert voice.begin_load().done() is True
    voice.load()
    assert backend.load_calls == []


def test_rule035_empty_remote_id_does_not_count_as_loaded(make_voice):
    voice = make_voice()
    voice.remote_id = ""

    assert voice.is_loaded is False


def test_rule035_waiters_all_receive_the_load_error(make_voice, make_backend):
    error = port.VoiceLoadError("boom")
    backend = make_backend(load_errors=[error])
    voice = make_voice(voice_backend=backend)
    backend.gate.clear()

    first = voice.begin_load()
    second = voice.begin_load()
    backend.gate.set()

    assert second is first
    assert first.exception(TIMEOUT) is error
    assert voice.is_loaded is False
    assert voice.remote_id is None
    assert len(backend.load_calls) == 1


def test_rule035_load_raises_the_backend_error_then_retries(make_voice, make_backend):
    error = port.VoiceLoadError("boom")
    backend = make_backend(load_errors=[error])
    voice = make_voice(voice_backend=backend)

    with pytest.raises(port.VoiceLoadError) as caught:
        voice.load()
    assert caught.value is error

    voice.load()

    assert voice.is_loaded is True
    assert len(backend.load_calls) == 2


@pytest.mark.parametrize("name", [name for name in LAZY if name != "config_path"])
def test_rule035_attribute_read_raises_the_load_error_then_retries(
    name, make_voice, make_backend
):
    backend = make_backend(load_errors=[port.VoiceLoadError("boom")])
    voice = make_voice(voice_backend=backend)

    with pytest.raises(port.VoiceLoadError):
        getattr(voice, name)
    getattr(voice, name)

    assert voice.is_loaded is True
    assert len(backend.load_calls) == 2


def test_rule035_retry_after_failure_is_a_new_shared_load(make_voice, make_backend):
    backend = make_backend(load_errors=[port.VoiceLoadError("boom")])
    voice = make_voice(voice_backend=backend)
    failed = voice.begin_load()
    assert failed.exception(TIMEOUT) is not None
    backend.gate.clear()

    retry = voice.begin_load()
    again = voice.begin_load()

    assert retry is not failed
    assert again is retry
    backend.gate.set()
    assert retry.result(TIMEOUT) is None
    assert len(backend.load_calls) == 2


def test_rule035_base_exception_reaches_waiters_and_allows_retry(
    make_voice, make_backend, monkeypatch
):
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    error = Abort()
    backend = make_backend(load_errors=[error])
    voice = make_voice(voice_backend=backend)

    assert voice.begin_load().exception(TIMEOUT) is error
    backend.load_threads[0].join(TIMEOUT)
    voice.load()

    assert voice.is_loaded is True


@pytest.mark.intended_change
def test_rule035_a_worker_that_cannot_start_fails_the_load_and_allows_a_retry(
    make_voice, backend, monkeypatch
):
    voice = make_voice(voice_backend=backend)
    real_start = threading.Thread.start

    def refuse(thread):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", refuse)
    with pytest.raises(RuntimeError, match="can't start new thread"):
        voice.begin_load()
    monkeypatch.setattr(threading.Thread, "start", real_start)

    voice.begin_load().result(TIMEOUT)

    assert voice.is_loaded is True


@pytest.mark.intended_change
def test_rule035_a_failed_load_leaves_no_config_path_behind(make_voice, make_backend):
    backend = make_backend(load_errors=[port.VoiceLoadError("corrupt")])
    voice = make_voice(voice_backend=backend)

    with pytest.raises(port.VoiceLoadError):
        voice.load()

    assert "config_path" not in vars(voice)


@pytest.mark.parametrize("files", [(), ("voice.json",), ("model.onnx",)])
def test_rule035_folder_without_a_config_raises_runtime_error(
    files, make_voice, backend
):
    voice = make_voice(files=files)

    with pytest.raises(RuntimeError) as caught:
        voice.load()

    assert str(caught.value) == f"Could not load voice from `{voice.location}`"
    assert voice.is_loaded is False
    assert backend.load_calls == []


def test_rule035_load_succeeds_once_the_missing_config_appears(make_voice):
    voice = make_voice(files=())
    with pytest.raises(RuntimeError):
        voice.load()
    (voice.location / "config.json").write_text("{}", encoding="utf-8")

    voice.load()

    assert voice.is_loaded is True


@pytest.mark.parametrize(
    "files, chosen",
    [
        (("aaa.json", "config.json", "voice.json", "zzz.json"), "config.json"),
        (("voice.json", "en_US-amy-low.onnx.json"), "en_US-amy-low.onnx.json"),
        (("model.onnx", "settings.json"), "settings.json"),
    ],
)
def test_rule035_config_file_choice(files, chosen, make_voice, backend):
    voice = make_voice(files=files)

    voice.load()

    assert voice.config_path == voice.location / chosen
    assert backend.load_calls == [str(voice.location / chosen)]


def test_rule035_without_config_json_one_of_the_other_files_is_used(
    make_voice, backend
):
    voice = make_voice(files=("a.json", "b.json", "voice.json"))

    voice.load()

    assert voice.config_path.name in {"a.json", "b.json"}


@pytest.mark.parametrize(
    "model_type, parameters, noise_w",
    [
        ("piper", {"noise_scale_w": 0.3}, 0.8),
        ("melotts", {"noise_scale_w": 0.3}, 0.3),
        ("melotts", {"noise_scale_w": 0.0}, 0.0),
        ("melotts", {}, 0.8),
        ("kokoro", {"noise_scale_w": 0.3}, 0.8),
    ],
)
def test_rule035_default_scales_per_model_type(
    model_type, parameters, noise_w, make_voice, make_backend
):
    backend = make_backend(
        defaults=options(
            length_scale=1.1, noise_scale=0.5, noise_w=0.8, parameters=parameters
        )
    )
    voice = make_voice(model_type=model_type, voice_backend=backend)

    assert voice.default_scales == tts.Scales(
        length_scale=1.1, noise_scale=0.5, noise_w=noise_w
    )
