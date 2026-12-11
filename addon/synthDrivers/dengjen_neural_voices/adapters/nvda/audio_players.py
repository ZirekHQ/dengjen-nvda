from logHandler import log
from nvwave import WavePlayer


def focus_pan() -> float:
    """Return the focus centre's horizontal position from -1.0 (left) to 1.0 (right), or 0.0 when unknown."""
    try:
        import api
        import wx

        obj = api.getFocusObject()
        if obj is None or obj.location is None:
            return 0.0
        loc = obj.location
        screen_width = wx.SystemSettings.GetMetric(wx.SYS_SCREEN_X)
        if screen_width <= 0:
            return 0.0
        centre_x = loc.left + loc.width / 2.0
        pan = (centre_x / screen_width) * 2.0 - 1.0
        return max(-1.0, min(1.0, pan))
    except Exception:
        return 0.0


def create_wave_player(sample_rate, channels=1):
    return WavePlayer(channels=channels, samplesPerSec=sample_rate, bitsPerSample=16)


class PlayerCache:
    """Keeps one wave player per sample rate and channel count.

    `volume` returns the volume from 0 to 100 that a new player starts at.
    `spatial_audio` says whether new players are stereo. When stereo playback
    fails, `disable_spatial_audio` is called and a mono player is used instead.
    """

    def __init__(self, volume, spatial_audio, disable_spatial_audio):
        self._volume = volume
        self._spatial_audio = spatial_audio
        self._disable_spatial_audio = disable_spatial_audio
        self.players = {}

    def get(self, sample_rate):
        channels = 2 if self._spatial_audio() else 1
        key = sample_rate if channels == 1 else (sample_rate, channels)
        if key not in self.players:
            player, key = self._open(sample_rate, channels)
            player.setVolume(all=self._volume() / 100)
            self.players[key] = player
        return self.players[key]

    def _open(self, sample_rate, channels):
        if channels == 1:
            return create_wave_player(sample_rate), sample_rate
        try:
            player = create_wave_player(sample_rate, channels=channels)
            return player, (sample_rate, channels)
        except (TypeError, OSError):
            log.warning(
                "Stereo playback is unavailable; turning spatial audio off",
                exc_info=True,
            )
            self._disable_spatial_audio()
            existing = self.players.get(sample_rate)
            return existing or create_wave_player(sample_rate), sample_rate

    def set_volume(self, value):
        for player in self.players.values():
            player.setVolume(all=value / 100)

    def close_all(self):
        for player in self.players.values():
            player.close()
        self.players.clear()
