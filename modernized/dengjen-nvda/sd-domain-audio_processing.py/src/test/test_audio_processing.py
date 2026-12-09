"""Characterization of audio_processing.py (RULE-012, 013, 014 pan gains, 015)."""

from array import array

import pytest


def pcm(*samples):
    return array("h", samples).tobytes()


def run(processor, *chunks):
    return [processor.process_chunk(chunk) for chunk in chunks]


def quiet_spike(value):
    """One sample in enough zeros that RMS stays under 0.01, so first gain is 1."""
    return pcm(value, *[0] * 19999)


def boosted_spike(value):
    """For 6554 <= abs(value) <= 32767 the first gain is exactly 4."""
    return pcm(value, *[0] * 399)


def test_constructor_defaults(make):
    p = make()
    assert (p.normalize, p.night_mode, p.spatial_audio, p.pan) == (
        False,
        False,
        False,
        0.0,
    )


def test_constructor_accepts_positional_arguments(make):
    p = make(True, True, True, 0.25)
    assert (p.normalize, p.night_mode, p.spatial_audio, p.pan) == (
        True,
        True,
        True,
        0.25,
    )


def test_no_effects_passes_full_range_samples_through(make):
    data = pcm(-32768, -31129, -1, 0, 1, 31129, 32767)
    assert make().process_chunk(data) == data


@pytest.mark.parametrize("flag", [{}, {"normalize": True}, {"night_mode": True}])
def test_rule015_empty_chunk_gives_empty_bytes(make, flag):
    assert make(**flag).process_chunk(b"") == b""


def test_rule015_single_byte_is_held_until_its_pair_arrives(make):
    data = pcm(-1234)
    assert run(make(), data[:1], data[1:]) == [b"", data]


def test_rule015_empty_chunk_keeps_the_held_byte(make):
    data = pcm(-1234)
    assert run(make(), data[:1], b"", data[1:]) == [b"", b"", data]


def test_rule015_odd_chunk_emits_whole_samples_and_carries_last_byte(make):
    data = pcm(111, -222)
    assert run(make(), data[:3], data[3:]) == [pcm(111), pcm(-222)]


def test_rule015_flush_drops_leftover_byte_and_returns_empty(make):
    p = make()
    assert p.process_chunk(b"\x7f") == b""
    assert p.flush() == b""
    assert p.process_chunk(pcm(1000)) == pcm(1000)


def test_rule015_flush_on_new_processor_returns_empty(make):
    assert make().flush() == b""


SIGNAL = pcm(1000, -1000, 32767, -32768)

# Normalisation is left out: its gain depends on where the chunks are cut.
SPLIT_INVARIANT = {
    "none": ({}, SIGNAL),
    "night": ({"night_mode": True}, pcm(220, -88, 7155, -2915)),
    "spatial": (
        {"spatial_audio": True},
        pcm(707, 707, -707, -707, 23169, 23169, -23170, -23170),
    ),
    "night_spatial": (
        {"night_mode": True, "spatial_audio": True},
        pcm(155, 155, -62, -62, 5059, 5059, -2061, -2061),
    ),
}


@pytest.mark.parametrize("split", range(9))
@pytest.mark.parametrize("name", SPLIT_INVARIANT)
def test_rule015_any_two_way_split_matches_one_chunk(make, name, split):
    flags, expected = SPLIT_INVARIANT[name]
    out = run(make(**flags), SIGNAL[:split], SIGNAL[split:])
    assert b"".join(out) == expected


@pytest.mark.parametrize("name", SPLIT_INVARIANT)
def test_rule015_byte_by_byte_feed_matches_one_chunk(make, name):
    flags, expected = SPLIT_INVARIANT[name]
    chunks = [SIGNAL[i : i + 1] for i in range(len(SIGNAL))]
    assert b"".join(run(make(**flags), *chunks)) == expected


@pytest.mark.parametrize(
    ("split", "expected"),
    [
        (0, pcm(564, 9250)),
        (1, pcm(564, 9250)),
        (2, pcm(4000, 31128)),
        (3, pcm(4000, 31128)),
        (4, pcm(564, 9250)),
    ],
)
def test_rule012_rule015_normalised_output_depends_on_chunking(make, split, expected):
    data = pcm(1000, 16384)
    out = run(make(normalize=True), data[:split], data[split:])
    assert b"".join(out) == expected


def test_rule012_loud_chunk_is_reduced_truncating_toward_zero(make):
    out = make(normalize=True).process_chunk(pcm(16384, -16384))
    assert out == pcm(6553, -6553)


