"""RULE-058 (P0), SEC-010: PiperRTVoiceDownloader pin lookup, hash check and install."""

import json
import os
import re
from pathlib import Path

import pytest
import support
from support import STATE, ok

KEY = "en_US-fake-medium"
RT_KEY = "en_US-fake+RT-medium"
ARCHIVE_NAME = f"{RT_KEY}.tar.gz"
URL = f"https://huggingface.co/datasets/mush42/piper-rt/resolve/3bb19612bf875256fe00540149831e025d824080/{ARCHIVE_NAME}"


@pytest.fixture
def archive_bytes(tmp_path):
    path = support.make_tar(
        tmp_path / "built.tar.gz",
        [(f"{RT_KEY}.onnx", b"ONNX"), (f"{RT_KEY}.onnx.json", b'{"k": 1}')],
    )
    return path.read_bytes()


@pytest.fixture
def pinned(vd, monkeypatch, archive_bytes):
    """Pin ARCHIVE_NAME to the archive built above."""
    pin = vd.pins.RTArchivePin(len(archive_bytes), support.sha256_hex(archive_bytes))
    monkeypatch.setitem(vd.pins.RT_ARCHIVE_PINS, ARCHIVE_NAME, pin)
    return pin


@pytest.fixture
def rt_downloader(vd, make_voice, new_downloader):
    return new_downloader(
        vd.mod.PiperRTVoiceDownloader, make_voice(key=KEY, name="fake", rt=True)
    )


def test_rule058_downloader_needs_a_voice_with_rt_variant(vd, make_voice):
    with pytest.raises(ValueError, match="has no RT variant"):
        vd.mod.PiperRTVoiceDownloader(make_voice(key=KEY), lambda: None)


def test_rule058_downloader_remembers_rt_url_and_download_dir(vd, rt_downloader):
    assert rt_downloader.rt_download_url == URL
    assert rt_downloader.download_dir == os.path.join(str(vd.voices), ".downloads", KEY)


def test_rule058_download_returns_target_and_sha256(
    vd, serve, pinned, rt_downloader, archive_bytes
):
    fake = serve(ok(body=archive_bytes))
    target, digest = rt_downloader.download_voice_archive()
    assert fake.urls == [URL]
    assert fake.calls[0][2]["headers"] is None
    assert target == os.path.join(rt_downloader.download_dir, ARCHIVE_NAME)
    assert digest == support.sha256_hex(archive_bytes)
    assert Path(target).read_bytes() == archive_bytes
    assert rt_downloader.progress_dialog.updates == [
        (0, f"Downloading file: {ARCHIVE_NAME}"),
        (100, "Downloaded: 100%"),
    ]


def test_rule058_archive_without_pin_is_refused_before_any_request(
    vd, serve, rt_downloader
):
    fake = serve()
    with pytest.raises(
        RuntimeError, match=re.escape(f"No pin for archive {ARCHIVE_NAME}")
    ):
        rt_downloader.download_voice_archive()
    assert fake.calls == []


def test_rule058_matching_pin_installs_the_archive(
    vd, serve, pinned, rt_downloader, archive_bytes, installed_calls
):
    serve(ok(body=archive_bytes))
    rt_downloader.done_callback(rt_downloader.download_voice_archive())
    voice_dir = vd.voices / RT_KEY
    assert support.tree(voice_dir) == [
        f"{RT_KEY}.onnx",
        f"{RT_KEY}.onnx.json",
        "voice.json",
    ]
    assert json.loads((voice_dir / "voice.json").read_text())["name"] == "fake"
    assert installed_calls == ["success"]
    assert not os.path.exists(rt_downloader.download_dir)
    assert STATE.message_boxes[-1][0][0] == (
        f"Successfully downloaded fast variant of the voice  {KEY}.\n"
        "To use this voice, you need to restart NVDA.\n"
        "Do you want to restart NVDA now?"
    )


def test_rule058_sha256_mismatch_deletes_archive_and_installs_nothing(
    vd, serve, monkeypatch, pinned, rt_downloader, archive_bytes, installed_calls
):
    monkeypatch.setitem(
        vd.pins.RT_ARCHIVE_PINS,
        ARCHIVE_NAME,
        vd.pins.RTArchivePin(pinned.size, "0" * 64),
    )
    serve(ok(body=archive_bytes))
    result = rt_downloader.download_voice_archive()
    rt_downloader.done_callback(result)
    assert not os.path.exists(result[0])
    assert support.tree(vd.voices) == [".downloads", f".downloads/{KEY}"]
    assert installed_calls == []
    assert STATE.message_boxes[-1][0][0] == (
        f"Cannot download fast variant of the voice {KEY}.\nPlease check your connection and try again."
    )
    assert any("pinned SHA-256" in r[1] for r in support.LOG.at("error"))


def test_rule058_extraction_failure_deletes_archive(
    vd, serve, monkeypatch, rt_downloader, installed_calls
):
    junk = b"not a tar archive"
    pin = vd.pins.RTArchivePin(len(junk), support.sha256_hex(junk))
    monkeypatch.setitem(vd.pins.RT_ARCHIVE_PINS, ARCHIVE_NAME, pin)
    serve(ok(body=junk))
    result = rt_downloader.download_voice_archive()
    rt_downloader.done_callback(result)
    assert not os.path.exists(result[0])
    assert installed_calls == []
    assert STATE.message_boxes[-1][0][1] == "Download failed"
    assert support.LOG.at("exception")


def test_rule058_every_pinned_archive_has_a_sha256_and_positive_size(vd):
    pins = vd.pins.RT_ARCHIVE_PINS
    assert pins
    assert all(len(p.sha256) == 64 and p.size > 0 for p in pins.values())


@pytest.mark.intended_change
def test_sec010_archive_larger_than_pinned_size_is_stopped(
    vd, serve, monkeypatch, rt_downloader, archive_bytes
):
    pin = vd.pins.RTArchivePin(
        len(archive_bytes) - 10, support.sha256_hex(archive_bytes)
    )
    monkeypatch.setitem(vd.pins.RT_ARCHIVE_PINS, ARCHIVE_NAME, pin)
    serve(ok(body=archive_bytes))
    with pytest.raises(RuntimeError):
        rt_downloader.download_voice_archive()
    target = os.path.join(rt_downloader.download_dir, ARCHIVE_NAME)
    assert not os.path.exists(target) or os.path.getsize(target) <= pin.size
