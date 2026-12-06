import os
import subprocess
import sys
from pathlib import Path

import pytest

import update_dengjen_tts as updater
import update_grpc_protos as protos
from tests.build_tools.grpc_support import (
    BAD_LOCK,
    GRPC,
    OLD_FILES,
    PB2,
    PROTO,
    PYI,
    RealRepo,
    committed,
    committed_grpc_stub,
    repo_file,
)


def test_rule077_real_protoc_reproduces_the_committed_stubs(real_repo, capfd):
    proto = repo_file(PROTO)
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
    real_repo.serve(repo_file(PROTO))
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
    repo.serve(repo_file(PROTO))
    protos.main()
    assert repo.read(GRPC) == committed_grpc_stub()


def test_rule077_real_protoc_rejects_a_broken_proto(real_repo):
    real_repo.serve(b"this is not a proto file\n")
    with pytest.raises(subprocess.CalledProcessError) as raised:
        protos.main()
    assert raised.value.returncode != 0


def test_rule077_real_protoc_failure_leaves_the_proto_dir_identical(real_repo):
    for name, content in OLD_FILES.items():
        (real_repo.proto_dir / name).write_bytes(content)
    real_repo.serve(b"this is not a proto file\n")
    with pytest.raises(subprocess.CalledProcessError):
        protos.main()
    assert real_repo.tree() == OLD_FILES


def run_script(cwd):
    env = {
        **os.environ,
        "PYTHONPATH": str(Path(updater.__file__).parent),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    return subprocess.run(
        [sys.executable, protos.__file__, "ignored-argument"],
        cwd=cwd,
        env=env,
        capture_output=True,
        check=False,
        text=True,
        timeout=60,
    )


def test_rule077_script_entry_point_runs_main_and_exits_1_on_a_bad_lock(real_repo):
    real_repo.lock.write_text("")
    done = run_script(real_repo.lock.parent)
    assert (done.returncode, done.stdout) == (1, "")
    assert done.stderr == f"{BAD_LOCK}\n"
