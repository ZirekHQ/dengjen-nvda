import os
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest
from support import (
    GRPC,
    NEW_OUTPUTS,
    NEW_PROTO,
    OLD_FILES,
    PB2,
    PROTO,
    PYI,
    RELATIVIZED,
    VERSION,
    ZIP_DIGEST,
    option,
    sha,
)

import update_dengjen_tts as updater
import update_grpc_protos as protos

URL = (
    "https://raw.githubusercontent.com/ZirekHQ/dengjen/v4.0.3/"
    "crates/frontends/grpc/proto/dengjen_grpc.proto"
)
HINT = (
    "grpc_tools is not installed; "
    "run `uv run --group codegen python update_grpc_protos.py`."
)
WRONG_GENCODE = (
    "Generated code is not 'Protobuf Python Version: 7.'; "
    "the codegen group's grpcio-tools no longer matches the vendored protobuf line."
)
BAD_LOCK = "dengjen-tts.lock: needs 'version = X.Y.Z' and a 64-hex 'sha256 ='"


def exit_message():
    with pytest.raises(SystemExit) as exit_info:
        protos.main()
    return exit_info.value.code


def assert_nothing_ran(repo):
    assert repo.urls == []
    assert repo.calls == []
    assert repo.tree() == OLD_FILES


@pytest.mark.parametrize(
    "version, url",
    [
        (VERSION, URL),
        ("2.0.3", URL.replace("v4.0.3", "v2.0.3")),
    ],
)
def test_rule077_proto_url_points_at_the_source_tag(version, url):
    assert protos.proto_url(version) == url


def test_rule077_success_replaces_the_four_files_and_reports_the_version(repo, capsys):
    protos.main()
    assert repo.read(PROTO) == NEW_PROTO
    assert repo.read(PB2) == NEW_OUTPUTS[PB2]
    assert repo.read(PYI) == NEW_OUTPUTS[PYI]
    assert repo.text(GRPC) == RELATIVIZED
    out = capsys.readouterr().out
    assert out == "Regenerated gRPC stubs from dengjen-tts v4.0.3.\n"


def test_rule077_success_leaves_only_the_package_file_and_the_four_files(repo):
    protos.main()
    assert sorted(repo.tree()) == sorted(OLD_FILES)
    assert repo.read("__init__.py") == b"# keep\n"


def test_rule077_success_into_an_empty_proto_dir_creates_the_four_files(repo):
    for name in OLD_FILES:
        (repo.proto_dir / name).unlink()
    protos.main()
    assert sorted(repo.tree()) == sorted([PROTO, PB2, PYI, GRPC])


def test_rule077_downloads_once_from_the_locked_version(repo):
    repo.pin(f"proto = {sha(NEW_PROTO)}", version="2.0.3")
    protos.main()
    assert repo.urls == [protos.proto_url("2.0.3")]


@pytest.mark.parametrize(
    "lock",
    [
        "version=4.0.3\r\nsha256={zip}\r\nproto={proto}\r\n",
        "proto = {proto}\nsha256 = {zip}\nversion = 4.0.3\n",
        "version = 4.0.3\nsha256 = {zip}\nproto = {proto}\nfile = {zip} NOTICE\n",
        "version = 4.0.3\nsha256 = {zip}\nproto = {proto}\nfile = not valid\n",
    ],
)
def test_rule077_lock_layout_and_file_lines_do_not_matter(repo, lock):
    repo.lock.write_bytes(lock.format(zip=ZIP_DIGEST, proto=sha(NEW_PROTO)).encode())
    protos.main()
    assert repo.urls == [URL]
    assert repo.read(PROTO) == NEW_PROTO


@pytest.mark.parametrize("proto", [b"a\r\nb\r\n", b"\xff\x00\xfe", b""])
def test_rule077_proto_is_stored_byte_for_byte_before_protoc_runs(repo, proto):
    repo.serve(proto)
    protos.main()
    assert [call["proto"] for call in repo.calls] == [proto]
    assert repo.read(PROTO) == proto


def protoc_argv(include):
    return [
        sys.executable,
        "-m",
        "grpc_tools.protoc",
        f"-I{include}",
        f"--python_out={include}",
        f"--pyi_out={include}",
        f"--grpc_python_out={include}",
        str(Path(include) / "dengjen_grpc.proto"),
    ]


