"""Voice preview playback."""

import os
import tempfile
import winsound

from . import download_infra, helpers

with helpers.import_bundled_library():
    import miniaudio

PREVIEW_CHANNELS = 1
PREVIEW_SAMPLE_RATE = 22050
MAX_PREVIEW_BYTES = 5 * 1024 * 1024


def play_remote_mp3(mp3_url: str) -> None:
    mp3 = download_infra.fetch_bytes(mp3_url, max_bytes=MAX_PREVIEW_BYTES)
    decoded = miniaudio.decode(
        mp3, nchannels=PREVIEW_CHANNELS, sample_rate=PREVIEW_SAMPLE_RATE
    )
    with tempfile.TemporaryDirectory() as tempdir:
        wav_file = os.path.join(tempdir, "speaker_0.wav")
        miniaudio.wav_write_file(wav_file, decoded)
        winsound.PlaySound(wav_file, winsound.SND_FILENAME | winsound.SND_PURGE)
