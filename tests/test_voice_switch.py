"""Edge cases for adapters/nvda/voice_switch.py."""

from types import SimpleNamespace
from unittest.mock import MagicMock, call

import config
import pytest
from dengjen_neural_voices.adapters.nvda import voice_switch

SECTION = "dengjen_neural_voices"
STANDARD_KEY = "en_US-amy-medium"
FAST_KEY = "en_US-amy+RT-medium"


def _voice(key, *, is_loaded=True, default_speaker=None):
    return SimpleNamespace(
        key=key,
        is_loaded=is_loaded,
        standard_variant_key=STANDARD_KEY,
        fast_variant_key=FAST_KEY,
        default_speaker=default_speaker,
        variant="fast" if "+RT" in key else "standard",
    )


class _FakeTTS:
    def __init__(self, voices):
        self._voices = {v.key: v for v in voices}
        self.speech_options = SimpleNamespace(voice=voices[0])
        self.speaker_reads = 0
        self.applied_speakers = []

    @property
    def voice(self):
        return self.speech_options.voice.key

    @voice.setter
    def voice(self, key):
        self.speech_options.voice = self._voices[key]

    @property
    def speaker(self):
        self.speaker_reads += 1
        return "Alice"

    @speaker.setter
    def speaker(self, value):
        self.applied_speakers.append(value)


def _hooks():
    return voice_switch.SwitchHooks(
        watch_load=MagicMock(),
        on_voice_ready=MagicMock(),
        on_load_failed=MagicMock(),
        refresh_gui=MagicMock(),
        reapply_scale=MagicMock(),
        forget_cached_choices=MagicMock(),
    )


def _switch(tts, hooks):
    switch = voice_switch.VoiceSwitch(lambda: tts, lambda: {STANDARD_KEY: None}, hooks)
    switch.install(tts._voices.values())
    return switch


@pytest.fixture(autouse=True)
def _no_saved_settings():
    config.conf["speech"][SECTION].clear()