def test_rule012_rms_is_taken_over_the_whole_chunk(make):
    out = make(normalize=True).process_chunk(pcm(30000, 0, 0, 0))
    assert out == pcm(13106, 0, 0, 0)


@pytest.mark.parametrize(
    ("sample", "expected"),
    [(1000, 4000), (1638, 6552), (1639, 6553)],
)
def test_rule012_gain_is_capped_at_four(make, sample, expected):
    out = make(normalize=True).process_chunk(pcm(sample, -sample))
    assert out == pcm(expected, -expected)


@pytest.mark.parametrize(
    ("sample", "expected"),
    [(0, 0), (327, 327), (328, 1312)],
)
def test_rule012_silence_threshold_is_rms_001(make, sample, expected):
    out = make(normalize=True).process_chunk(pcm(sample, -sample))
    assert out == pcm(expected, -expected)


def test_rule012_gain_smooths_085_015_across_chunks(make):
    out = run(make(normalize=True), pcm(1000), pcm(8192), pcm(8192))
    assert out == [pcm(4000), pcm(28835), pcm(25493)]


def test_rule012_silent_first_chunk_sets_gain_one_then_smooths(make):
    out = run(make(normalize=True), pcm(100), pcm(16384))
    assert out == [pcm(100), pcm(14909)]


def test_rule012_later_silent_chunk_keeps_and_applies_gain(make):
    out = run(make(normalize=True), pcm(1000), pcm(100), pcm(8192))
    assert out == [pcm(4000), pcm(400), pcm(28835)]


def test_rule012_empty_and_partial_chunks_do_not_set_gain(make):
    data = pcm(1000)
    out = run(make(normalize=True), b"", data[:1], data[1:])
    assert out == [b"", b"", pcm(4000)]


def test_rule012_flush_keeps_gain(make):
    p = make(normalize=True)
    assert p.process_chunk(pcm(1000)) == pcm(4000)
    p.flush()
    assert p.process_chunk(pcm(100)) == pcm(400)


@pytest.mark.parametrize(
    ("sample", "expected"),
    [(31127, 31127), (31128, 31128), (31129, 31128), (32767, 31128)],
)
def test_rule012_positive_ceiling_at_gain_one(make, sample, expected):
    out = make(normalize=True).process_chunk(quiet_spike(sample))
    assert out == quiet_spike(expected)


@pytest.mark.parametrize(
    ("sample", "expected"),
    [(7781, 31124), (7782, 31128), (7783, 31128), (32000, 31128)],
)
def test_rule012_positive_ceiling_at_gain_four(make, sample, expected):
    out = make(normalize=True).process_chunk(boosted_spike(sample))
    assert out == boosted_spike(expected)


@pytest.mark.parametrize("sample", [-31127, -31128])
def test_rule012_negative_within_ceiling_unchanged_at_gain_one(make, sample):
    out = make(normalize=True).process_chunk(quiet_spike(sample))
    assert out == quiet_spike(sample)


@pytest.mark.parametrize(
    ("sample", "expected"),
    [(-7781, -31124), (-7782, -31128)],
)
def test_rule012_negative_within_ceiling_unchanged_at_gain_four(make, sample, expected):
    out = make(normalize=True).process_chunk(boosted_spike(sample))
    assert out == boosted_spike(expected)


@pytest.mark.intended_change
@pytest.mark.parametrize("sample", [-31129, -32768])
def test_rule012_negative_ceiling_at_gain_one(make, sample):
    out = make(normalize=True).process_chunk(quiet_spike(sample))
    assert out == quiet_spike(-31128)


@pytest.mark.intended_change
@pytest.mark.parametrize("sample", [-7783, -8192, -32000, -32768])
def test_rule012_negative_ceiling_at_gain_four(make, sample):
    out = make(normalize=True).process_chunk(boosted_spike(sample))
    assert out == boosted_spike(-31128)


@pytest.mark.intended_change
def test_rule012_negative_ceiling_at_smoothed_gain(make):
    out = run(make(normalize=True), pcm(1000), pcm(-16384))
    assert out == [pcm(4000), pcm(-31128)]


@pytest.mark.intended_change
def test_rule012_negative_ceiling_applies_before_night_mode(make):
    p = make(normalize=True, night_mode=True)
    assert run(p, pcm(1000), pcm(-16384)) == [pcm(880), pcm(-6320)]


