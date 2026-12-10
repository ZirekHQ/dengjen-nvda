import pytest
from configobj.validate import VdtValueTooBigError
from support import APPLY_FAILED, Synth, invalid_number_log

FULL = {
    "pitch": "50",
    "volume": "80",
    "rate": "60",
    "speaker": "spk_1",
    "variant": "fast",
    "voice": "new-voice",
}
FULL_SETS = [
    ("voice", "new-voice"),
    ("variant", "fast"),
    ("speaker", "spk_1"),
    ("rate", 60),
    ("volume", 80),
    ("pitch", 50),
]
NUMBERS = ["rate", "volume", "pitch"]


def test_rule037_settings_are_applied_in_fixed_order(manager, nvda):
    synth = Synth()
    assert manager.apply_profile_dict(FULL, synth) is True
    assert synth.sets == FULL_SETS
    assert nvda.log.calls == []


def test_rule037_unchanged_voice_is_not_set_again(manager):
    synth = Synth(voice="same")
    synth.__dict__.update(variant="fast", speaker="spk_1")
    profile = {"voice": "same", "variant": "fast", "speaker": "spk_1"}
    assert manager.apply_profile_dict(profile, synth) is True
    assert synth.sets == [("variant", "fast"), ("speaker", "spk_1")]


@pytest.mark.parametrize("empty", ["", None, 0])
def test_rule037_falsy_names_are_skipped(manager, empty):
    synth = Synth()
    profile = {"voice": empty, "variant": empty, "speaker": empty}
    assert manager.apply_profile_dict(profile, synth) is True
    assert synth.sets == []


@pytest.mark.parametrize("field", NUMBERS)
@pytest.mark.parametrize(
    "raw, applied",
    [
        (-1, 0),
        ("-20", 0),
        (0, 0),
        (1, 1),
        (99, 99),
        (100, 100),
        (101, 100),
        ("150", 100),
        (" 42 ", 42),
        (55.9, 55),
        (-0.5, 0),
        (True, 1),
    ],
)
def test_rule037_numbers_are_converted_and_clamped(manager, field, raw, applied):
    synth = Synth()
    assert manager.apply_profile_dict({field: raw}, synth) is True
    assert synth.sets == [(field, applied)]
    assert type(synth.sets[0][1]) is int


@pytest.mark.parametrize("field", NUMBERS)
@pytest.mark.parametrize("raw", ["fast", "", "55.5", [], {}, float("nan")])
def test_rule037_bad_number_is_skipped_and_logged(manager, nvda, field, raw):
    synth = Synth()
    assert manager.apply_profile_dict({field: raw}, synth) is True
    assert synth.sets == []
    assert nvda.log.calls == [invalid_number_log(field, raw)]
    assert isinstance(nvda.log.active_errors[0], (ValueError, TypeError))


@pytest.mark.parametrize("field", NUMBERS)
def test_rule037_none_number_is_skipped_silently(manager, nvda, field):
    synth = Synth()
    assert manager.apply_profile_dict({field: None}, synth) is True
    assert synth.sets == []
    assert nvda.log.calls == []


def test_rule037_true_even_when_every_number_is_invalid(manager, nvda):
    synth = Synth()
    profile = {"rate": "a", "volume": "b", "pitch": "c"}
    assert manager.apply_profile_dict(profile, synth) is True
    assert synth.sets == []
    assert nvda.log.calls == [
        invalid_number_log("rate", "a"),
        invalid_number_log("volume", "b"),
        invalid_number_log("pitch", "c"),
    ]


def test_rule037_bad_number_does_not_stop_later_settings(manager):
    synth = Synth()
    profile = {"rate": "bad", "volume": "30", "pitch": 40}
    assert manager.apply_profile_dict(profile, synth) is True
    assert synth.sets == [("volume", 30), ("pitch", 40)]


@pytest.mark.parametrize("empty", [{}, None])
def test_rule037_empty_profile_returns_false(manager, nvda, empty):
    synth = Synth()
    assert manager.apply_profile_dict(empty, synth) is False
    assert synth.sets == []
    assert nvda.log.calls == []


@pytest.mark.intended_change
def test_rule037_a_voice_the_synth_does_not_list_is_skipped_and_numbers_still_apply(
    manager,
):
    synth = Synth(available={"other-voice": object()})
    assert manager.apply_profile_dict(FULL, synth) is True
    assert synth.sets == FULL_SETS[1:]


@pytest.mark.intended_change
def test_rule037_a_skipped_voice_is_logged_at_debug(manager, nvda):
    synth = Synth(available={"other-voice": object()})
    manager.apply_profile_dict(FULL, synth)
    assert nvda.log.calls == [
        ("debug", ("Dengjen: app profile voice 'new-voice' is not installed",), {})
    ]


