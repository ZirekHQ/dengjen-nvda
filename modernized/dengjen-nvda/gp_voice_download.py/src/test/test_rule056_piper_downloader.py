"""RULE-056 (P0), RULE-057 (P0), SEC-010: PiperVoiceDownloader download and install."""

import json
import os
from pathlib import Path

import pytest
import support
from support import STATE, ok

KEY = "en_US-lessac-medium"
BASE = "en/en_US/lessac/medium"
BODIES = {
    f"{BASE}/{KEY}.onnx": b"ONNXDATA",
    f"{BASE}/{KEY}.onnx.json": b'{"audio": {"sample_rate": 22050}}',
    f"{BASE}/MODEL_CARD": b"model card text",
}


def serve_bodies(serve, bodies=BODIES):
    return serve(*[ok(body=b) for b in bodies.values()])


def run(downloader):
    """Download then install, as BaseVoiceDownloader does on its worker thread."""
    downloader.done_callback(downloader.download_voice_files())


def test_rule056_download_writes_files_under_download_dir_and_returns_md5(
    vd, serve, make_voice, new_downloader
):
    fake = serve_bodies(serve)
    voice = make_voice(bodies=BODIES)
    downloader = new_downloader(vd.mod.PiperVoiceDownloader, voice)
    result = downloader.download_voice_files()
    assert fake.urls == [f.download_url for f in voice.files]
    assert [(f.file_path, target, md5) for f, target, md5 in result] == [
        (
            path,
            os.path.join(str(vd.voices), ".downloads", KEY, *path.split("/")),
            support.md5_hex(body),
        )
        for path, body in BODIES.items()
    ]
    for _file, target, _md5 in result:
        assert Path(target).read_bytes() == BODIES[_file.file_path]


def test_rule056_download_reports_file_name_then_percent(
    vd, serve, make_voice, new_downloader
):
    serve_bodies(serve, {f"{BASE}/{KEY}.onnx": b"ONNXDATA"})
    downloader = new_downloader(vd.mod.PiperVoiceDownloader, make_voice())
    downloader.download_voice_files()
    assert downloader.progress_dialog.updates == [
        (0, f"Downloading file: {KEY}.onnx"),
        (100, "Downloaded: 100%"),
    ]


def test_rule056_matching_hashes_install_files_flat_with_piper_sidecar(
    vd, serve, make_voice, new_downloader, installed_calls
):
    serve_bodies(serve)
    downloader = new_downloader(vd.mod.PiperVoiceDownloader, make_voice(bodies=BODIES))
    run(downloader)
    voice_dir = vd.voices / KEY
    assert support.tree(voice_dir) == [
        "MODEL_CARD",
        f"{KEY}.onnx",
        f"{KEY}.onnx.json",
        "voice.json",
    ]
    assert (voice_dir / f"{KEY}.onnx").read_bytes() == b"ONNXDATA"
    assert json.loads((voice_dir / "voice.json").read_text()) == {
        "model_type": "piper",
        "name": "lessac",
        "language": "en_US",
        "description": "",
    }
    assert installed_calls == ["success"]
    assert not os.path.exists(downloader.download_dir)


def test_rule056_success_dialog_text(vd, serve, make_voice, new_downloader):
    serve_bodies(serve)
    run(new_downloader(vd.mod.PiperVoiceDownloader, make_voice(bodies=BODIES)))
    ((args, _kwargs),) = STATE.message_boxes
    assert args[0] == (
        f"Successfully downloaded voice  {KEY}.\n"
        "To use this voice, you need to restart NVDA.\n"
        "Do you want to restart NVDA now?"
    )
    assert args[1] == "Voice downloaded"


def test_rule056_yes_to_restart_schedules_core_restart(
    vd, serve, make_voice, new_downloader
):
    serve_bodies(serve)
    STATE.message_box_result = 2  # wx.YES
    run(new_downloader(vd.mod.PiperVoiceDownloader, make_voice(bodies=BODIES)))
    assert [ms for ms, _fn in STATE.later_calls] == [200]


def test_rule056_hash_mismatch_deletes_bad_file_and_installs_nothing(
    vd, serve, make_voice, new_downloader, installed_calls
):
    serve_bodies(serve)
    voice = make_voice(bodies=BODIES)
    voice.files[1].md5hash = "0" * 32
    downloader = new_downloader(vd.mod.PiperVoiceDownloader, voice)
    run(downloader)
    left = support.tree(downloader.download_dir)
    assert f"{BASE}/{KEY}.onnx.json" not in left
    assert f"{BASE}/{KEY}.onnx" in left and f"{BASE}/MODEL_CARD" in left
    assert not (vd.voices / KEY).exists()
    assert installed_calls == []
    assert any("File hashes do not match" in r[1] for r in support.LOG.at("error"))


def test_rule056_failure_dialog_text(vd, serve, make_voice, new_downloader):
    serve_bodies(serve)
    voice = make_voice(bodies=BODIES)
    voice.files[0].md5hash = "bad"
    run(new_downloader(vd.mod.PiperVoiceDownloader, voice))
    ((args, kwargs),) = STATE.message_boxes
    assert (
        args[0]
        == f"Cannot download voice {KEY}.\nPlease check your connection and try again."
    )
    assert args[1] == "Download failed"
    assert kwargs["style"] == 512


