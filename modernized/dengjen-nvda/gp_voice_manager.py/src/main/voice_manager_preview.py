"""Voice preview playback."""

import os
import tempfile
import winsound

from . import download_infra, helpers

with helpers.import_bundled_library():
    import miniaudio

PREVIEW_CHANNELS = 1
PREVIEW_SAMPLE_RATE = 22050


def play_remote_mp3(mp3_url: str) -> None:
    response = download_infra.get_with_cert_fallback(mp3_url)
    response.raise_for_status()
    decoded = miniaudio.decode(
        response.body, nchannels=PREVIEW_CHANNELS, sample_rate=PREVIEW_SAMPLE_RATE
    )
    with tempfile.TemporaryDirectory() as tempdir:
        wav_file = os.path.join(tempdir, "speaker_0.wav")
        miniaudio.wav_write_file(wav_file, decoded)
        winsound.PlaySound(wav_file, winsound.SND_FILENAME | winsound.SND_PURGE)
