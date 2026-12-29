import hashlib
import subprocess
import sys

import pytest

from scripts.winvm import downloads
from scripts.winvm.downloads import fetch, fetch_wheels
from scripts.winvm.manifest import Download, WinvmError

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="winvm needs a Linux host"
)

CONTENT = b"installer"
SHA256 = hashlib.sha256(CONTENT).hexdigest()


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "upstream.exe"
    path.write_bytes(CONTENT)
    return path


def _download(source, sha256=SHA256):
    return Download("setup.exe", source.as_uri(), sha256)


def test_fetch_stores_a_verified_file(source, tmp_path):
    path = fetch(_download(source), tmp_path / "cache")

    assert path == tmp_path / "cache" / "setup.exe"
    assert [item.read_bytes() for item in path.parent.iterdir()] == [CONTENT]


def test_fetch_rejects_a_wrong_hash_and_leaves_no_file(source, tmp_path):
    download = _download(source, "0" * 64)

    with pytest.raises(WinvmError, match=r"setup\.exe"):
        fetch(download, tmp_path / "cache")

    assert list((tmp_path / "cache").iterdir()) == []


def test_fetch_reuses_a_verified_file_without_a_download(source, tmp_path):
    fetch(_download(source), tmp_path / "cache")
    source.unlink()

    assert fetch(_download(source), tmp_path / "cache").read_bytes() == CONTENT


def test_fetch_replaces_a_corrupt_cached_file(source, tmp_path):
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "setup.exe").write_bytes(b"broken")

    assert fetch(_download(source), tmp_path / "cache").read_bytes() == CONTENT


def test_unreachable_source_is_an_expected_failure(source, tmp_path):
    download = _download(source)
    source.unlink()

    with pytest.raises(WinvmError, match=r"setup\.exe"):
        fetch(download, tmp_path / "cache")


@pytest.fixture
def lock(tmp_path):
    path = tmp_path / "requirements.lock"
    other = "1" * 64
    path.write_text(
        f"# header\none==1.0 \\\n    --hash=sha256:{SHA256} \\\n    --hash=sha256:{other}\n"
        f"    # via -r requirements-test.txt\ntwo==2.0 \\\n    --hash=sha256:{hashlib.sha256(b'two').hexdigest()}\n"
    )
    return path


@pytest.fixture
def pip(monkeypatch):
    calls = []

    def run(argv, **_kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(downloads.subprocess, "run", run)
    return calls


def test_wheels_already_cached_start_no_process(lock, pip, tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    (wheels / "one.whl").write_bytes(CONTENT)
    (wheels / "two.whl").write_bytes(b"two")

    fetch_wheels(lock, wheels)

    assert pip == []


@pytest.mark.parametrize("second", [None, b"tampered"])
def test_missing_or_changed_wheel_starts_a_download_into_an_empty_directory(
    lock, pip, tmp_path, second
):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    (wheels / "one.whl").write_bytes(CONTENT)
    if second:
        (wheels / "two.whl").write_bytes(second)

    fetch_wheels(lock, wheels)

    assert list(wheels.iterdir()) == []
    assert len(pip) == 1
    assert "--require-hashes" in pip[0]
    assert pip[0][-4:] == ["-r", str(lock), "-d", str(wheels)]


def test_failed_wheel_download_keeps_the_cached_wheels(lock, monkeypatch, tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    (wheels / "one.whl").write_bytes(CONTENT)

    def fail(*_args, **_kwargs):
        (wheels / "partial.whl").write_bytes(b"partial")
        return subprocess.CompletedProcess([], 1, "", "no network")

    monkeypatch.setattr(downloads.subprocess, "run", fail)

    with pytest.raises(WinvmError, match="no network"):
        fetch_wheels(lock, wheels)

    assert [path.name for path in wheels.iterdir()] == ["one.whl"]
    assert not (tmp_path / "wheels.old").exists()


def test_failed_wheel_download_carries_its_reason(lock, monkeypatch, tmp_path):
    failed = subprocess.CompletedProcess([], 1, "", "HASHES DO NOT MATCH")
    monkeypatch.setattr(downloads.subprocess, "run", lambda *_args, **_kwargs: failed)

    with pytest.raises(WinvmError, match="HASHES DO NOT MATCH"):
        fetch_wheels(lock, tmp_path / "wheels")