@pytest.fixture
def cache(monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr(voice_switch, "phrase_cache", fake)
    return fake


def _loaded_switch(hooks):
    tts = _FakeTTS([_voice(STANDARD_KEY), _voice(FAST_KEY, default_speaker="Bob")])
    return tts, _switch(tts, hooks)


class TestSpeaker:
    def test_is_unknown_while_the_voice_loads(self):
        tts = _FakeTTS([_voice(STANDARD_KEY, is_loaded=False)])

        assert _switch(tts, _hooks()).speaker() is None
        assert tts.speaker_reads == 0

    def test_is_read_from_the_engine_once(self):
        tts = _FakeTTS([_voice(STANDARD_KEY)])
        switch = _switch(tts, _hooks())

        assert switch.speaker() == "Alice"
        assert switch.speaker() == "Alice"
        assert tts.speaker_reads == 1

    def test_a_chosen_speaker_belongs_to_the_voice_it_was_chosen_for(self):
        tts = _FakeTTS([_voice(STANDARD_KEY), _voice(FAST_KEY)])
        switch = _switch(tts, _hooks())
        switch.current_speaker = "Bob"

        tts.voice = FAST_KEY

        assert switch.current_speaker is None

    def test_a_chosen_speaker_is_applied_saved_and_drops_cached_phrases(self, cache):
        tts = _FakeTTS([_voice(STANDARD_KEY)])
        switch = _switch(tts, _hooks())

        switch.set_speaker("Bob")

        assert tts.applied_speakers == ["Bob"]
        assert config.conf["speech"][SECTION][STANDARD_KEY]["speaker"] == "Bob"
        cache.clear.assert_called_once_with()


class TestSwitch:
    def test_forgets_cached_choices_as_soon_as_it_starts(self):
        hooks = _hooks()
        _tts, switch = _loaded_switch(hooks)

        switch.set_variant("fast")

        hooks.forget_cached_choices.assert_called_once_with()

    def test_a_loaded_voice_refreshes_choices_and_drops_cached_phrases(self, cache):
        hooks = _hooks()
        _tts, switch = _loaded_switch(hooks)
        switch.set_variant("fast")
        (_voice_loading, on_ready, _on_failed), _ = hooks.watch_load.call_args
        hooks.forget_cached_choices.reset_mock()

        on_ready()

        hooks.forget_cached_choices.assert_called_once_with()
        hooks.refresh_gui.assert_called_once_with()
        cache.clear.assert_called_once_with()

    def test_a_voice_without_a_saved_speaker_uses_its_default(self):
        hooks = _hooks()
        _tts, switch = _loaded_switch(hooks)
        switch.set_variant("fast")
        (_voice_loading, on_ready, _on_failed), _ = hooks.watch_load.call_args

        on_ready()

        assert switch.current_speaker == "Bob"

    def test_is_in_progress_until_the_new_voice_loads(self):
        tts = _FakeTTS([_voice(STANDARD_KEY), _voice(FAST_KEY)])
        hooks = _hooks()
        switch = _switch(tts, hooks)

        switch.set_variant("fast")

        assert switch.in_progress
        (_voice_loading, on_ready, _on_failed), _ = hooks.watch_load.call_args
        on_ready()
        assert not switch.in_progress
        hooks.on_voice_ready.assert_called_once_with()

    def test_a_failed_load_returns_to_the_voice_it_left(self):
        tts = _FakeTTS([_voice(STANDARD_KEY), _voice(FAST_KEY)])
        hooks = _hooks()
        switch = _switch(tts, hooks)

        switch.set_variant("fast")
        (_voice_loading, _on_ready, on_failed), _ = hooks.watch_load.call_args
        on_failed(RuntimeError("corrupt"))

        assert tts.voice == STANDARD_KEY
        assert not switch.in_progress
        assert switch.selected == STANDARD_KEY

    def test_a_failed_load_waits_for_the_voice_it_returned_to(self):
        hooks = _hooks()
        tts, switch = _loaded_switch(hooks)
        switch.set_variant("fast")
        (_voice_loading, _on_ready, on_failed), _ = hooks.watch_load.call_args

        on_failed(RuntimeError("corrupt"))

        assert hooks.watch_load.call_args == call(
            tts.speech_options.voice, hooks.on_voice_ready, hooks.on_load_failed
        )


def _saved_variant():
    section = config.conf["speech"][SECTION]
    return section[STANDARD_KEY].get("variant") if STANDARD_KEY in section else None


class TestVariantSaving:
    def test_a_variant_is_not_saved_while_it_loads(self):
        _tts, switch = _loaded_switch(_hooks())

        switch.set_variant("fast")

        assert _saved_variant() is None

    def test_a_variant_is_saved_once_it_has_loaded(self):
        hooks = _hooks()
        _tts, switch = _loaded_switch(hooks)
        switch.set_variant("fast")
        (_voice_loading, on_ready, _on_failed), _ = hooks.watch_load.call_args

        on_ready()

        assert _saved_variant() == "fast"

    def test_a_loaded_variant_is_not_switched_away_from(self):
        hooks = _hooks()
        tts, switch = _loaded_switch(hooks)
        config.conf["speech"][SECTION][STANDARD_KEY] = {"variant": "standard"}
        switch.set_variant("fast")
        (_voice_loading, on_ready, _on_failed), _ = hooks.watch_load.call_args

        on_ready()

        assert tts.voice == FAST_KEY
        assert hooks.watch_load.call_count == 1

    def test_a_failed_load_keeps_the_variant_saved_before(self):
        hooks = _hooks()
        _tts, switch = _loaded_switch(hooks)
        config.conf["speech"][SECTION][STANDARD_KEY] = {"variant": "standard"}
        switch.set_variant("fast")
        (_voice_loading, _on_ready, on_failed), _ = hooks.watch_load.call_args

        on_failed(RuntimeError("corrupt"))

        assert _saved_variant() == "standard"

    def test_a_failed_load_with_no_variant_saved_before_saves_none(self):
        hooks = _hooks()
        _tts, switch = _loaded_switch(hooks)
        switch.set_variant("fast")
        (_voice_loading, _on_ready, on_failed), _ = hooks.watch_load.call_args

        on_failed(RuntimeError("corrupt"))

        assert _saved_variant() is None

    def test_the_variant_already_loaded_is_saved_at_once(self):
        hooks = _hooks()
        _tts, switch = _loaded_switch(hooks)

        switch.set_variant("standard")

        assert _saved_variant() == "standard"
        hooks.reapply_scale.assert_called_once_with()

    def test_the_variant_is_saved_as_it_was_given(self):
        hooks = _hooks()
        _tts, switch = _loaded_switch(hooks)
        switch.set_variant("Fast")
        (_voice_loading, on_ready, _on_failed), _ = hooks.watch_load.call_args

        on_ready()

        assert _saved_variant() == "Fast"

    def test_asking_again_for_a_loading_variant_does_not_save_it_early(self):
        hooks = _hooks()
        _tts, switch = _loaded_switch(hooks)
        switch.set_variant("fast")

        switch.set_variant("fast")

        assert _saved_variant() is None

    def test_a_pending_variant_is_kept_when_the_voice_is_selected_again(self):
        other = _voice("en_US-bob-medium")
        other.standard_variant_key = other.key
        other.fast_variant_key = "en_US-bob+RT-medium"
        tts = _FakeTTS(
            [_voice(STANDARD_KEY), _voice(FAST_KEY, default_speaker="Bob"), other]
        )
        hooks = _hooks()
        switch = voice_switch.VoiceSwitch(
            lambda: tts, lambda: {STANDARD_KEY: None, other.key: None}, hooks
        )
        switch.install(tts._voices.values())
        config.conf["speech"][SECTION][STANDARD_KEY] = {"variant": "standard"}
        switch.set_variant("fast")
        switch.set_voice(other.key)

        switch.set_voice(STANDARD_KEY)

        assert tts.voice == FAST_KEY
        (_voice_loading, on_ready, _on_failed), _ = hooks.watch_load.call_args
        on_ready()
        assert tts.voice == FAST_KEY
        assert _saved_variant() == "fast"

    def test_a_voice_switch_loads_the_saved_variant_and_keeps_it(self):
        hooks = _hooks()
        tts, switch = _loaded_switch(hooks)
        config.conf["speech"][SECTION][STANDARD_KEY] = {"variant": "fast"}

        switch.set_voice(STANDARD_KEY)

        assert tts.voice == FAST_KEY
        (_voice_loading, on_ready, _on_failed), _ = hooks.watch_load.call_args
        on_ready()
        assert tts.voice == FAST_KEY
        assert _saved_variant() == "fast"

    def test_an_unknown_variant_is_not_saved(self):
        _tts, switch = _loaded_switch(_hooks())

        switch.set_variant("turbo")

        assert _saved_variant() is None


class TestValidVoices:
    def test_name_the_language_and_quality_once_per_voice(self):
        voices = [
            SimpleNamespace(
                key=key, name="Amy", language="en_US", properties={"quality": "medium"}
            )
            for key in (STANDARD_KEY, FAST_KEY)
        ]

        entries = voice_switch.valid_voices(voices)

        assert entries == {
            STANDARD_KEY: (STANDARD_KEY, "Amy (en-US) - medium", "en_US")
        }

    def test_leave_out_a_missing_quality(self):
        voice = SimpleNamespace(
            key="kokoro", name="Kokoro", language="en", properties={}
        )

        entries = voice_switch.valid_voices([voice])

        assert entries["kokoro"][1] == "Kokoro (en)"