def test_rule037_a_voice_the_synth_lists_is_applied(manager):
    synth = Synth(available={"new-voice": object()})
    assert manager.apply_profile_dict(FULL, synth) is True
    assert synth.sets == FULL_SETS


def test_rule037_unknown_keys_only_returns_true_and_sets_nothing(manager):
    synth = Synth()
    assert manager.apply_profile_dict({"inflection": 10}, synth) is True
    assert synth.sets == []


@pytest.mark.parametrize(
    "failing, done",
    [("voice", 0), ("variant", 1), ("speaker", 2), ("rate", 3), ("pitch", 5)],
)
def test_rule037_error_partway_keeps_earlier_changes_and_returns_false(
    manager, nvda, failing, done
):
    error = RuntimeError("synth refused")
    synth = Synth(failing={failing: error})
    assert manager.apply_profile_dict(FULL, synth) is False
    assert synth.sets == FULL_SETS[:done]
    assert nvda.log.calls == [("exception", (APPLY_FAILED,), {})]
    assert nvda.log.active_errors == [error]


@pytest.mark.intended_change
@pytest.mark.parametrize("error", [ValueError("no"), TypeError("no")])
@pytest.mark.parametrize("field", NUMBERS)
def test_rule037_synth_value_error_on_a_number_returns_false(
    manager, nvda, field, error
):
    synth = Synth(failing={field: error})
    assert manager.apply_profile_dict(FULL, synth) is False
    assert nvda.log.calls == [("exception", (APPLY_FAILED,), {})]
    assert nvda.log.active_errors == [error]


def test_rule037_synth_value_error_on_voice_returns_false(manager):
    synth = Synth(failing={"voice": ValueError("no such voice")})
    assert manager.apply_profile_dict(FULL, synth) is False
    assert synth.sets == []


def test_rule037_infinite_number_aborts_the_apply(manager, nvda):
    synth = Synth()
    profile = {"rate": 10, "volume": float("inf"), "pitch": 20}
    assert manager.apply_profile_dict(profile, synth) is False
    assert synth.sets == [("rate", 10)]
    assert nvda.log.calls == [("exception", (APPLY_FAILED,), {})]


def test_rule037_unreadable_voice_returns_false(manager):
    class BrokenSynth:
        @property
        def voice(self):
            raise RuntimeError("no voice loaded")

    assert manager.apply_profile_dict({"voice": "v"}, BrokenSynth()) is False


def test_rule037_non_mapping_profile_returns_false(manager, nvda):
    assert manager.apply_profile_dict(["rate"], Synth()) is False
    assert nvda.log.calls == [("exception", (APPLY_FAILED,), {})]


def test_rule037_apply_for_exe_applies_and_logs_the_given_name(manager, nvda):
    manager.set_profile("code.exe", voice="piper:code", rate=70)
    synth = Synth()
    assert manager.apply_for_exe("Code.EXE", synth) is True
    assert synth.sets == [("voice", "piper:code"), ("rate", 70)]
    message = "Dengjen: applied app profile for 'Code.EXE'"
    assert nvda.log.calls == [("debug", (message,), {})]


@pytest.mark.parametrize("exe", ["nonexistent.exe", "", "__many__", "__spec__"])
def test_rule037_apply_for_exe_without_a_profile_returns_false(manager, nvda, exe):
    synth = Synth()
    assert manager.apply_for_exe(exe, synth) is False
    assert synth.sets == []
    assert nvda.log.calls == []


def test_rule037_failed_apply_for_exe_does_not_log_applied(manager, nvda):
    manager.set_profile("code.exe", rate=70)
    synth = Synth(failing={"rate": RuntimeError("no")})
    assert manager.apply_for_exe("code.exe", synth) is False
    assert nvda.log.calls == [("exception", (APPLY_FAILED,), {})]


def test_rule037_apply_for_exe_raises_on_stored_out_of_range_value(manager, nvda):
    nvda.seed({"code.exe": {"rate": "150"}})
    synth = Synth()
    with pytest.raises(VdtValueTooBigError):
        manager.apply_for_exe("code.exe", synth)
    assert synth.sets == []


def test_rule037_apply_for_exe_clamps_it_when_listed_first(manager, nvda):
    nvda.seed({"code.exe": {"rate": "150"}})
    manager.list_profiles()
    synth = Synth()
    assert manager.apply_for_exe("code.exe", synth) is True
    assert synth.sets == [("rate", 100)]
