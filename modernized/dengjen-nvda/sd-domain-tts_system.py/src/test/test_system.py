import pytest
from support import TIMEOUT, collect, options, port, tts

System = tts.DengjenTextToSpeechSystem


@pytest.fixture
def system_for(make_voice):
    """A system with one voice per language, keyed v0, v1, ..."""

    def build(*languages, current=0):
        voices = [
            make_voice(key=f"v{index}", language=language)
            for index, language in enumerate(languages)
        ]
        return System(voices, tts.SpeechOptions(voices[current]))

    return build


@pytest.fixture
def speaker_system(make_voice, make_backend):
    def build(speakers, selected=None):
        backend = make_backend(speakers=speakers, defaults=options(speaker=selected))
        return System([make_voice(voice_backend=backend)]), backend

    return build


def state(system):
    return (
        system.voice,
        system.rate,
        system.volume,
        system.pitch,
        system.speech_options.sentence_silence_ms,
    )


def test_exception_types_are_lookup_errors():
    assert issubclass(tts.VoiceNotFoundError, LookupError)
    assert issubclass(tts.SpeakerNotFoundError, LookupError)


def test_scales_fields_are_ordered_and_comparable():
    scales = tts.Scales(1.0, 2.0, 3.0)

    assert (scales.length_scale, scales.noise_scale, scales.noise_w) == (1.0, 2.0, 3.0)
    assert scales == tts.Scales(length_scale=1.0, noise_scale=2.0, noise_w=3.0)


def test_audio_provider_is_abstract():
    with pytest.raises(TypeError):
        tts.AudioProvider()
    assert issubclass(tts.SilenceProvider, tts.AudioProvider)
    assert issubclass(tts.SpeechProvider, tts.AudioProvider)


def test_rule035_system_without_options_uses_and_loads_first_voice(make_voice, backend):
    backend.gate.clear()
    voices = [make_voice(key="b"), make_voice(key="a")]

    system = System(voices)

    assert system.voice == "b"
    assert system.voices is voices
    assert system.get_voices() is voices
    assert backend.entered.wait(TIMEOUT)
    assert voices[0].is_loaded is False


def test_system_without_voices_or_options_raises():
    with pytest.raises(tts.VoiceNotFoundError) as caught:
        System([])

    assert str(caught.value) == "No voices found"


def test_system_with_options_keeps_them_even_without_voices(make_voice):
    speech = tts.SpeechOptions(make_voice(), rate=7)

    system = System([], speech)

    assert system.speech_options is speech
    assert system.get_voices() == []
    assert system.rate == 7


def test_rule024_shutdown_does_nothing(make_voice, backend):
    voice = make_voice()
    system = System([voice])
    voice.load()
    before = system.speech_options

    assert system.shutdown() is None

    assert system.speech_options is before
    assert voice.is_loaded is True
    assert backend.shutdown_calls == 0
    assert backend.set_calls == []


def test_volume_rate_pitch_defaults(make_voice):
    system = System([make_voice()])

    assert (system.volume, system.rate, system.pitch) == (100, 50, 50)


@pytest.mark.parametrize(
    "name, default", [("volume", 100), ("rate", 50), ("pitch", 50)]
)
def test_volume_rate_pitch_store_values_including_zero(name, default, make_voice):
    system = System([make_voice()])

    for value in (0, 73.5, 250, -5):
        setattr(system, name, value)
        assert getattr(system, name) == value
        assert getattr(system.speech_options, name) == value
    setattr(system, name, None)

    assert getattr(system, name) == default


def test_rule035_voice_setter_selects_by_exact_key_and_starts_load(
    make_voice, make_backend
):
    other_backend = make_backend()
    first = make_voice(key="a")
    second = make_voice(key="b", voice_backend=other_backend)
    system = System([first, second])
    other_backend.gate.clear()

    system.voice = "b"

    assert system.voice == "b"
    assert system.speech_options.voice is second
    assert other_backend.entered.wait(TIMEOUT)


