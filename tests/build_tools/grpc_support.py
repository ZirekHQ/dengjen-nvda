import hashlib
import importlib.util
import os
import re
import subprocess
from pathlib import Path

import update_grpc_protos as protos

BAD_LOCK = "dengjen-tts.lock: needs 'version = X.Y.Z' and a 64-hex 'sha256 ='"
VERSION = "4.0.3"
ZIP_DIGEST = "a" * 64
PROTO_DIR = Path(
    "addon/synthDrivers/dengjen_neural_voices/adapters/dengjen_grpc/grpc_protos"
)
PROTO = "dengjen_grpc.proto"
PB2 = "dengjen_grpc_pb2.py"
PYI = "dengjen_grpc_pb2.pyi"
GRPC = "dengjen_grpc_pb2_grpc.py"
GENERATED = (PB2, PYI, GRPC)
OUT_FLAGS = {PB2: "--python_out=", PYI: "--pyi_out=", GRPC: "--grpc_python_out="}

NEW_PROTO = b'syntax = "proto3";\n'
NEW_OUTPUTS = {
    PB2: b"# Protobuf Python Version: 7.35.1\n",
    PYI: b"class Empty: ...\n",
    GRPC: b"import grpc\n\nimport dengjen_grpc_pb2 as dengjen__grpc__pb2\n",
}
RELATIVIZED = "import grpc\n\nfrom . import dengjen_grpc_pb2 as dengjen__grpc__pb2\n"
OLD_FILES = {
    "__init__.py": b"# keep\n",
    PROTO: b"old proto\n",
    PB2: b"# Protobuf Python Version: 7.0.0\n# old\n",
    PYI: b"# old pyi\n",
    GRPC: b"# old grpc\n",
}

REPO_ROOT = Path(__file__).resolve().parents[2]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def lock_text(proto_line, version=VERSION):
    head = f"version = {version}\nsha256 = {ZIP_DIGEST}\n"
    return head + ("" if proto_line is None else f"{proto_line}\n")


def snapshot(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
        for path in sorted(root.rglob("*"))
    }


def option(argv, prefix):
    return next(a.removeprefix(prefix) for a in argv if a.startswith(prefix))


class Repo:
    def __init__(self, root, monkeypatch):
        self.monkeypatch = monkeypatch
        self.root = root
        self.proto_dir = root / PROTO_DIR
        self.lock = root / "dengjen-tts.lock"
        self.proto_dir.mkdir(parents=True)
        monkeypatch.chdir(root)
        for name, content in OLD_FILES.items():
            (self.proto_dir / name).write_bytes(content)
        self.urls, self.calls, self.specs = [], [], []
        self.grpc_tools(installed=True)
        self.serve(NEW_PROTO)
        self.protoc()

    def pin(self, proto_line, version=VERSION):
        self.lock.write_text(lock_text(proto_line, version))

    def serve(self, proto, pin=True):
        def fake_get(url):
            self.urls.append(url)
            return proto

        self.monkeypatch.setattr(protos, "_get", fake_get)
        if pin:
            self.pin(f"proto = {sha(proto)}")

    def grpc_tools(self, installed):
        real = importlib.util.find_spec

        def fake_find_spec(name, *args):
            self.specs.append(name)
            if name == "grpc_tools":
                return object() if installed else None
            return real(name, *args)

        self.monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)

    def protoc(self, outputs=NEW_OUTPUTS, returncode=0):
        def fake_run(argv, **kwargs):
            self.record(argv, kwargs)
            for name, content in outputs.items():
                (Path(option(argv, OUT_FLAGS[name])) / name).write_bytes(content)
            if returncode and kwargs.get("check"):
                raise subprocess.CalledProcessError(returncode, argv)
            return subprocess.CompletedProcess(argv, returncode)

        self.monkeypatch.setattr(subprocess, "run", fake_run)

    def record(self, argv, kwargs):
        include = Path(option(argv, "-I")).resolve()
        self.calls.append(
            {
                "argv": list(argv),
                "kwargs": kwargs,
                "include": include,
                "proto": Path(argv[-1]).read_bytes(),
                "proto_dir": snapshot(self.proto_dir),
            }
        )

    def read(self, name):
        return (self.proto_dir / name).read_bytes()

    def text(self, name):
        return (self.proto_dir / name).read_text()

    def tree(self):
        return snapshot(self.proto_dir)


def repo_file(name):
    path = REPO_ROOT / PROTO_DIR / name
    assert path.is_file(), f"committed file missing: {path}"
    return path.read_bytes()


def committed(name):
    return repo_file(name).replace(b"\r\n", b"\n")


def committed_grpc_stub(tools_version="1.85.4"):
    line = f"GRPC_GENERATED_VERSION = '{tools_version}'".encode()
    stub, count = re.subn(rb"GRPC_GENERATED_VERSION = '[\d.]+'", line, committed(GRPC))
    assert count == 1
    return stub.replace(b"\n", os.linesep.encode())


class RealRepo:
    def __init__(self, root, monkeypatch):
        assert importlib.util.find_spec("grpc_tools"), "grpc_tools is not installed"
        self.monkeypatch = monkeypatch
        self.proto_dir = root / PROTO_DIR
        self.proto_dir.mkdir(parents=True)
        self.lock = root / "dengjen-tts.lock"
        monkeypatch.chdir(root)
        (self.proto_dir / "__init__.py").write_bytes(b"")

    def serve(self, proto):
        self.lock.write_text(lock_text(f"proto = {sha(proto)}"))
        self.monkeypatch.setattr(protos, "_get", lambda url: proto)

    def read(self, name):
        return (self.proto_dir / name).read_bytes()

    def tree(self):
        return snapshot(self.proto_dir)
