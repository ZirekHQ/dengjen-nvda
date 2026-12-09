from pathlib import Path

import pytest
import support
from support import FakeResponse

MIRROR = "https://mirror.example/kokoro"
# int(n / 56 * 100) for n = 1..56
AFTER = [
    1,
    3,
    5,
    7,
    8,
    10,
    12,
    14,
    16,
    17,
    19,
    21,
    23,
    25,
    26,
    28,
    30,
    32,
    33,
    35,
    37,
    39,
    41,
    42,
    44,
    46,
    48,
    50,
    51,
    53,
    55,
    57,
    58,
    60,
    62,
    64,
    66,
    67,
    69,
    71,
    73,
    75,
    76,
    78,
    80,
    82,
    83,
    85,
    87,
    89,
    91,
    92,
    94,
    96,
    98,
    100,
]


def _fetch(env, tmp_path, path="tokenizer.json"):
    target = tmp_path / "dl" / "file"
    env.mod._download_to_file(path, target)
    return target


def _downloader(env):
    downloader = env.mod.KokoroVoiceDownloader(lambda: None)
    downloader.progress_dialog = support.Dialog()
    return downloader


def test_rule065_matching_file_is_written_into_new_parents(kk, tmp_path, serve, pin):
    pin(kk, "voices/af_heart.bin", b"exact")
    serve(kk, lambda _path: FakeResponse(b"exact"))
    target = tmp_path / "a" / "b" / "af_heart.bin"
    assert kk.mod._download_to_file("voices/af_heart.bin", target) is None
    assert target.read_bytes() == b"exact"
    assert support.LOG.at("error") == []


def test_rule052_request_is_labelled_by_path_and_marked_sha256_checked(
    kk, tmp_path, serve, pin
):
    pin(kk, "tokenizer.json", b"x")
    fake = serve(kk, lambda _path: FakeResponse(b"x"))
    _fetch(kk, tmp_path)
    url, label, headers, kwargs = fake.calls[0]
    assert url == f"{kk.mod.DEFAULT_KOKORO_DOWNLOAD_PREFIX}/tokenizer.json"
    assert label == "tokenizer.json"
    assert headers is None
    assert kwargs == {"sha256_checked": True}


def test_rule065_existing_partial_file_is_overwritten_not_resumed(
    kk, tmp_path, serve, pin
):
    pin(kk, "tokenizer.json", b"whole")
    fake = serve(kk, lambda _path: FakeResponse(b"whole"))
    (tmp_path / "dl").mkdir()
    (tmp_path / "dl" / "file").write_bytes(b"leftover-that-is-longer")
    assert _fetch(kk, tmp_path).read_bytes() == b"whole"
    assert fake.calls[0][2] is None


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Content-Length": "5"},
        {"Content-Length": "0"},
        {"Content-Length": "2"},
        {"Content-Length": "999"},
    ],
    ids=["absent", "exact", "zero", "too-small", "too-large"],
)
def test_rule065_content_length_does_not_decide_acceptance(
    kk, tmp_path, serve, pin, headers
):
    pin(kk, "tokenizer.json", b"exact")
    serve(kk, lambda _path: FakeResponse(b"exact", headers))
    assert _fetch(kk, tmp_path).read_bytes() == b"exact"


@pytest.mark.parametrize("value", ["abc", "", "1.5"])
def test_rule065_non_numeric_content_length_raises_before_writing(
    kk, tmp_path, serve, value
):
    fake = serve(kk, lambda _path: FakeResponse(b"exact", {"Content-Length": value}))
    with pytest.raises(ValueError):
        _fetch(kk, tmp_path)
    assert support.tree(tmp_path / "dl") == []
    assert fake.responses[0].consumed == 0


