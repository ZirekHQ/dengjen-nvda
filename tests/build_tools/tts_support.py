import hashlib
import io
import json
import threading
import zipfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import update_dengjen_tts as updater

VERSION = "3.3.1"
EXE = "dengjen-tts-grpc.exe"
DLL = "onnxruntime.dll"
NOTICE_PATH = "NOTICES/COPYING - dengjen-tts-grpc"
ENTRIES = {EXE: b"exe-3", "NOTICE": b"notice-3", DLL: b"ort-3"}
DOWNLOAD = "https://downloads.invalid/"
RAW = "https://raw.githubusercontent.com/"
PROTO_BYTES = b'syntax = "proto3";\n'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_zip(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def extractable(name):
    top_level_dll = name.lower().endswith(".dll") and not {"/", "\\"} & set(name)
    return name in (EXE, "NOTICE") or top_level_dll


def file_hashes(entries):
    return {name: sha(entries[name]) for name in sorted(entries) if extractable(name)}


def lock_text(digest, files, version=VERSION, proto=None):
    lines = [f"version = {version}", f"sha256 = {digest}"]
    lines += [f"proto = {proto}"] if proto else []
    lines += [f"file = {file_hash} {name}" for name, file_hash in files.items()]
    return "".join(f"{line}\n" for line in lines)


def installed_stamp(payload, version=VERSION):
    return f"{version} {sha(payload)}"


def without_reinstall_notices(output):
    return [line for line in output.splitlines() if "; reinstalling." not in line]


def tree(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class Install:
    def __init__(self, root, monkeypatch):
        self.monkeypatch = monkeypatch
        self.bin = root / "bin"
        (self.bin / "NOTICES").mkdir(parents=True)
        self.lock = root / "dengjen-tts.lock"
        self.marker = self.bin / ".dengjen-tts-fetched"
        self.calls = []

    def release(self, entries=ENTRIES, version=VERSION, files=None):
        payload = make_zip(entries)
        files = file_hashes(entries) if files is None else files
        self.lock.write_text(lock_text(sha(payload), files, version))
        self.serve(payload)
        return payload

    def serve(self, payload):
        def fake_get(url):
            self.calls.append(url)
            return payload

        self.monkeypatch.setattr(updater, "_get", fake_get)

    def put(self, name, content=b"x"):
        path = self.bin / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def fetch(self):
        updater.fetch(self.lock, self.bin, self.marker)

    def tree(self):
        return tree(self.bin)


def release(tag="grpc-release-v2.0.4", payload=b"", draft=False, prerelease=False):
    asset = {
        "name": f"{tag}-windows-x64.zip",
        "browser_download_url": f"{DOWNLOAD}{tag}.zip",
        "digest": f"sha256:{sha(payload)}",
    }
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": prerelease,
        "assets": [asset],
    }


class Github:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.urls = []

    def serve(self, api, payload=b""):
        def fake_get(url):
            self.urls.append(url)
            if url.startswith(DOWNLOAD):
                return payload
            if url.startswith(RAW):
                return PROTO_BYTES
            return json.dumps(api(url)).encode()

        self.monkeypatch.setattr(updater, "_get", fake_get)


def recording_handler(seen, status, headers, body):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers)
            self.send_response(status)
            for key, value in (*headers, ("Content-Length", str(len(body)))):
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    return Handler


@contextmanager
def http_server(status, headers=(), body=b""):
    seen = []
    handler = recording_handler(seen, status, headers, body)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/asset", seen
    finally:
        server.shutdown()
        server.server_close()


def repo_layout(root):
    bin_dir = Path(root) / "addon/synthDrivers/dengjen_neural_voices/bin"
    (bin_dir / "NOTICES").mkdir(parents=True)
    return bin_dir
