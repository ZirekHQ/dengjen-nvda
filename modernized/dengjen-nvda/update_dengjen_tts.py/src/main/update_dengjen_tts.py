"""Pins and fetches the dengjen-tts gRPC engine binary bundled into the add-on.

Usage:
    python update_dengjen_tts.py fetch           install the release pinned in dengjen-tts.lock
    python update_dengjen_tts.py bump [VERSION]  re-pin to VERSION (default: latest stable)
"""

import hashlib
import io
import json
import os
import re
import sys
import urllib.request
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

REPO = "ZirekHQ/dengjen"
TAG_PREFIX = "grpc-release-v"
LOCK = Path("dengjen-tts.lock")
BIN_DIR = Path("addon/synthDrivers/dengjen_neural_voices/bin")
MARKER = BIN_DIR / ".dengjen-tts-fetched"
PROTO_PATH_IN_REPO = "crates/frontends/grpc/proto/dengjen_grpc.proto"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_RELEASE_PAGES = 10
RELEASES_PER_PAGE = 100

EXE = "dengjen-tts-grpc.exe"
NOTICE = "NOTICE"
NOTICE_TARGET = Path("NOTICES", "COPYING - dengjen-tts-grpc")
REQUIRED = (EXE, NOTICE)


# RULE-074: the pinned release zip and every file installed from it.
@dataclass(frozen=True)
class Pin:
    version: str
    sha256: str
    files: dict[str, str]

    @property
    def stamp(self) -> str:
        return f"{self.version} {self.sha256}"

    @property
    def binaries(self) -> set[str]:
        return {name for name in self.files if name != NOTICE}


@dataclass(frozen=True)
class Marker:
    stamp: str
    binaries: tuple[str, ...]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _get(url: str) -> bytes:
    headers = {"User-Agent": "dengjen-nvda-update", "Accept": "application/json"}
    request = urllib.request.Request(url, headers=headers)
    if token := os.environ.get("GITHUB_TOKEN"):
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request) as response:
        return response.read()


