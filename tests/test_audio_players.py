"""Tests for the focus pan and PlayerCache
(addon/synthDrivers/dengjen_neural_voices/adapters/nvda/audio_players.py)."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from dengjen_neural_voices.adapters.nvda import audio_players


@pytest.fixture
def created(monkeypatch):
    players = []

    def create(sample_rate, channels=1):
        player = MagicMock(sample_rate=sample_rate, channels=channels)
        players.append(player)
        return player

    monkeypatch.setattr(audio_players, "create_wave_player", create)
    return players


def _cache(volume=50, spatial=False):
    state = {"spatial": spatial, "disabled": 0}

    def disable():
        state["spatial"] = False
        state["disabled"] += 1

    cache = audio_players.PlayerCache(
        volume=lambda: volume,
        spatial_audio=lambda: state["spatial"],
        disable_spatial_audio=disable,
    )
    return cache, state


class TestPlayerCache:
    def test_one_player_is_opened_per_sample_rate_at_the_current_volume(self, created):
        cache, _ = _cache(volume=80)

        first = cache.get(22050)

        assert cache.get(22050) is first
        assert cache.get(16000) is not first
        assert [(p.sample_rate, p.channels) for p in created] == [
            (22050, 1),
            (16000, 1),
        ]
        first.setVolume.assert_called_once_with(all=0.8)

    def test_spatial_audio_opens_a_stereo_player(self, created):
        cache, _ = _cache(spatial=True)

        player = cache.get(22050)

        assert (player.channels, cache.players) == (2, {(22050, 2): player})

    @pytest.mark.parametrize("error", [TypeError("no channels"), OSError("bad format")])
    def test_a_stereo_failure_turns_spatial_audio_off_once(self, monkeypatch, error):
        def create(sample_rate, channels=1):
            if channels == 2:
                raise error
            return MagicMock(channels=channels)

        monkeypatch.setattr(audio_players, "create_wave_player", create)
        cache, state = _cache(spatial=True)

        player = cache.get(22050)

        assert (player.channels, state) == (1, {"spatial": False, "disabled": 1})
        assert cache.players == {22050: player}

    def test_a_stereo_failure_reuses_the_mono_player_already_open(
        self, created, monkeypatch
    ):
        cache, state = _cache()
        mono = cache.get(22050)

        def no_stereo(sample_rate, channels=1):
            raise OSError("bad format")

        monkeypatch.setattr(audio_players, "create_wave_player", no_stereo)
        state["spatial"] = True

        assert cache.get(22050) is mono
        assert cache.players == {22050: mono}

    def test_mono_and_stereo_players_of_one_rate_are_kept_apart(self, created):
        cache, state = _cache()
        mono = cache.get(22050)
        state["spatial"] = True

        stereo = cache.get(22050)

        assert cache.players == {22050: mono, (22050, 2): stereo}
        assert (mono.channels, stereo.channels) == (1, 2)

    def test_a_volume_change_reaches_every_player(self, created):
        cache, _ = _cache()
        cache.get(16000)
        cache.get(22050)

        cache.set_volume(25)

        assert [p.setVolume.call_args.kwargs for p in created] == [
            {"all": 0.25},
            {"all": 0.25},
        ]

    def test_close_all_closes_every_player_and_forgets_them(self, created):
        cache, _ = _cache()
        cache.get(16000)
        cache.get(22050)

        cache.close_all()

        assert [p.close.call_count for p in created] == [1, 1]
        assert cache.players == {}
        assert cache.get(16000) is created[2]


class TestFocusPan:
    @pytest.fixture
    def focus(self, monkeypatch):
        def install(location, screen_width=1000):
            monkeypatch.setitem(
                sys.modules,
                "api",
                SimpleNamespace(
                    getFocusObject=lambda: SimpleNamespace(location=location)
                ),
            )
            monkeypatch.setitem(
                sys.modules,
                "wx",
                SimpleNamespace(
                    SYS_SCREEN_X=0,
                    SystemSettings=SimpleNamespace(GetMetric=lambda _m: screen_width),
                ),
            )

        return install

    @pytest.mark.parametrize(
        "left, width, pan",
        [
            (0, 0, -1.0),
            (450, 100, 0.0),
            (700, 100, 0.5),
            (-500, 0, -1.0),
            (1500, 0, 1.0),
        ],
    )
    def test_the_pan_follows_the_focus_centre_across_the_screen(
        self, focus, left, width, pan
    ):
        focus(SimpleNamespace(left=left, width=width))

        assert audio_players.focus_pan() == pytest.approx(pan)

    def test_a_focus_with_no_location_is_centred(self, focus):
        focus(None)

        assert audio_players.focus_pan() == 0.0

    def test_an_unknown_screen_width_is_centred(self, focus):
        focus(SimpleNamespace(left=700, width=100), screen_width=0)

        assert audio_players.focus_pan() == 0.0

    def test_no_focus_object_is_centred(self, monkeypatch):
        monkeypatch.setitem(
            sys.modules, "api", SimpleNamespace(getFocusObject=lambda: None)
        )

        assert audio_players.focus_pan() == 0.0

    def test_a_failing_focus_lookup_is_centred(self, monkeypatch):
        def broken():
            raise RuntimeError("no focus")

        monkeypatch.setitem(sys.modules, "api", SimpleNamespace(getFocusObject=broken))

        assert audio_players.focus_pan() == 0.0


class TestCreateWavePlayer:
    def test_a_wave_player_is_opened_as_16_bit_audio(self, monkeypatch):
        opened = MagicMock()
        monkeypatch.setattr(audio_players, "WavePlayer", opened)

        player = audio_players.create_wave_player(22050, channels=2)

        assert player is opened.return_value
        opened.assert_called_once_with(
            channels=2, samplesPerSec=22050, bitsPerSample=16
        )