@pytest.mark.parametrize(
    "body", [b"other", b"shor", b""], ids=["same-length", "shorter", "empty"]
)
def test_rule065_mismatch_deletes_the_file_and_raises(kk, tmp_path, serve, pin, body):
    pin(kk, "tokenizer.json", b"exact")
    serve(kk, lambda _path: FakeResponse(body))
    with pytest.raises(RuntimeError) as raised:
        _fetch(kk, tmp_path)
    assert str(raised.value) == "SHA-256 mismatch for tokenizer.json"
    assert support.tree(tmp_path / "dl") == []
    assert [r[1] for r in support.LOG.at("error")] == [
        (
            "SHA-256 mismatch for tokenizer.json: expected "
            f"{support.sha256_hex(b'exact')}, got {support.sha256_hex(body)}"
        )
    ]


def test_rule065_shorter_body_matching_its_pin_is_accepted(kk, tmp_path, serve, pin):
    pin(kk, "voices/af_heart.bin", b"tiny")
    serve(kk, lambda _path: FakeResponse(b"tiny", {"Content-Length": "522240"}))
    assert _fetch(kk, tmp_path, "voices/af_heart.bin").read_bytes() == b"tiny"


@pytest.mark.parametrize(
    "path, size",
    [
        ("tokenizer.json", 3497),
        ("voices/af_heart.bin", 522240),
        ("voices/zm_yunyang.bin", 522240),
    ],
)
@pytest.mark.parametrize("declared", [True, False], ids=["with-length", "no-length"])
def test_rule065_pinned_file_of_full_real_size_passes(
    kk, tmp_path, serve, pin, path, size, declared
):
    body = b"\x07" * size
    pin(kk, path, body)
    headers = {"Content-Length": str(size)} if declared else {}
    serve(kk, lambda _path: FakeResponse(body, headers))
    assert _fetch(kk, tmp_path, path).read_bytes() == body


def test_rule055_interrupted_stream_keeps_the_partial_file(kk, tmp_path, serve):
    serve(kk, lambda _path: FakeResponse(b"a" * 10000, fail_after=4096))
    with pytest.raises(ConnectionResetError):
        _fetch(kk, tmp_path, "voices/af_heart.bin")
    assert (tmp_path / "dl" / "file").read_bytes() == b"a" * 4096


@pytest.mark.parametrize(
    "override, prefix",
    [
        (None, None),
        ("", None),
        ("   ", None),
        (MIRROR, MIRROR),
        (f"  {MIRROR}//  ", MIRROR),
        ("HTTPS://mirror.example", "HTTPS://mirror.example"),
    ],
    ids=["unset", "empty", "blank", "https", "trimmed", "upper-scheme"],
)
def test_rule051_mirror_override(kk, tmp_path, serve, pin, override, prefix):
    if override is not None:
        support.CONFIG["hosting"]["kokoro_download_prefix"] = override
    pin(kk, "voices/af_heart.bin", b"x")
    fake = serve(kk, lambda _path: FakeResponse(b"x"))
    _fetch(kk, tmp_path, "voices/af_heart.bin")
    expected = prefix or kk.mod.DEFAULT_KOKORO_DOWNLOAD_PREFIX
    assert fake.urls == [f"{expected}/voices/af_heart.bin"]
    assert support.LOG.at("warning") == []


@pytest.mark.parametrize(
    "override",
    ["http://mirror.example", "https://", "mirror.example/k", "https://[bad"],
)
def test_rule051_unusable_override_falls_back_with_a_warning(
    kk, tmp_path, serve, pin, override
):
    support.CONFIG["hosting"]["kokoro_download_prefix"] = override
    pin(kk, "tokenizer.json", b"x")
    fake = serve(kk, lambda _path: FakeResponse(b"x"))
    _fetch(kk, tmp_path)
    assert fake.urls == [f"{kk.mod.DEFAULT_KOKORO_DOWNLOAD_PREFIX}/tokenizer.json"]
    assert len(support.LOG.at("warning")) == 1


def test_rule051_mirror_is_held_to_the_same_pin(kk, tmp_path, serve):
    support.CONFIG["hosting"]["kokoro_download_prefix"] = MIRROR
    serve(kk, lambda _path: FakeResponse(b"mirror copy"))
    with pytest.raises(RuntimeError, match="SHA-256 mismatch for tokenizer.json"):
        _fetch(kk, tmp_path)