def _lock_fields(path: Path) -> list[tuple[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    pairs = (line.split("=", 1) for line in lines if "=" in line)
    return [(key.strip(), value.strip()) for key, value in pairs]


def read_lock(path: Path = LOCK) -> tuple[str, str]:
    """Return the pinned version and zip sha256; exit if either is missing or malformed."""
    fields = dict(_lock_fields(path))
    version, digest = fields.get("version", ""), fields.get("sha256", "")
    if not (VERSION_RE.match(version) and DIGEST_RE.match(digest)):
        raise SystemExit(f"{path}: needs 'version = X.Y.Z' and a 64-hex 'sha256 ='")
    return version, digest


# RULE-077: the digest of the proto that the engine bindings are generated from.
def read_proto_digest(path: Path = LOCK) -> str:
    """Return the pinned proto sha256; exit if it is missing or malformed."""
    fields = dict(_lock_fields(path))
    digest = fields.get("proto", "")
    if not DIGEST_RE.match(digest):
        raise SystemExit(
            f"{path}: needs a 64-hex 'proto =' line; run 'bump {fields.get('version')}'"
        )
    return digest


def _is_plain(name: str) -> bool:
    # ':' makes a drive-relative path on Windows, which escapes the target directory.
    return not set("/\\:") & set(name)


def _is_binary(name: str) -> bool:
    return _is_plain(name) and name.lower().endswith((".dll", ".exe"))


def _is_engine_entry(name: str) -> bool:
    return name in REQUIRED or (_is_plain(name) and name.lower().endswith(".dll"))


def _is_lockable(names: list[str]) -> bool:
    """Whether every name survives a lock round trip and names its own Windows file."""
    intact = all(name.isprintable() and name == name.strip() for name in names)
    return intact and len({name.casefold() for name in names}) == len(names)


def _locked_files(path: Path, version: str) -> dict[str, str]:
    values = [value for key, value in _lock_fields(path) if key == "file"]
    entries = [value.split(maxsplit=1) for value in values]
    valid = all(
        len(entry) == 2 and DIGEST_RE.match(entry[0]) and _is_engine_entry(entry[1])
        for entry in entries
    )
    files = {entry[1]: entry[0] for entry in entries} if valid else {}
    complete = len(files) == len(entries) and set(REQUIRED) <= set(files)
    if not (complete and _is_lockable(list(files))):
        raise SystemExit(f"{path}: bad or missing 'file =' lines; run 'bump {version}'")
    return files


def read_pin(path: Path = LOCK) -> Pin:
    version, digest = read_lock(path)
    return Pin(version, digest, _locked_files(path, version))


def write_pin(pin: Pin, proto_sha256: str, path: Path = LOCK) -> None:
    lines = [f"version = {pin.version}", f"sha256 = {pin.sha256}"]
    lines += [f"proto = {proto_sha256}"]
    lines += [f"file = {digest} {name}" for name, digest in sorted(pin.files.items())]
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def asset_url(version: str) -> str:
    name = f"dengjen-tts-grpc-v{version}-windows-x64.zip"
    return f"https://github.com/{REPO}/releases/download/{TAG_PREFIX}{version}/{name}"


def proto_url(version: str) -> str:
    return f"https://raw.githubusercontent.com/{REPO}/v{version}/{PROTO_PATH_IN_REPO}"


def _extract(zip_bytes: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        names = list(filter(_is_engine_entry, archive.namelist()))
        if not _is_lockable(names):
            raise SystemExit(f"zip holds names the lock cannot record: {names!r}")
        return {name: archive.read(name) for name in names}


def _target(bin_dir: Path, name: str) -> Path:
    return bin_dir / (NOTICE_TARGET if name == NOTICE else name)


def _read_marker(path: Path) -> Marker:
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    stamp, *binaries = text.splitlines() or [""]
    return Marker(stamp, tuple(binaries))


def _write_marker(path: Path, stamp: str, binaries: Iterable[str]) -> None:
    lines = [stamp, *sorted(binaries)]
    draft = path.with_name(f"{path.name}.tmp")
    draft.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    draft.replace(path)


def _refuse_unknown(bin_dir: Path, known: set[str]) -> None:
    present = (p.name for p in bin_dir.glob("*") if p.is_file())
    unknown = sorted(n for n in present if _is_binary(n) and n not in known)
    if unknown:
        raise SystemExit(
            f"{bin_dir}: not installed by this tool: {', '.join(unknown)}; "
            "delete and fetch again"
        )


def _stale(bin_dir: Path, pin: Pin, recorded: Iterable[str]) -> list[Path]:
    names = (n for n in recorded if _is_binary(n) and n not in pin.files)
    return [bin_dir / n for n in names if (bin_dir / n).is_file()]


def _damaged(bin_dir: Path, pin: Pin) -> list[str]:
    def intact(name: str, digest: str) -> bool:
        path = _target(bin_dir, name)
        return path.is_file() and _sha256(path.read_bytes()) == digest

    return [name for name, digest in pin.files.items() if not intact(name, digest)]


def _report(damaged: list[str]) -> None:
    for name in damaged:
        print(
            f"dengjen-tts-grpc: {name} does not match dengjen-tts.lock; reinstalling."
        )


def _download(pin: Pin) -> dict[str, bytes]:
    data = _get(asset_url(pin.version))
    if (actual := _sha256(data)) != pin.sha256:
        raise SystemExit(
            f"sha256 mismatch for {pin.version}: pinned {pin.sha256}, got {actual}"
        )
    entries = _extract(data)
    if {name: _sha256(content) for name, content in entries.items()} != pin.files:
        raise SystemExit(f"{pin.version}: zip contents differ from the locked files")
    return entries


def _install(entries: dict[str, bytes], bin_dir: Path) -> None:
    for name in sorted(entries, key=lambda n: n == NOTICE):
        _target(bin_dir, name).write_bytes(entries[name])


def _replace(
    pin: Pin, bin_dir: Path, pending: Path, recorded: set[str], stale: list[Path]
) -> None:
    entries = _download(pin)
    # An interrupted run must leave every file it may have written on record.
    _write_marker(pending, pin.stamp, pin.binaries | recorded)
    for path in stale:
        path.unlink()
    _install(entries, bin_dir)


def _converge(pin: Pin, bin_dir: Path, marker: Path, pending: Path) -> bool:
    """Make bin_dir match `pin`; return whether it had to install anything."""
    previous = _read_marker(marker)
    recorded = {*previous.binaries, *_read_marker(pending).binaries}
    _refuse_unknown(bin_dir, {*pin.files, *recorded})
    stale = _stale(bin_dir, pin, recorded)
    damaged = _damaged(bin_dir, pin)
    same_pin = previous.stamp == pin.stamp
    if same_pin and not stale and not damaged:
        return False
    if same_pin:
        _report(damaged)
    _replace(pin, bin_dir, pending, recorded, stale)
    return True


# RULE-074: after a fetch, bin_dir holds exactly the engine files the lock names.
def fetch(lock: Path = LOCK, bin_dir: Path = BIN_DIR, marker: Path = MARKER) -> None:
    pin = read_pin(lock)
    pending = marker.with_name(f"{marker.name}.pending")
    installed = _converge(pin, bin_dir, marker, pending)
    _write_marker(marker, pin.stamp, pin.binaries)
    pending.unlink(missing_ok=True)
    if installed:
        print(f"Installed dengjen-tts-grpc {pin.version}.")
    else:
        print(f"dengjen-tts-grpc {pin.version} already installed.")


def _is_stable_grpc(release: dict) -> bool:
    tag = release["tag_name"]
    return bool(
        tag.startswith(TAG_PREFIX)
        and VERSION_RE.match(tag.removeprefix(TAG_PREFIX))
        and not release["draft"]
        and not release["prerelease"]
    )


# RULE-075: a named version is taken as published, draft or pre-release included.
def fetch_release(version: str | None) -> dict:
    """Return the release tagged `version`, or the first listed stable grpc release."""
    base = f"https://api.github.com/repos/{REPO}/releases"
    if version:
        return json.loads(_get(f"{base}/tags/{TAG_PREFIX}{version}"))
    for page in range(1, MAX_RELEASE_PAGES + 1):
        url = f"{base}?per_page={RELEASES_PER_PAGE}&page={page}"
        releases = json.loads(_get(url))
        if match := next(filter(_is_stable_grpc, releases), None):
            return match
        if len(releases) < RELEASES_PER_PAGE:
            break
    raise SystemExit(f"No stable {TAG_PREFIX}* release found in {REPO}.")


def verify_digest(data: bytes, asset: dict) -> None:
    """Exit unless the asset carries a sha256 digest that matches `data`."""
    expected = (asset.get("digest") or "").removeprefix("sha256:")
    if not DIGEST_RE.match(expected):
        raise SystemExit(f"{asset['name']}: the release publishes no sha256 digest")
    if _sha256(data) != expected:
        raise SystemExit(f"{asset['name']}: sha256 does not match the release digest")


def _verified_pin(version: str, asset: dict) -> Pin:
    data = _get(asset["browser_download_url"])
    verify_digest(data, asset)
    files = {name: _sha256(content) for name, content in _extract(data).items()}
    if missing := sorted(set(REQUIRED) - set(files)):
        raise SystemExit(f"{asset['name']}: missing {', '.join(missing)}")
    return Pin(version, _sha256(data), files)


# RULE-075: re-pin from the publisher's verified zip.
# RULE-077: record the proto digest the next stub regeneration must match.
def bump(version: str | None, lock: Path = LOCK) -> None:
    release = fetch_release(version)
    resolved = release["tag_name"].removeprefix(TAG_PREFIX)
    asset = next(a for a in release["assets"] if a["name"].endswith("-windows-x64.zip"))
    proto_sha256 = _sha256(_get(proto_url(resolved)))
    write_pin(_verified_pin(resolved, asset), proto_sha256, lock)
    print(f"Pinned dengjen-tts-grpc {resolved}.")


def main(argv: list[str]) -> None:
    command, *rest = argv[1:] or ["fetch"]
    version = rest[0] if rest else None
    if version and not VERSION_RE.match(version):
        raise SystemExit(f"Not a MAJOR.MINOR.PATCH version: {version!r}")
    if command == "fetch":
        fetch()
    elif command == "bump":
        bump(version)
    else:
        raise SystemExit(f"Unknown command {command!r}; expected 'fetch' or 'bump'.")


if __name__ == "__main__":
    main(sys.argv)
