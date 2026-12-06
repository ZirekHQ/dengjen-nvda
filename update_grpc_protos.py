"""Regenerates the vendored gRPC stubs from the proto of the pinned dengjen-tts release.

Stubs reject a runtime older than the code that generated them, so grpcio-tools (uv.lock)
moves together with the vendored protobuf and grpcio. Run from the repository root.

Usage:
    uv run --isolated --no-build --group codegen python update_grpc_protos.py
"""

import contextlib
import importlib.util
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

from update_dengjen_tts import (
    _get,
    _sha256,
    proto_url,
    read_lock,
    read_proto_digest,
)

PROTO_DIR = Path(
    "addon/synthDrivers/dengjen_neural_voices/adapters/dengjen_grpc/grpc_protos"
)
PROTO_NAME = "dengjen_grpc.proto"
MESSAGES_STUB = "dengjen_grpc_pb2.py"
TYPES_STUB = "dengjen_grpc_pb2.pyi"
SERVICE_STUB = "dengjen_grpc_pb2_grpc.py"
PUBLISHED = (PROTO_NAME, MESSAGES_STUB, TYPES_STUB, SERVICE_STUB)
GENCODE_MARKER = "Protobuf Python Version: 7."
ABSOLUTE_IMPORT = re.compile(r"^import (\w+_pb2) as (\w+)$", re.MULTILINE)


def _require_grpc_tools() -> None:
    if importlib.util.find_spec("grpc_tools") is None:
        raise SystemExit(
            "grpc_tools is not installed; "
            "run `uv run --group codegen python update_grpc_protos.py`."
        )


def _download_proto(version: str, expected: str) -> bytes:
    """Return the release's proto; exit unless it matches the lock's digest."""
    proto = _get(proto_url(version))
    if (actual := _sha256(proto)) != expected:
        raise SystemExit(
            f"{PROTO_NAME}: sha256 mismatch for {version}: "
            f"pinned {expected}, got {actual}"
        )
    return proto


def _protoc(directory: Path) -> None:
    subprocess.run(
        [
            sys.executable,
            "-m",
            "grpc_tools.protoc",
            f"-I{directory}",
            f"--python_out={directory}",
            f"--pyi_out={directory}",
            f"--grpc_python_out={directory}",
            str(directory / PROTO_NAME),
        ],
        check=True,
    )


def _check_stubs(directory: Path) -> None:
    stubs = (MESSAGES_STUB, TYPES_STUB, SERVICE_STUB)
    if missing := [name for name in stubs if not (directory / name).is_file()]:
        raise SystemExit(f"protoc did not write {', '.join(missing)}")
    if GENCODE_MARKER not in (directory / MESSAGES_STUB).read_text(encoding="utf-8"):
        raise SystemExit(
            f"Generated code is not '{GENCODE_MARKER}'; the codegen group's "
            "grpcio-tools no longer matches the vendored protobuf line."
        )


# The stubs live in a package, so sibling imports must be relative.
def _relativize_imports(stub: Path) -> None:
    source = stub.read_text(encoding="utf-8")
    relative = ABSOLUTE_IMPORT.sub(r"from . import \1 as \2", source)
    stub.write_text(relative, encoding="utf-8")


def _generate(directory: Path, proto: bytes) -> None:
    (directory / PROTO_NAME).write_bytes(proto)
    _protoc(directory)
    _check_stubs(directory)
    _relativize_imports(directory / SERVICE_STUB)


def _report_leftover(_function: object, path: str, error: BaseException) -> None:
    print(f"Could not remove {path}: {error}", file=sys.stderr)


# Not tempfile: its paths are absolute, which protoc splits at os.pathsep, and its
# owner-only permissions would follow the moved stubs on Windows.
@contextlib.contextmanager
def _staging(parent: Path) -> Iterator[Path]:
    directory = parent / f".staging-{uuid.uuid4().hex}"
    directory.mkdir()
    try:
        yield directory
    finally:
        # A cleanup error must not fail a finished publish or hide the publish error.
        shutil.rmtree(directory, onexc=_report_leftover)


def _back_up(backup: Path, target: Path) -> None:
    backup.mkdir()
    for name in PUBLISHED:
        if (target / name).is_file():
            # Contents only: a read-only copy would block staging cleanup on Windows.
            shutil.copyfile(target / name, backup / name)


def _restore_file(name: str, backup: Path, staging: Path, target: Path) -> None:
    # Gone from staging means swapped, even if an interrupt hid the return.
    if (staging / name).exists():
        return
    if (backup / name).is_file():
        (backup / name).replace(target / name)
    else:
        (target / name).unlink()


def _keep(backup: Path, kept: Path, cause: BaseException) -> None:
    try:
        backup.replace(kept)
    except OSError as failure:
        cause.add_note(f"Previous stubs not kept: {failure}.")
    else:
        cause.add_note(f"Previous stubs are in {kept}.")


def _restore(backup: Path, staging: Path, target: Path, cause: BaseException) -> None:
    complete = True
    for name in PUBLISHED:
        try:
            _restore_file(name, backup, staging, target)
        except OSError as failure:
            complete = False
            cause.add_note(f"Not restored: {name} ({failure}). Check `git status`.")
    if not complete:
        # Moved out of staging, which is deleted on the way out.
        _keep(backup, staging.with_name(f"{staging.name}-previous"), cause)


# A caught failure restores every file it can. A killed process or a second
# Ctrl+C can still leave a mix.
def _publish(staging: Path, target: Path) -> None:
    backup = staging / "previous"
    _back_up(backup, target)
    try:
        for name in PUBLISHED:
            (staging / name).replace(target / name)
    except BaseException as error:
        _restore(backup, staging, target, error)
        raise


def main() -> None:
    _require_grpc_tools()
    version, _ = read_lock()
    proto = _download_proto(version, read_proto_digest())
    # Staged in the repository root: a killed run leaves nothing for the add-on build.
    with _staging(Path(".")) as staging:
        _generate(staging, proto)
        _publish(staging, PROTO_DIR)
    print(f"Regenerated gRPC stubs from dengjen-tts v{version}.")


if __name__ == "__main__":
    main()