@pytest.mark.parametrize("key", ["missing", "A", ""])
def test_voice_setter_rejects_unknown_key_and_keeps_voice(key, make_voice):
    system = System([make_voice(key="a")])

    with pytest.raises(tts.VoiceNotFoundError) as caught:
        system.voice = key

    assert str(caught.value) == f"A voice with the given key `{key}` was not found"
    assert system.voice == "a"


def test_rule036_single_speaker_system_reports_default_and_ignores_requests(
    speaker_system,
):
    system, backend = speaker_system({})

    system.speaker = "anyone"
    system.speaker = "default"

    assert system.speaker == "default"
    assert system.get_speakers() == ["default"]
    assert backend.set_calls == []


def test_rule036_listed_speaker_can_be_selected(speaker_system):
    system, backend = speaker_system({0: "alice", 1: "bob"}, "alice")
    assert system.speaker == "alice"
    assert system.get_speakers() == ["alice", "bob"]

    system.speaker = "bob"

    assert system.speaker == "bob"
    assert backend.set_calls == [("id-en_US-amy-low", {"speaker": "bob"})]


@pytest.mark.parametrize("name", ["carol", "Alice", "", None])
def test_rule036_unlisted_speaker_raises(name, speaker_system):
    system, backend = speaker_system({0: "alice", 1: "bob"}, "alice")

    with pytest.raises(tts.SpeakerNotFoundError) as caught:
        system.speaker = name

    assert str(caught.value) == f"Speaker `{name}` was not found"
    assert backend.set_calls == []


@pytest.mark.parametrize(
    "speakers",
    [{0: "alice", 1: "bob"}, {1: "bob", 0: "alice"}, {0: "alice", 1: "default"}],
)
def test_rule036_default_selects_speaker_zero(speakers, speaker_system):
    system, backend = speaker_system(speakers, "bob")

    system.speaker = "default"

    assert backend.set_calls == [("id-en_US-amy-low", {"speaker": "alice"})]


@pytest.mark.intended_change
@pytest.mark.parametrize(
    "speakers, expected",
    [({5: "bob", 2: "alice"}, "alice"), ({7: "solo"}, "solo")],
)
def test_rule036_default_selects_lowest_speaker_id(speakers, expected, speaker_system):
    system, backend = speaker_system(speakers, "x")

    system.speaker = "default"

    assert backend.set_calls == [("id-en_US-amy-low", {"speaker": expected})]


@pytest.mark.parametrize("reported", [None, ""])
def test_rule036_empty_backend_speaker_reads_as_default(reported, speaker_system):
    system, _ = speaker_system({0: "alice"}, reported)

    assert system.speaker == "default"


def test_language_is_the_current_voice_language(system_for):
    assert system_for("de_DE").language == "de_DE"


@pytest.mark.parametrize(
    "languages, current, requested, expected",
    [
        (("en_US", "en_US"), 1, "en_US", "v1"),
        (("de_DE", "en_GB", "en_US", "en_US"), 0, "en_US", "v2"),
        (("de_DE", "en_US", "en_GB"), 0, "en-gb", "v2"),
        (("de_DE", "en_US", "en_GB"), 0, "en_AU", "v1"),
        (("en_US", "en_GB"), 1, "en_AU", "v0"),
        (("de_DE", "en_US", "en"), 0, "en_GB", "v1"),
        (("de_DE", "en_US"), 0, "en", "v1"),
        (("de_DE", "en_US", "en"), 0, "en", "v2"),
        (("de_DE", "en"), 0, "EN", "v1"),
    ],
)
def test_rule032_voice_choice(languages, current, requested, expected, system_for):
    system = system_for(*languages, current=current)

    assert system.voice_for_language(requested).key == expected
    assert system.voice == f"v{current}"


@pytest.mark.intended_change
@pytest.mark.parametrize(
    "languages, requested, expected",
    [
        (("de_DE", "en"), "en-US", "v1"),
        (("de_DE", "en", "en_US"), "en_GB", "v1"),
    ],
)
def test_rule032_bare_language_voice_belongs_to_its_family(
    languages, requested, expected, system_for
):
    assert system_for(*languages).voice_for_language(requested).key == expected