@pytest.mark.parametrize(
    "location, followed",
    [
        ("http://cdn.example/t", "http://cdn.example/t"),
        ("https://cdn.example/t", "https://cdn.example/t"),
        ("/elsewhere/t", "https://mirror.example/elsewhere/t"),
    ],
    ids=["to-http", "to-https", "relative"],
)
def test_rule052_redirect_is_followed_and_still_hash_checked(
    kk, tmp_path, monkeypatch, pin, location, followed
):
    support.CONFIG["hosting"]["kokoro_download_prefix"] = MIRROR
    pin(kk, "tokenizer.json", b"good")
    mureq = support.FakeMureq(
        FakeResponse(status=302, headers={"Location": location}), FakeResponse(b"good")
    )
    monkeypatch.setattr(kk.infra, "request", mureq)
    assert _fetch(kk, tmp_path).read_bytes() == b"good"
    assert mureq.calls == [
        ("GET", f"{MIRROR}/tokenizer.json", None),
        ("GET", followed, None),
    ]


@pytest.mark.parametrize(
    "response, message",
    [
        (FakeResponse(status=404), "Download failed for tokenizer.json (status 404)"),
        (
            FakeResponse(b"<p>", {"Content-Type": "text/html"}),
            "Wrong content-type while downloading tokenizer.json: text/html",
        ),
    ],
    ids=["404", "html"],
)
def test_rule052_rejected_response_writes_nothing(
    kk, tmp_path, monkeypatch, response, message
):
    monkeypatch.setattr(kk.infra, "request", support.FakeMureq(response))
    with pytest.raises(RuntimeError) as raised:
        _fetch(kk, tmp_path)
    assert str(raised.value) == message
    assert support.tree(tmp_path / "dl") == []


def test_rule066_downloads_every_file_in_order(kk, serve_all):
    fake = serve_all(kk)
    downloader = _downloader(kk)
    result = downloader._download_work()

    download_dir = kk.voices / ".downloads" / "kokoro-multilingual"
    assert fake.urls == [
        f"{kk.mod.DEFAULT_KOKORO_DOWNLOAD_PREFIX}/{p}" for p in support.PATHS
    ]
    assert list(result) == support.RESULT_KEYS
    assert all(isinstance(path, Path) for path in result.values())
    assert result == {key: download_dir / key for key in support.RESULT_KEYS}
    assert result["model.onnx"].read_bytes() == b"body of onnx/model.onnx"
    assert result["voices/af_sky.bin"].read_bytes() == b"body of voices/af_sky.bin"
    assert not (download_dir / "onnx").exists()


def test_rule066_progress_values_and_messages(kk, serve_all):
    serve_all(kk)
    downloader = _downloader(kk)
    downloader._download_work()

    updates = downloader.progress_dialog.updates
    assert updates[:4] == [
        (0, "Downloading file: onnx/model.onnx"),
        (1, "Downloaded: 1%"),
        (1, "Downloading file: tokenizer.json"),
        (3, "Downloaded: 3%"),
    ]
    assert updates[-2:] == [
        (98, "Downloading file: voices/zm_yunyang.bin"),
        (100, "Downloaded: 100%"),
    ]
    befores = [0, *AFTER[:-1]]
    assert updates[0::2] == [
        (n, f"Downloading file: {p}") for n, p in zip(befores, support.PATHS)
    ]
    assert updates[1::2] == [(n, f"Downloaded: {n}%") for n in AFTER]


def test_rule065_mismatch_stops_the_download_and_keeps_earlier_files(kk, serve_all):
    fake = serve_all(kk, {"voices/af_alloy.bin": b"tampered"})
    downloader = _downloader(kk)
    with pytest.raises(RuntimeError, match="SHA-256 mismatch for voices/af_alloy.bin"):
        downloader._download_work()
    assert len(fake.calls) == 3
    assert support.tree(downloader.download_dir) == [
        "model.onnx",
        "tokenizer.json",
        "voices",
    ]
    assert downloader.progress_dialog.updates[-1] == (
        3,
        "Downloading file: voices/af_alloy.bin",
    )