def test_rule056_failed_http_status_fails_the_download(
    vd, serve, make_voice, new_downloader
):
    serve(support.FakeResponse(404))
    downloader = new_downloader(vd.mod.PiperVoiceDownloader, make_voice())
    with pytest.raises(RuntimeError, match="status 404"):
        downloader.download_voice_files()


def test_rule056_copy_failure_fails_the_install_and_reports_failure(
    vd, serve, make_voice, new_downloader, installed_calls
):
    serve_bodies(serve)
    downloader = new_downloader(vd.mod.PiperVoiceDownloader, make_voice(bodies=BODIES))
    result = downloader.download_voice_files()
    os.remove(result[1][1])
    downloader.done_callback(result)
    assert installed_calls == []
    assert STATE.message_boxes[-1][0][1] == "Download failed"


@pytest.mark.intended_change
def test_rule056_copy_failure_leaves_no_voice_listed_or_installed(
    vd, serve, make_voice, new_downloader
):
    serve_bodies(serve)
    downloader = new_downloader(vd.mod.PiperVoiceDownloader, make_voice(bodies=BODIES))
    result = downloader.download_voice_files()
    os.remove(
        result[1][1]
    )  # second file vanishes, so its copy fails after the first succeeded
    downloader.done_callback(result)
    assert not (vd.voices / KEY).exists()
    leftovers = [p for p in support.tree(vd.voices) if not p.startswith(".downloads")]
    assert leftovers == []


# RULE-057 intended: catalog paths and keys are contained.
ESCAPING_PATHS = [
    "../../evil.onnx",
    "a/../../evil.onnx",
    "<TMP>/abs_dir/evil.onnx",
    "C:/evil.onnx",
    "C:evil.onnx",
    "..\\evil.onnx",
]


def attempt(vd, new_downloader, voice):
    """Run download and install, returning the exception (if any) instead of raising."""
    try:
        run(new_downloader(vd.mod.PiperVoiceDownloader, voice))
    except Exception as exc:
        return exc
    return None


@pytest.mark.intended_change
@pytest.mark.parametrize("path", ESCAPING_PATHS)
def test_rule057_catalog_file_path_that_escapes_is_rejected_before_any_write(
    vd, serve, make_voice, new_downloader, path
):
    path = path.replace("<TMP>", str(vd.root.parent))
    serve(ok(body=b"EVIL"))
    attempt(vd, new_downloader, make_voice(bodies={path: b"EVIL"}))
    written = [p for p in support.tree(vd.root.parent) if p.endswith("evil.onnx")]
    assert written == []
    assert not (vd.voices / KEY).exists()


@pytest.mark.intended_change
@pytest.mark.parametrize("path", ESCAPING_PATHS)
def test_rule057_escaping_file_path_raises(vd, serve, make_voice, new_downloader, path):
    path = path.replace("<TMP>", str(vd.root.parent))
    serve(ok(body=b"EVIL"))
    voice = make_voice(bodies={path: b"EVIL"})
    with pytest.raises(ValueError):
        downloader = new_downloader(vd.mod.PiperVoiceDownloader, voice)
        downloader.download_voice_files()


@pytest.mark.intended_change
@pytest.mark.parametrize("key", ["../escape", "../../escape", "a/b", "a\\b", "C:x"])
def test_rule057_voice_key_that_escapes_is_rejected_before_any_write(
    vd, serve, make_voice, new_downloader, key, tmp_path
):
    serve(ok(body=b"X"))
    voice = make_voice(key=key, bodies={f"{BASE}/a.onnx": b"X"})
    attempt(vd, new_downloader, voice)
    allowed = {"root", "root/data", "root/voices", "root/voices/.downloads"}
    assert set(support.tree(tmp_path)) <= allowed


@pytest.mark.intended_change
def test_rule057_absolute_voice_key_does_not_write_outside_voices(
    vd, serve, make_voice, new_downloader, tmp_path
):
    outside = tmp_path / "outside_key"
    serve(ok(body=b"X"))
    error = attempt(
        vd,
        new_downloader,
        make_voice(key=str(outside), bodies={f"{BASE}/a.onnx": b"X"}),
    )
    assert error is not None or STATE.message_boxes[-1][0][1] == "Download failed"
    assert not outside.exists()


@pytest.mark.intended_change
def test_sec010_file_larger_than_catalog_size_is_stopped_and_not_kept(
    vd, serve, make_voice, new_downloader
):
    serve(ok(body=b"A" * 50))
    voice = make_voice(bodies={f"{BASE}/{KEY}.onnx": b"short"})  # catalog size 5
    downloader = new_downloader(vd.mod.PiperVoiceDownloader, voice)
    with pytest.raises(RuntimeError):
        downloader.download_voice_files()
    target = os.path.join(downloader.download_dir, *f"{BASE}/{KEY}.onnx".split("/"))
    assert not os.path.exists(target) or os.path.getsize(target) <= 5


def test_sec010_file_exactly_at_catalog_size_is_accepted(
    vd, serve, make_voice, new_downloader
):
    serve(ok(body=b"12345"))
    voice = make_voice(bodies={f"{BASE}/{KEY}.onnx": b"12345"})
    result = new_downloader(vd.mod.PiperVoiceDownloader, voice).download_voice_files()
    assert os.path.getsize(result[0][1]) == 5