@pytest.mark.parametrize(
    "languages, requested",
    [
        (("de_DE", "en_US"), "fr_FR"),
        (("de_DE", "fil_PH"), "fi_FI"),
        (("de_DE", "eng"), "en"),
    ],
)
def test_rule032_no_family_match_raises_and_keeps_voice(
    languages, requested, system_for
):
    system = system_for(*languages)

    with pytest.raises(tts.VoiceNotFoundError) as caught:
        system.language = requested

    assert str(caught.value) == (
        f"A voice with the given language `{requested}` was not found"
    )
    assert system.voice == "v0"


def test_rule032_explicit_current_voice_is_preferred(system_for, make_voice):
    system = system_for("en_US", "de_DE")
    outsider = make_voice(key="outsider", language="en_US")

    assert system.voice_for_language("en_US", current=outsider) is outsider
    assert system.voice_for_language("de_DE", outsider) is system.voices[1]


def test_rule032_language_setter_switches_and_starts_load(make_voice, make_backend):
    other_backend = make_backend()
    english = make_voice(key="a", language="en_US")
    german = make_voice(key="b", language="de_DE", voice_backend=other_backend)
    system = System([english, german])
    other_backend.gate.clear()

    system.language = "de-de"

    assert (system.voice, system.language) == ("b", "de_DE")
    assert other_backend.entered.wait(TIMEOUT)


def test_rule032_language_setter_leaves_a_matching_voice_alone(system_for, monkeypatch):
    system = system_for("en_US", "en_US", current=1)
    requested_loads = []
    monkeypatch.setattr(
        system.voices[1], "begin_load", lambda: requested_loads.append(True)
    )

    system.language = "en-us"

    assert system.voice == "v1"
    assert requested_loads == []


@pytest.mark.intended_change
@pytest.mark.parametrize("current_language", ["en_US", None])
def test_rule032_private_use_language_raises_voice_not_found(
    current_language, system_for
):
    system = system_for(current_language, "de_DE", None)

    with pytest.raises(tts.VoiceNotFoundError):
        system.voice_for_language("x-klingon")


@pytest.mark.intended_change
@pytest.mark.parametrize("current_language", ["en_US", None])
def test_rule032_language_setter_private_use_language_keeps_voice(
    current_language, system_for
):
    system = system_for(current_language, "de_DE")

    with pytest.raises(tts.VoiceNotFoundError):
        system.language = "x-klingon"

    assert system.voice == "v0"


@pytest.mark.intended_change
@pytest.mark.parametrize("requested", ["en_US", "en_GB"])
def test_rule032_voice_without_language_does_not_break_matching(requested, system_for):
    system = system_for("de_DE", None, "en_US")

    assert system.voice_for_language(requested).key == "v2"


@pytest.mark.intended_change
def test_rule032_voice_without_language_never_matches(system_for):
    system = system_for("de_DE", None)

    with pytest.raises(tts.VoiceNotFoundError):
        system.voice_for_language("en_US")


def test_rule032_match_before_a_voice_without_language(system_for):
    system = system_for("de_DE", "en_US", None)

    assert system.voice_for_language("en_US").key == "v1"


@pytest.mark.parametrize("fail", [False, True])
def test_synthesis_context_restores_speech_options(fail, make_voice):
    system = System([make_voice(key="a"), make_voice(key="b")])
    system.rate = 10
    system.speech_options.sentence_silence_ms = 5
    before = state(system)

    def change():
        with system.create_synthesis_context() as value:
            assert value is None
            system.voice = "b"
            system.rate = 90
            system.volume = 1
            system.pitch = 2
            system.speech_options.sentence_silence_ms = 300
            assert state(system) == ("b", 90, 1, 2, 300)
            if fail:
                raise KeyError("inside")

    if fail:
        with pytest.raises(KeyError):
            change()
    else:
        change()

    assert before == ("a", 10, 100, 50, 5)
    assert state(system) == before


