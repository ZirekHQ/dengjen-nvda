import json
import urllib.error

import pytest
from support import (
    DOWNLOAD,
    ENTRIES,
    EXE,
    file_hashes,
    lock_text,
    make_zip,
    release,
    sha,
)

import update_dengjen_tts as updater

ZIP = make_zip(ENTRIES)
PROTO = b'syntax = "proto3";\r\n\xff'
OLD_LOCK = f"version = 1.0.0\nsha256 = {'a' * 64}\n"


def proto_url(version):
    return (
        f"https://raw.githubusercontent.com/ZirekHQ/dengjen/v{version}/"
        "crates/frontends/grpc/proto/dengjen_grpc.proto"
    )


def pinned_lock(version="2.0.4", proto=PROTO):
    lines = lock_text(sha(ZIP), file_hashes(ENTRIES), version).splitlines(True)
    lines.insert(2, f"proto = {sha(proto)}\n")
    return "".join(lines)


def publish(monkeypatch, found, proto=PROTO):
    urls = []

    def fake_get(url):
        urls.append(url)
        if url.startswith(DOWNLOAD):
            return ZIP
        if not url.startswith("https://raw.githubusercontent.com/"):
            return json.dumps(found).encode()
        if isinstance(proto, Exception):
            raise proto
        return proto

    monkeypatch.setattr(updater, "_get", fake_get)
    return urls


@pytest.mark.intended_change
def test_rule077_proto_url_lives_in_the_updater():
    assert updater.proto_url("2.0.4") == proto_url("2.0.4")


@pytest.mark.intended_change
def test_rule075_rule077_bump_writes_version_sha256_proto_then_files(
    tmp_path, monkeypatch, capsys
):
    urls = publish(monkeypatch, [release(payload=ZIP)])
    updater.bump(None, tmp_path / "x.lock")
    assert (tmp_path / "x.lock").read_text() == pinned_lock()
    assert urls.count(proto_url("2.0.4")) == 1
    assert len(urls) == 3
    assert capsys.readouterr().out == "Pinned dengjen-tts-grpc 2.0.4.\n"


@pytest.mark.intended_change
def test_rule075_rule077_bump_takes_the_proto_of_the_resolved_tag(
    tmp_path, monkeypatch
):
    urls = publish(monkeypatch, release("grpc-release-v2.0.5", ZIP))
    updater.bump("2.0.4", tmp_path / "x.lock")
    assert proto_url("2.0.5") in urls
    assert proto_url("2.0.4") not in urls
    assert (tmp_path / "x.lock").read_text() == pinned_lock("2.0.5")


@pytest.mark.intended_change
def test_rule075_rule077_rebump_replaces_the_old_proto_line(tmp_path, monkeypatch):
    lock = tmp_path / "x.lock"
    lock.write_text(pinned_lock("1.0.0", b"old proto"))
    publish(monkeypatch, [release(payload=ZIP)])
    updater.bump(None, lock)
    assert lock.read_text() == pinned_lock()


@pytest.mark.intended_change
@pytest.mark.parametrize(
    "error",
    [
        urllib.error.HTTPError(proto_url("2.0.4"), 404, "Not Found", None, None),
        urllib.error.URLError("offline"),
    ],
)
@pytest.mark.parametrize("old", [OLD_LOCK, None])
def test_rule075_rule077_failed_proto_download_leaves_the_lock(
    tmp_path, monkeypatch, capsys, error, old
):
    lock = tmp_path / "x.lock"
    if old:
        lock.write_text(old)
    publish(monkeypatch, [release(payload=ZIP)], error)
    with pytest.raises((OSError, SystemExit)):
        updater.bump(None, lock)
    assert (lock.read_text() if lock.exists() else None) == old
    assert capsys.readouterr().out == ""


def test_rule077_fetch_works_with_a_lock_without_a_proto_line(install):
    install.release()
    assert "proto" not in install.lock.read_text()
    install.fetch()
    assert (install.bin / EXE).read_bytes() == b"exe-3"
    assert len(install.calls) == 1


def test_rule077_fetch_works_with_a_lock_with_a_proto_line(install):
    install.release()
    install.lock.write_text(pinned_lock("3.3.1"))
    install.serve(ZIP)
    install.fetch()
    assert (install.bin / EXE).read_bytes() == b"exe-3"
    assert install.calls == [updater.asset_url("3.3.1")]


@pytest.mark.intended_change
def test_rule077_read_proto_digest_returns_the_pinned_digest(tmp_path):
    lock = tmp_path / "x.lock"
    digest = "0123456789abcdef" * 4
    lock.write_text(lock_text(sha(ZIP), file_hashes(ENTRIES), "2.0.4", digest))
    assert updater.read_proto_digest(lock) == digest


@pytest.mark.intended_change
@pytest.mark.parametrize(
    "proto_line",
    [
        "",
        "proto =\n",
        f"proto = {'a' * 63}\n",
        f"proto = {'a' * 65}\n",
        f"proto = {'a' * 63}g\n",
        f"proto = {'A' * 64}\n",
    ],
    ids=["missing", "empty", "short", "long", "non-hex", "uppercase"],
)
def test_rule077_read_proto_digest_stops_on_a_missing_or_malformed_pin(
    tmp_path, proto_line
):
    lock = tmp_path / "x.lock"
    lock.write_text(lock_text(sha(ZIP), file_hashes(ENTRIES), "2.0.4") + proto_line)
    with pytest.raises(SystemExit) as stopped:
        updater.read_proto_digest(lock)
    message = str(stopped.value)
    assert str(lock) in message
    assert "bump 2.0.4" in message
