import os
import subprocess

import pytest
from support import (
    GRPC,
    PB2,
    PROTO,
    PYI,
    RealRepo,
    committed,
    committed_grpc_stub,
    legacy_file,
)

import update_grpc_protos as protos


def test_rule077_real_protoc_reproduces_the_committed_stubs(real_repo, capfd):
    proto = legacy_file(PROTO)
    real_repo.serve(proto)
    protos.main()
    assert sorted(real_repo.tree()) == sorted(["__init__.py", PROTO, PB2, PYI, GRPC])
    assert real_repo.read(PROTO) == proto
    assert real_repo.read(PB2).replace(b"\r\n", b"\n") == committed(PB2)
    assert real_repo.read(PYI).replace(b"\r\n", b"\n") == committed(PYI)
    assert real_repo.read(GRPC) == committed_grpc_stub()
    assert capfd.readouterr().out.splitlines() == [
        "Regenerated gRPC stubs from dengjen-tts v4.0.3."
    ]


def test_rule077_real_protoc_second_run_changes_nothing(real_repo):
    real_repo.serve(legacy_file(PROTO))
    protos.main()
    first = real_repo.tree()
    protos.main()
    assert real_repo.tree() == first


def test_rule077_real_protoc_accepts_a_checkout_path_holding_a_path_separator(
    tmp_path, monkeypatch
):
    root = tmp_path / f"a{os.pathsep}b"
    root.mkdir()
    repo = RealRepo(root, monkeypatch)
    repo.serve(legacy_file(PROTO))
    protos.main()
    assert repo.read(GRPC) == committed_grpc_stub()


def test_rule077_real_protoc_rejects_a_broken_proto(real_repo):
    real_repo.serve(b"this is not a proto file\n")
    with pytest.raises(subprocess.CalledProcessError) as raised:
        protos.main()
    assert raised.value.returncode != 0