def test_rule036_synthesis_context_does_not_restore_the_speaker(speaker_system):
    system, _ = speaker_system({0: "alice", 1: "bob"}, "alice")

    with system.create_synthesis_context():
        system.speaker = "bob"

    assert system.speaker == "bob"


def test_speech_provider_snapshots_options(make_voice, backend):
    first = make_voice(key="a")
    system = System([first, make_voice(key="b")])
    first.load()
    system.rate = 10

    provider = system.create_speech_provider("hello")
    system.rate = 90
    system.volume = 1
    system.voice = "b"

    assert isinstance(provider, tts.SpeechProvider)
    assert provider.text == "hello"
    assert provider.speech_options is not system.speech_options
    assert collect(provider.generate_audio()) == backend.chunks
    assert backend.synth_calls == [("id-a", "hello", 10, None, None, None, False)]


def test_speech_provider_returns_what_speak_text_returns():
    class Speech:
        def speak_text(self, text):
            return ("spoken", text)

    assert tts.SpeechProvider("hi", Speech()).generate_audio() == ("spoken", "hi")


@pytest.mark.parametrize(
    "time_ms, sample_rate, length",
    [
        (1000, 16000, 32000),
        (100, 22050, 4410),
        (10, 22050, 440),
        (1, 22050, 44),
        (0.01, 22050, 0),
        (0, 22050, 0),
    ],
)
def test_rule011_mono_silence_length(time_ms, sample_rate, length):
    provider = tts.SilenceProvider(time_ms, sample_rate)

    assert (provider.time_ms, provider.sample_rate) == (time_ms, sample_rate)
    assert provider.generate_audio() == b"\x00" * length


def test_rule011_negative_silence_raises():
    with pytest.raises(ValueError):
        tts.SilenceProvider(-100, 22050).generate_audio()


def test_rule011_rule035_break_provider_waits_for_the_voice_sample_rate(
    make_voice, make_backend
):
    backend = make_backend(sample_rate=16000)
    system = System([make_voice(voice_backend=backend)])

    provider = system.create_break_provider(100)

    assert isinstance(provider, tts.SilenceProvider)
    assert provider.sample_rate == 16000
    assert provider.generate_audio() == b"\x00" * 3200


def test_rule035_break_provider_raises_the_load_error(make_voice):
    system = System([make_voice(files=())])

    with pytest.raises(RuntimeError):
        system.create_break_provider(100)


@pytest.mark.intended_change
@pytest.mark.parametrize(
    "time_ms, sample_rate, channels, length",
    [
        (1000, 16000, 2, 64000),
        (10, 22050, 2, 880),
        (10, 22050, 1, 440),
        (1, 22050, 6, 264),
        (0, 22050, 2, 0),
    ],
)
def test_rule011_silence_length_counts_channels(time_ms, sample_rate, channels, length):
    by_name = tts.SilenceProvider(time_ms, sample_rate, channels=channels)
    by_position = tts.SilenceProvider(time_ms, sample_rate, channels)

    assert by_name.generate_audio() == b"\x00" * length
    assert by_position.generate_audio() == b"\x00" * length


@pytest.mark.intended_change
def test_rule011_break_provider_accepts_channels(make_voice):
    system = System([make_voice()])

    by_name = system.create_break_provider(100, channels=2)
    by_position = system.create_break_provider(100, 2)

    assert by_name.generate_audio() == b"\x00" * 8820
    assert by_position.generate_audio() == b"\x00" * 8820


def test_rule035_speaker_list_raises_the_load_error(make_voice, make_backend):
    backend = make_backend(load_errors=[port.VoiceLoadError("a")] * 3)
    voice = make_voice(voice_backend=backend)
    voice.begin_load().exception(TIMEOUT)
    system = System([voice], tts.SpeechOptions(voice))

    with pytest.raises(port.VoiceLoadError):
        system.get_speakers()
