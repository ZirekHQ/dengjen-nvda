import io
import json
import subprocess
import zipfile
from pathlib import Path

import pytest
from support import (
    GENERATED,
    GRPC,
    NEW_OUTPUTS,
    NEW_PROTO,
    OLD_FILES,
    PB2,
    PROTO,
    RELATIVIZED,
    sha,
)

import update_dengjen_tts as updater
import update_grpc_protos as protos

pytestmark = pytest.mark.intended_change

GOOD = sha(NEW_PROTO)
OTHER = "c" * 64


def assert_rejected_untouched(repo, capsys):
    with pytest.raises(SystemExit) as exit_info:
        protos.main()
    assert repo.calls == []
    assert repo.tree() == OLD_FILES
    assert capsys.readouterr().out == ""
    return str(exit_info.value.code)


@pytest.mark.parametrize(
    "pinned, served",
    [
        (OTHER, NEW_PROTO),
        (GOOD, NEW_PROTO + b" "),
        (GOOD, b""),
        (sha(b"a\nb\n"), b"a\r\nb\r\n"),
    ],
)
def test_rule077_proto_digest_mismatch_names_both_digests(repo, capsys, pinned, served):
    repo.serve(served, pin=False)
    repo.pin(f"proto = {pinned}")
    message = assert_rejected_untouched(repo, capsys)
    assert pinned in message
    assert sha(served) in message


@pytest.mark.parametrize(
    "proto_line",
    [
        None,
        "proto =",
        f"proto = {GOOD[:63]}",
        f"proto = {GOOD}0",
        f"proto = {GOOD.upper()}",
        f"proto = {'g' * 64}",
        f"proto = sha256:{GOOD}",
        f"proto = {GOOD} dengjen_grpc.proto",
        f"Proto = {GOOD}",
        f"proto_sha256 = {GOOD}",
        f"# proto = {GOOD}",
        f"proto {GOOD}",
    ],
)
def test_rule077_lock_without_a_valid_proto_line_is_rejected(repo, capsys, proto_line):
    repo.pin(proto_line)
    assert "proto =" in assert_rejected_untouched(repo, capsys)


def test_rule077_protoc_writes_outside_the_proto_dir_while_it_stays_intact(repo):
    protos.main()
    [call] = repo.calls
    assert call["include"] != repo.proto_dir.resolve()
    assert {name: call["proto_dir"].get(name) for name in OLD_FILES} == OLD_FILES


def test_rule077_temporary_directory_is_removed_after_success(repo):
    protos.main()
    assert not repo.calls[0]["include"].exists()
    assert sorted(repo.tree()) == sorted(OLD_FILES)


def assert_failure_left_everything(repo, capsys, errors):
    with pytest.raises(errors) as raised:
        protos.main()
    [call] = repo.calls
    assert call["include"] != repo.proto_dir.resolve()
    assert not call["include"].exists()
    assert repo.tree() == OLD_FILES
    assert capsys.readouterr().out == ""
    return raised.value


@pytest.mark.parametrize("written", [(), (PB2,), GENERATED])
def test_rule077_protoc_failure_leaves_the_proto_dir_identical(repo, capsys, written):
    repo.protoc({name: NEW_OUTPUTS[name] for name in written}, returncode=1)
    assert_failure_left_everything(repo, capsys, subprocess.CalledProcessError)


@pytest.mark.parametrize("missing", GENERATED)
def test_rule077_any_missing_output_fails_and_changes_nothing(repo, capsys, missing):
    repo.protoc({n: c for n, c in NEW_OUTPUTS.items() if n != missing})
    assert_failure_left_everything(repo, capsys, (SystemExit, OSError))


def test_rule077_wrong_gencode_leaves_the_proto_dir_identical(repo, capsys):
    repo.protoc({**NEW_OUTPUTS, PB2: b"# Protobuf Python Version: 6.33.0\n"})
    error = assert_failure_left_everything(repo, capsys, SystemExit)
    assert "Protobuf Python Version: 7." in str(error.code)


@pytest.mark.parametrize("failure", ["protoc", "gencode", "missing"])
def test_rule077_failure_on_an_empty_proto_dir_leaves_it_empty(repo, failure):
    for name in OLD_FILES:
        (repo.proto_dir / name).unlink()
    outputs = {
        "protoc": NEW_OUTPUTS,
        "gencode": {**NEW_OUTPUTS, PB2: b""},
        "missing": {PB2: NEW_OUTPUTS[PB2]},
    }[failure]
    repo.protoc(outputs, returncode=int(failure == "protoc"))
    with pytest.raises((SystemExit, OSError, subprocess.CalledProcessError)):
        protos.main()
    assert repo.tree() == {}


def test_rule077_real_protoc_failure_leaves_the_proto_dir_identical(real_repo):
    for name, content in OLD_FILES.items():
        (real_repo.proto_dir / name).write_bytes(content)
    real_repo.serve(b"this is not a proto file\n")
    with pytest.raises(subprocess.CalledProcessError):
        protos.main()
    assert real_repo.tree() == OLD_FILES


def test_rule077_proto_url_is_the_one_from_update_dengjen_tts():
    assert protos.proto_url is updater.proto_url
    assert Path(updater.__file__).name == "update_dengjen_tts.py"


def fake_publisher(payload):
    asset = {
        "name": "dengjen-tts-grpc-v4.0.3-windows-x64.zip",
        "browser_download_url": "https://downloads.invalid/engine.zip",
        "digest": f"sha256:{sha(payload)}",
    }
    release = {"tag_name": "grpc-release-v4.0.3", "assets": [asset]}
    downloads = {
        asset["browser_download_url"]: payload,
        protos.proto_url("4.0.3"): NEW_PROTO,
    }
    return lambda url: downloads.get(url) or json.dumps(release).encode()


def engine_zip():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("dengjen-tts-grpc.exe", b"exe")
        archive.writestr("NOTICE", b"notice")
    return buffer.getvalue()


def test_rule075_rule077_a_bumped_lock_is_accepted_by_regeneration(repo, monkeypatch):
    repo.lock.unlink()
    monkeypatch.setattr(updater, "_get", fake_publisher(engine_zip()))
    updater.bump("4.0.3", repo.lock)
    assert f"proto = {GOOD}" in repo.lock.read_text().splitlines()
    protos.main()
    assert (repo.text(GRPC), repo.read(PROTO)) == (RELATIVIZED, NEW_PROTO)