@pytest.mark.intended_change
def test_rule012_negative_ceiling_applies_before_spatial(make):
    p = make(normalize=True, spatial_audio=True)
    out = run(p, pcm(1000), pcm(-16384))
    assert out == [pcm(2828, 2828), pcm(-22010, -22010)]


def test_rule013_low_pass_then_gain(make):
    out = make(night_mode=True).process_chunk(pcm(1000, 1000, 1000))
    assert out == pcm(220, 352, 431)


def test_rule013_both_steps_truncate_toward_zero(make):
    assert make(night_mode=True).process_chunk(pcm(-1004)) == pcm(-220)


def test_rule012_rule013_night_mode_does_not_apply_normalise_ceiling(make):
    out = make(night_mode=True).process_chunk(pcm(-32768, -32768))
    assert out == pcm(-7208, -11534)


def test_rule013_filter_state_carries_across_chunks(make):
    out = run(make(night_mode=True), pcm(1000), pcm(1000))
    assert out == [pcm(220), pcm(352)]


def test_rule013_flush_keeps_filter_state(make):
    p = make(night_mode=True)
    assert p.process_chunk(pcm(1000)) == pcm(220)
    p.flush()
    assert p.process_chunk(pcm(1000)) == pcm(352)


@pytest.mark.parametrize(
    ("pan", "expected"),
    [
        (-1.0, pcm(10000, 0, -10000, 0)),
        (-0.5, pcm(9238, 3826, -9238, -3826)),
        (0.0, pcm(7071, 7071, -7071, -7071)),
        (0.5, pcm(3826, 9238, -3826, -9238)),
        (1.0, pcm(0, 10000, 0, -10000)),
    ],
)
def test_rule014_constant_power_stereo_gains(make, pan, expected):
    p = make(spatial_audio=True, pan=pan)
    assert p.process_chunk(pcm(10000, -10000)) == expected


@pytest.mark.parametrize(
    ("pan", "clamped"),
    [
        (-1.5, -1.0),
        (1.5, 1.0),
        (float("-inf"), -1.0),
        (float("inf"), 1.0),
        (float("nan"), 1.0),
    ],
)
def test_rule014_out_of_range_and_nan_pan_are_clamped(make, pan, clamped):
    assert make(pan=pan).pan == clamped


@pytest.mark.parametrize(
    ("pan", "expected"),
    [
        (-7.0, pcm(1000, 0)),
        (7.0, pcm(0, 1000)),
        (float("nan"), pcm(0, 1000)),
    ],
)
def test_rule014_clamped_pan_drives_the_gains(make, pan, expected):
    p = make(spatial_audio=True, pan=pan)
    assert p.process_chunk(pcm(1000)) == expected


@pytest.mark.parametrize(
    ("pan", "expected"),
    [(-1.0, pcm(-32768, 0, 32767, 0)), (1.0, pcm(0, -32768, 0, 32767))],
)
def test_rule012_rule014_spatial_does_not_apply_normalise_ceiling(make, pan, expected):
    p = make(spatial_audio=True, pan=pan)
    assert p.process_chunk(pcm(-32768, 32767)) == expected


def test_rule014_pan_is_ignored_without_spatial_audio(make):
    assert make(pan=1.0).process_chunk(pcm(1000)) == pcm(1000)


def test_rule014_pan_assigned_after_construction_does_not_move_gains(make):
    p = make(spatial_audio=True, pan=-1.0)
    p.pan = 1.0
    assert p.process_chunk(pcm(1000)) == pcm(1000, 0)


@pytest.mark.parametrize(
    ("flag", "expected"),
    [
        ("normalize", pcm(4000)),
        ("night_mode", pcm(220)),
        ("spatial_audio", pcm(707, 707)),
    ],
)
def test_effect_flag_assigned_after_construction_takes_effect(make, flag, expected):
    p = make()
    setattr(p, flag, True)
    assert p.process_chunk(pcm(1000)) == expected


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ({"normalize": True, "night_mode": True}, pcm(880, 1408)),
        ({"normalize": True, "spatial_audio": True}, pcm(2828, 2828, 2828, 2828)),
        ({"night_mode": True, "spatial_audio": True}, pcm(155, 155, 248, 248)),
        (
            {"normalize": True, "night_mode": True, "spatial_audio": True},
            pcm(622, 622, 995, 995),
        ),
    ],
)
def test_rule012_rule013_rule014_order_is_normalise_night_spatial(
    make, flags, expected
):
    assert make(**flags).process_chunk(pcm(1000, 1000)) == expected
