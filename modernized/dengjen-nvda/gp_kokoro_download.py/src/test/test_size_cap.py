"""SEC-010: approved new behaviour, new implementation only."""

import pytest
import support
from support import FakeResponse

pytestmark = pytest.mark.intended_change

CHUNK = 4096
VOICE = "voices/af_heart.bin"


def test_rule065_every_pinned_file_has_its_exact_size(new_kk):
    expected = {"onnx/model.onnx": 325532232, "tokenizer.json": 3497}
    expected.update({f"voices/{name}.bin": 522240 for name in support.PRESETS})
    assert new_kk.pins.KOKORO_SIZE == expected
    assert new_kk.mod.KOKORO_SIZE is new_kk.pins.KOKORO_SIZE
    assert set(new_kk.pins.KOKORO_SIZE) == set(new_kk.pins.KOKORO_SHA256)


@pytest.mark.parametrize("path, size", [("tokenizer.json", 3497), (VOICE, 522240)])
@pytest.mark.parametrize("declared", [None, "limit", "actual", "0"])
def test_rule065_one_byte_over_the_real_size_is_rejected(
    new_kk, tmp_path, serve, pin, path, size, declared
):
    body = b"\x07" * (size + 1)
    pin(new_kk, path, body)
    value = {"limit": str(size), "actual": str(size + 1)}.get(declared, declared)
    headers = {} if value is None else {"Content-Length": value}
    serve(new_kk, lambda _path: FakeResponse(body, headers))
    target = tmp_path / "file"
    with pytest.raises(RuntimeError):
        new_kk.mod._download_to_file(path, target)
    assert not target.exists()


@pytest.mark.parametrize("path", ["onnx/model.onnx", "tokenizer.json", VOICE])
def test_rule065_oversized_body_stops_early(
    new_kk, tmp_path, serve, pin, monkeypatch, path
):
    monkeypatch.setitem(new_kk.mod.KOKORO_SIZE, path, 10000)
    body = b"a" * 1_000_000
    pin(new_kk, path, body)
    fake = serve(new_kk, lambda _path: FakeResponse(body))
    target = tmp_path / "file"
    with pytest.raises(RuntimeError):
        new_kk.mod._download_to_file(path, target)
    assert not target.exists()
    assert fake.responses[0].consumed <= 10000 + CHUNK


@pytest.mark.parametrize("path", ["onnx/model.onnx", "tokenizer.json", VOICE])
def test_rule065_body_of_exactly_the_limit_is_accepted(
    new_kk, tmp_path, serve, pin, monkeypatch, path
):
    monkeypatch.setitem(new_kk.mod.KOKORO_SIZE, path, 10000)
    pin(new_kk, path, b"a" * 10000)
    serve(new_kk, lambda _path: FakeResponse(b"a" * 10000))
    target = tmp_path / "file"
    new_kk.mod._download_to_file(path, target)
    assert target.read_bytes() == b"a" * 10000


def test_rule065_oversized_file_stops_the_download_work(new_kk, serve_all, pin):
    fake = serve_all(new_kk, {"tokenizer.json": b"a" * 3498})
    pin(new_kk, "tokenizer.json", b"a" * 3498)
    downloader = new_kk.mod.KokoroVoiceDownloader(lambda: None)
    downloader.progress_dialog = support.Dialog()
    with pytest.raises(RuntimeError):
        downloader._download_work()
    assert len(fake.calls) == 2
    assert support.tree(downloader.download_dir) == ["model.onnx"]