def test_rule077_protoc_output_folder_has_default_permissions(repo, monkeypatch):
    plain = repo.root / "plain"
    plain.mkdir()
    modes, run = [], subprocess.run

    def spy(argv, **kwargs):
        modes.append(Path(option(argv, "-I")).stat().st_mode)
        return run(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    protos.main()
    assert modes == [plain.stat().st_mode]


def test_rule077_protoc_command_line(repo):
    protos.main()
    [call] = repo.calls
    include = call["argv"][3].removeprefix("-I")
    assert call["argv"] == protoc_argv(include)
    assert call["kwargs"] == {"check": True}


def test_rule077_missing_grpc_tools_exits_before_reading_the_lock(repo, capsys):
    repo.lock.unlink()
    repo.grpc_tools(installed=False)
    assert exit_message() == HINT
    assert "grpc_tools" in repo.specs
    assert_nothing_ran(repo)
    assert capsys.readouterr().out == ""


def test_rule077_missing_lock_raises_before_download(repo):
    repo.lock.unlink()
    with pytest.raises(FileNotFoundError):
        protos.main()
    assert_nothing_ran(repo)


@pytest.mark.parametrize(
    "text",
    [
        "",
        f"sha256 = {ZIP_DIGEST}\n",
        "version = 4.0.3\n",
        f"version = v4.0.3\nsha256 = {ZIP_DIGEST}\n",
        "version = 4.0.3\nsha256 = 00\n",
    ],
)
def test_rule077_malformed_lock_exits_before_download(repo, text):
    repo.lock.write_text(text + f"proto = {sha(NEW_PROTO)}\n")
    assert exit_message() == BAD_LOCK
    assert_nothing_ran(repo)


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.HTTPError(URL, 404, "Not Found", None, None),
        urllib.error.URLError("offline"),
    ],
)
def test_rule077_download_error_propagates_and_changes_nothing(
    repo, monkeypatch, error
):
    def failing_get(url):
        raise error

    monkeypatch.setattr(protos, "_get", failing_get)
    with pytest.raises(type(error)) as raised:
        protos.main()
    assert raised.value is error
    assert repo.calls == []
    assert repo.tree() == OLD_FILES


def test_rule077_missing_proto_dir_raises_and_is_not_created(repo):
    for name in OLD_FILES:
        (repo.proto_dir / name).unlink()
    repo.proto_dir.rmdir()
    with pytest.raises(FileNotFoundError):
        protos.main()
    assert not repo.proto_dir.exists()


@pytest.mark.parametrize("returncode", [1, 2])
def test_rule077_protoc_failure_raises_called_process_error(repo, capsys, returncode):
    repo.protoc(outputs={}, returncode=returncode)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        protos.main()
    assert raised.value.returncode == returncode
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "pb2",
    [
        b"# Protobuf Python Version: 7.35.1\n",
        b"# Protobuf Python Version: 7.0.0\n",
        b"x = 1\ny = 'Protobuf Python Version: 7.'\n",
    ],
)
def test_rule077_gencode_marker_anywhere_in_pb2_is_accepted(repo, pb2):
    repo.protoc({**NEW_OUTPUTS, PB2: pb2})
    protos.main()
    assert repo.read(PB2) == pb2


@pytest.mark.parametrize(
    "pb2",
    [
        b"",
        b"# Protobuf Python Version: 4.25.1\n",
        b"# Protobuf Python Version: 6.33.0\n",
        b"# Protobuf Python Version: 8.0.0\n",
        b"# Protobuf Python Version: 17.0.0\n",
        b"# Protobuf Python Version: 70.0.0\n",
        b"# Protobuf Python Version:7.35.1\n",
        b"# protobuf python version: 7.35.1\n",
    ],
)
def test_rule077_other_gencode_exits_with_the_message(repo, capsys, pb2):
    marked = b"# Protobuf Python Version: 7.35.1\n"
    repo.protoc({PB2: pb2, PYI: marked, GRPC: marked})
    assert exit_message() == WRONG_GENCODE
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "generated, expected",
    [
        ("import a_pb2 as a\n", "from . import a_pb2 as a\n"),
        (
            "import a_pb2 as a\nimport grpc\nimport b_c_pb2 as b__c\n",
            "from . import a_pb2 as a\nimport grpc\nfrom . import b_c_pb2 as b__c\n",
        ),
        ("x = 1\nimport a_pb2 as a", "x = 1\nfrom . import a_pb2 as a"),
        ("import a_pb2 as a\r\n", "from . import a_pb2 as a\n"),
        ("from . import a_pb2 as a\n", "from . import a_pb2 as a\n"),
        ("    import a_pb2 as a\n", "    import a_pb2 as a\n"),
        ("import a_pb2\n", "import a_pb2\n"),
        ("import a_pb2_grpc as a\n", "import a_pb2_grpc as a\n"),
        ("import x.a_pb2 as a\n", "import x.a_pb2 as a\n"),
        ("import a_pb2 as a  # note\n", "import a_pb2 as a  # note\n"),
        ("import a_pb2 as a, os\n", "import a_pb2 as a, os\n"),
        ("from x import a_pb2 as a\n", "from x import a_pb2 as a\n"),
        ("", ""),
    ],
)
def test_rule077_only_whole_line_pb2_imports_become_relative(repo, generated, expected):
    repo.protoc({**NEW_OUTPUTS, GRPC: generated.encode()})
    protos.main()
    assert repo.text(GRPC) == expected


def test_rule077_only_the_grpc_stub_has_its_imports_rewritten(repo):
    line = b"import a_pb2 as a\n"
    pb2 = b"# Protobuf Python Version: 7.35.1\n" + line
    repo.protoc({PB2: pb2, PYI: line, GRPC: line})
    protos.main()
    assert (repo.read(PB2), repo.read(PYI)) == (pb2, line)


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
