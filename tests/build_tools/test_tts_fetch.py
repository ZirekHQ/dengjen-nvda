import subprocess
import sys
import urllib.error
import zipfile
from pathlib import Path

import pytest

import update_dengjen_tts as updater
from tests.build_tools.tts_support import (
    DLL,
    DOWNLOAD,
    ENTRIES,
    EXE,
    NOTICE_PATH,
    VERSION,
    file_hashes,
    http_server,
    installed_stamp,
    lock_text,
    make_zip,
    release,
    repo_layout,
    sha,
    without_reinstall_notices,
)

DIGEST = "a" * 64
OTHER_DIGEST = "b" * 64
API = "https://api.github.com/repos/ZirekHQ/dengjen/releases"
FAKE_TOKEN = "ghp_" + "0" * 36
ZIP = make_zip(ENTRIES)
INSTALLED = {EXE: b"exe-3", DLL: b"ort-3", NOTICE_PATH: b"notice-3"}
OLD_LOCK = f"version = 1.0.0\nsha256 = {DIGEST}\n"


def engine_files(install):
    tree = install.tree()
    tree.pop(install.marker.name, None)
    return tree


def write_text(path, text):
    path.write_text(text)
    return path


def test_rule074_rule075_constants_name_the_repo_tags_and_paths():
    bin_dir = Path("addon/synthDrivers/dengjen_neural_voices/bin")
    assert updater.REPO == "ZirekHQ/dengjen"
    assert updater.TAG_PREFIX == "grpc-release-v"
    assert updater.LOCK == Path("dengjen-tts.lock")
    assert updater.BIN_DIR == bin_dir
    assert updater.MARKER == bin_dir / ".dengjen-tts-fetched"
    assert updater.MAX_RELEASE_PAGES == 10


def test_rule074_asset_url_points_at_the_windows_zip_of_the_tag():
    assert updater.asset_url("3.3.1") == (
        "https://github.com/ZirekHQ/dengjen/releases/download/"
        "grpc-release-v3.3.1/dengjen-tts-grpc-v3.3.1-windows-x64.zip"
    )


@pytest.mark.parametrize(
    "text, expected",
    [
        (f"version = 2.0.3\nsha256 = {DIGEST}\n", ("2.0.3", DIGEST)),
        (f"version=2.0.3\nsha256={DIGEST}", ("2.0.3", DIGEST)),
        (f"  version   =  2.0.3  \r\n\tsha256 =\t{DIGEST}\r\n", ("2.0.3", DIGEST)),
        (f"sha256 = {DIGEST}\nversion = 2.0.3\n", ("2.0.3", DIGEST)),
        (
            f"pinned\n\nother = 1\nversion = 2.0.3\nsha256 = {DIGEST}\n",
            ("2.0.3", DIGEST),
        ),
        (f"version = 2.0.3\n# version = 9.9.9\nsha256 = {DIGEST}\n", ("2.0.3", DIGEST)),
        (f"version = 1.0.0\nversion = 2.0.3\nsha256 = {DIGEST}\n", ("2.0.3", DIGEST)),
        (f"version = 01.002.3\nsha256 = {DIGEST}\n", ("01.002.3", DIGEST)),
        (
            lock_text(DIGEST, {EXE: OTHER_DIGEST, "NOTICE": DIGEST}, "2.0.3"),
            ("2.0.3", DIGEST),
        ),
        (lock_text(DIGEST, {"not a valid entry": "zz"}, "2.0.3"), ("2.0.3", DIGEST)),
    ],
)
def test_rule074_read_lock_returns_version_and_zip_digest(tmp_path, text, expected):
    lock = write_text(tmp_path / "x.lock", text)
    assert updater.read_lock(lock) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "version = 2.0.3\n",
        f"sha256 = {DIGEST}\n",
        f"version = 2.0\nsha256 = {DIGEST}\n",
        f"version = v2.0.3\nsha256 = {DIGEST}\n",
        f"version = 2.0.3-beta.1\nsha256 = {DIGEST}\n",
        f"version = 2.0.3 = x\nsha256 = {DIGEST}\n",
        f"Version = 2.0.3\nsha256 = {DIGEST}\n",
        f"version = 2.0.3\nsha256 = {'a' * 63}\n",
        f"version = 2.0.3\nsha256 = {'a' * 65}\n",
        f"version = 2.0.3\nsha256 = {'A' * 64}\n",
        f"version = 2.0.3\nsha256 = {'g' * 64}\n",
        f"version = 2.0.3\nsha256 = sha256:{DIGEST}\n",
        f"version = 2.0.3\nsha256 = {DIGEST}\nsha256 = 00\n",
    ],
)
def test_rule074_read_lock_exits_on_missing_or_malformed_field(tmp_path, text):
    lock = write_text(tmp_path / "x.lock", text)
    with pytest.raises(SystemExit) as exit_info:
        updater.read_lock(lock)
    assert exit_info.value.code == (
        f"{lock}: needs 'version = X.Y.Z' and a 64-hex 'sha256 ='"
    )


def test_rule074_read_lock_defaults_to_the_lock_in_the_working_directory(
    tmp_path, monkeypatch
):
    write_text(tmp_path / "dengjen-tts.lock", f"version = 2.0.3\nsha256 = {DIGEST}\n")
    monkeypatch.chdir(tmp_path)
    assert updater.read_lock() == ("2.0.3", DIGEST)


def test_rule074_fresh_fetch_installs_exe_dll_and_notice(install, capsys):
    payload = install.release()
    install.fetch()
    assert engine_files(install) == INSTALLED
    assert install.marker.read_text().splitlines()[0] == installed_stamp(payload)
    assert install.calls == [updater.asset_url(VERSION)]
    output = capsys.readouterr().out
    assert without_reinstall_notices(output) == ["Installed dengjen-tts-grpc 3.3.1."]


def test_rule074_release_without_dlls_installs_exe_and_notice(install):
    install.release({EXE: b"exe-3", "NOTICE": b"notice-3"})
    install.fetch()
    assert engine_files(install) == {EXE: b"exe-3", NOTICE_PATH: b"notice-3"}
    assert install.marker.exists()


def test_rule074_extracts_only_exe_top_level_dlls_and_notice(install):
    ignored = {
        "nested/skipped.dll": b"no",
        "nested\\skipped.dll": b"no",
        "../escaped.dll": b"no",
        "..\\escaped.dll": b"no",
        "nested/dengjen-tts-grpc.exe": b"no",
        "nested/NOTICE": b"no",
        "other.exe": b"no",
        "README.md": b"no",
        "onnxruntime.dll.bak": b"no",
    }
    extra = {"UPPER.DLL": b"up", "espeak-ng.dll": b"es"}
    install.release({**ENTRIES, **extra, **ignored})
    install.fetch()
    assert engine_files(install) == {**INSTALLED, **extra}
    assert sorted(path.name for path in install.bin.parent.iterdir()) == [
        "bin",
        "dengjen-tts.lock",
    ]


def test_rule074_second_fetch_neither_downloads_nor_rewrites(install, capsys):
    install.release()
    install.fetch()
    before = install.tree()
    capsys.readouterr()
    install.fetch()
    assert len(install.calls) == 1
    assert install.tree() == before
    assert capsys.readouterr().out == "dengjen-tts-grpc 3.3.1 already installed.\n"


def test_rule074_one_line_marker_with_current_files_skips_download(install, capsys):
    payload = install.release()
    for name, content in INSTALLED.items():
        install.put(name, content)
    install.marker.write_text(installed_stamp(payload))
    install.fetch()
    assert install.calls == []
    assert capsys.readouterr().out == "dengjen-tts-grpc 3.3.1 already installed.\n"


@pytest.mark.parametrize("missing", [[EXE], [DLL], ["marker"]])
def test_rule074_missing_exe_only_dll_or_marker_downloads_again(
    install, capsys, missing
):
    install.release()
    install.fetch()
    for name in missing:
        (install.marker if name == "marker" else install.bin / name).unlink()
    capsys.readouterr()
    install.fetch()
    assert len(install.calls) == 2
    assert engine_files(install) == INSTALLED
    assert capsys.readouterr().out.splitlines()[-1] == (
        "Installed dengjen-tts-grpc 3.3.1."
    )


@pytest.mark.parametrize(
    "stamp",
    ["", f"1.0.0 {DIGEST}", f"{VERSION} {DIGEST}", f"1.0.0 {sha(ZIP)}"],
)
def test_rule074_stale_marker_downloads_and_overwrites(install, stamp):
    install.serve(ZIP)
    install.lock.write_text(lock_text(sha(ZIP), file_hashes(ENTRIES)))
    for name in INSTALLED:
        install.put(name, b"old")
    install.marker.write_text(stamp)
    install.fetch()
    assert len(install.calls) == 1
    assert engine_files(install) == INSTALLED
    assert install.marker.read_text().splitlines()[0] == installed_stamp(ZIP)


def test_rule074_upgrade_reports_only_the_install(install, capsys):
    install.release()
    install.fetch()
    install.release({**ENTRIES, EXE: b"exe-4"}, version="4.0.0")
    capsys.readouterr()
    install.fetch()
    assert capsys.readouterr().out == "Installed dengjen-tts-grpc 4.0.0.\n"


def test_rule074_zip_digest_mismatch_installs_nothing(install, capsys):
    payload = install.release()
    install.serve(payload + b"tampered")
    with pytest.raises(SystemExit) as exit_info:
        install.fetch()
    assert exit_info.value.code == (
        f"sha256 mismatch for 3.3.1: pinned {sha(payload)}, "
        f"got {sha(payload + b'tampered')}"
    )
    assert install.tree() == {}
    assert capsys.readouterr().out == ""


def test_rule074_zip_digest_mismatch_keeps_the_previous_install(install):
    install.release()
    install.fetch()
    before = install.tree()
    install.release({**ENTRIES, EXE: b"exe-4"}, version="4.0.0")
    install.serve(b"tampered")
    with pytest.raises(SystemExit):
        install.fetch()
    assert install.tree() == before


@pytest.mark.parametrize("lock", ["", "version = 3.3.1\n", "version = x\nsha256 = 0\n"])
def test_rule074_malformed_lock_stops_fetch_before_download(install, lock):
    install.serve(ZIP)
    install.lock.write_text(lock)
    with pytest.raises(SystemExit):
        install.fetch()
    assert install.calls == []
    assert install.tree() == {}


def test_rule074_missing_lock_raises_before_download(install):
    install.serve(ZIP)
    with pytest.raises(FileNotFoundError):
        install.fetch()
    assert install.calls == []


def test_rule074_download_error_propagates_and_installs_nothing(install, monkeypatch):
    def fail(_url):
        raise urllib.error.URLError("offline")

    install.release()
    monkeypatch.setattr(updater, "_get", fail)
    with pytest.raises(urllib.error.URLError):
        install.fetch()
    assert install.tree() == {}


def test_rule074_pinned_payload_that_is_not_a_zip_installs_nothing(install):
    install.serve(b"not a zip")
    install.lock.write_text(lock_text(sha(b"not a zip"), file_hashes(ENTRIES)))
    with pytest.raises(zipfile.BadZipFile):
        install.fetch()
    assert install.tree() == {}


def test_rule074_zip_without_exe_installs_nothing(install):
    entries = {"NOTICE": b"notice-3", DLL: b"ort-3"}
    install.release(entries, files=file_hashes(ENTRIES))
    with pytest.raises((KeyError, SystemExit)):
        install.fetch()
    assert install.tree() == {}


def test_rule074_zip_without_notice_fails_and_writes_no_marker(install):
    install.release({EXE: b"exe-3", DLL: b"ort-3"}, files=file_hashes(ENTRIES))
    with pytest.raises((KeyError, SystemExit)):
        install.fetch()
    assert not install.marker.exists()


def test_rule074_missing_notices_directory_fails_and_writes_no_marker(install):
    install.release()
    (install.bin / "NOTICES").rmdir()
    with pytest.raises(FileNotFoundError):
        install.fetch()
    assert not install.marker.exists()


def test_rule074_fetch_leaves_non_engine_and_nested_files_alone(install):
    others = {
        "notes.txt": b"n",
        ".gitignore": b"g",
        "NOTICES/other": b"o",
        "nested/stray.dll": b"s",
    }
    for name, content in others.items():
        install.put(name, content)
    install.release()
    install.fetch()
    install.fetch()
    assert engine_files(install) == {**INSTALLED, **others}


@pytest.mark.parametrize(
    "argv", [["u.py"], ["u.py", "fetch"], ["u.py", "fetch", "9.9.9"]]
)
def test_rule074_main_fetches_the_pinned_release_into_the_repo_layout(
    tmp_path, monkeypatch, install, argv
):
    install.release()
    bin_dir = repo_layout(tmp_path / "repo")
    write_text(tmp_path / "repo/dengjen-tts.lock", install.lock.read_text())
    monkeypatch.chdir(tmp_path / "repo")
    updater.main(argv)
    assert (bin_dir / EXE).read_bytes() == b"exe-3"
    assert (bin_dir / ".dengjen-tts-fetched").exists()
    assert install.calls == [updater.asset_url(VERSION)]


@pytest.mark.parametrize(
    "version",
    ["2.0", "v2.0.2", "2.0.2.1", "2.0.2-beta.1", " 2.0.2", "latest", "2.0.2; rm -rf /"],
)
@pytest.mark.parametrize("command", ["fetch", "bump", "install"])
def test_rule074_rule075_main_rejects_non_semver_version_before_the_command(
    command, version, github
):
    github.serve(lambda _url: [])
    with pytest.raises(SystemExit) as exit_info:
        updater.main(["u.py", command, version])
    assert exit_info.value.code == f"Not a MAJOR.MINOR.PATCH version: {version!r}"
    assert github.urls == []


@pytest.mark.parametrize("command", ["install", "Fetch", "BUMP", "--help", ""])
def test_rule074_rule075_main_rejects_unknown_command(command, github):
    github.serve(lambda _url: [])
    with pytest.raises(SystemExit) as exit_info:
        updater.main(["u.py", command])
    assert exit_info.value.code == (
        f"Unknown command {command!r}; expected 'fetch' or 'bump'."
    )
    assert github.urls == []


def test_rule074_script_entry_point_exits_1_with_the_message_on_stderr():
    done = subprocess.run(
        [sys.executable, "-B", updater.__file__, "install"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 1
    assert done.stderr == "Unknown command 'install'; expected 'fetch' or 'bump'.\n"
    assert done.stdout == ""


@pytest.mark.parametrize(
    "argv, url",
    [
        (["u.py", "bump"], f"{API}?per_page=100&page=1"),
        (["u.py", "bump", ""], f"{API}?per_page=100&page=1"),
        (["u.py", "bump", "2.0.4"], f"{API}/tags/grpc-release-v2.0.4"),
        (["u.py", "bump", "2.0.4", "extra"], f"{API}/tags/grpc-release-v2.0.4"),
        (["u.py", "bump", "2.0.4\n"], f"{API}/tags/grpc-release-v2.0.4\n"),
    ],
)
def test_rule075_main_bump_pins_into_the_working_directory_lock(
    tmp_path, monkeypatch, github, argv, url
):
    found = release(payload=ZIP)
    github.serve(lambda u: found if "/tags/" in u else [found], ZIP)
    monkeypatch.chdir(tmp_path)
    updater.main(argv)
    assert github.urls == [
        url,
        updater.proto_url("2.0.4"),
        f"{DOWNLOAD}grpc-release-v2.0.4.zip",
    ]
    assert updater.read_lock(tmp_path / "dengjen-tts.lock") == ("2.0.4", sha(ZIP))


def test_rule075_bump_replaces_the_pin_and_reports_it(tmp_path, github, capsys):
    lock = write_text(tmp_path / "x.lock", OLD_LOCK)
    github.serve(lambda _url: [release(payload=ZIP)], ZIP)
    updater.bump(None, lock)
    assert lock.read_text().splitlines()[:2] == [
        "version = 2.0.4",
        f"sha256 = {sha(ZIP)}",
    ]
    assert capsys.readouterr().out == "Pinned dengjen-tts-grpc 2.0.4.\n"


def test_rule075_latest_is_the_first_stable_grpc_release_listed(tmp_path, github):
    listing = [
        release("java-v9.0.0", ZIP),
        release("grpc-release-v3.0.0", ZIP, prerelease=True),
        release("grpc-release-v2.9.0", ZIP, draft=True),
        release("grpc-release-v2.8.0-rc1", ZIP),
        release("grpc-release-v2.7", ZIP),
        release("grpc-release-v", ZIP),
        release("x-grpc-release-v2.6.0", ZIP),
        release("grpc-release-v2.0.2", ZIP),
        release("grpc-release-v2.0.9", ZIP),
    ]
    github.serve(lambda _url: listing, ZIP)
    updater.bump(None, tmp_path / "x.lock")
    assert updater.read_lock(tmp_path / "x.lock") == ("2.0.2", sha(ZIP))
    assert github.urls[-1] == f"{DOWNLOAD}grpc-release-v2.0.2.zip"


@pytest.mark.parametrize("flags", [{"draft": True}, {"prerelease": True}])
def test_rule075_named_version_is_not_checked_for_draft_or_prerelease(
    tmp_path, github, flags
):
    github.serve(lambda _url: release(payload=ZIP, **flags), ZIP)
    updater.bump("2.0.4", tmp_path / "x.lock")
    assert updater.read_lock(tmp_path / "x.lock") == ("2.0.4", sha(ZIP))
    assert github.urls[0] == f"{API}/tags/grpc-release-v2.0.4"


def test_rule075_pinned_version_comes_from_the_returned_tag(tmp_path, github):
    github.serve(lambda _url: release("grpc-release-v2.0.5", ZIP), ZIP)
    updater.bump("2.0.4", tmp_path / "x.lock")
    assert updater.read_lock(tmp_path / "x.lock") == ("2.0.5", sha(ZIP))


def full_pages_then(found_on, found):
    filler = [release("java-v1.0.0")] * 100

    def api(url):
        page = int(url.rsplit("=", 1)[1])
        return found if page == found_on else filler

    return api


@pytest.mark.parametrize("page", [2, 10])
def test_rule075_latest_pages_through_full_pages(tmp_path, github, page):
    github.serve(full_pages_then(page, [release(payload=ZIP)]), ZIP)
    updater.bump(None, tmp_path / "x.lock")
    assert github.urls[:-2] == [
        f"{API}?per_page=100&page={n}" for n in range(1, page + 1)
    ]


def assert_no_stable_release(lock, github, pages):
    with pytest.raises(SystemExit) as exit_info:
        updater.bump(None, lock)
    assert exit_info.value.code == (
        "No stable grpc-release-v* release found in ZirekHQ/dengjen."
    )
    assert github.urls == [f"{API}?per_page=100&page={n}" for n in range(1, pages + 1)]
    assert not lock.exists()


def test_rule075_latest_gives_up_after_ten_full_pages(tmp_path, github):
    github.serve(full_pages_then(11, [release(payload=ZIP)]), ZIP)
    assert_no_stable_release(tmp_path / "x.lock", github, 10)


def test_rule075_page_limit_follows_max_release_pages(tmp_path, github, monkeypatch):
    monkeypatch.setattr(updater, "MAX_RELEASE_PAGES", 2)
    github.serve(full_pages_then(3, [release(payload=ZIP)]), ZIP)
    assert_no_stable_release(tmp_path / "x.lock", github, 2)


@pytest.mark.parametrize("size", [0, 1, 99])
def test_rule075_latest_stops_at_a_short_page(tmp_path, github, size):
    github.serve(lambda _url: [release("java-v1.0.0")] * size)
    assert_no_stable_release(tmp_path / "x.lock", github, 1)


def test_rule075_downloads_the_first_windows_x64_zip_asset(tmp_path, github):
    found = release(payload=ZIP)
    chosen = {**found["assets"][0], "name": "any-windows-x64.zip"}
    skipped = [
        {"name": "dengjen-linux-x64.zip", "browser_download_url": "no"},
        {"name": "dengjen-windows-x64.zip.sha256", "browser_download_url": "no"},
        {"name": "dengjen-windows-arm64.zip", "browser_download_url": "no"},
    ]
    later = {"name": "later-windows-x64.zip", "browser_download_url": "no"}
    found["assets"] = [*skipped, chosen, later]
    github.serve(lambda _url: [found], ZIP)
    updater.bump(None, tmp_path / "x.lock")
    assert github.urls[-1] == f"{DOWNLOAD}grpc-release-v2.0.4.zip"


def test_rule075_release_without_windows_asset_leaves_the_lock(tmp_path, github):
    lock = write_text(tmp_path / "x.lock", OLD_LOCK)
    found = {**release(payload=ZIP), "assets": []}
    github.serve(lambda _url: [found], ZIP)
    with pytest.raises(StopIteration):
        updater.bump(None, lock)
    assert lock.read_text() == OLD_LOCK


def bump_with_digest(tmp_path, github, digest_fields):
    found = release(payload=ZIP)
    asset = found["assets"][0]
    del asset["digest"]
    asset.update(digest_fields)
    github.serve(lambda _url: [found], ZIP)
    updater.bump(None, write_text(tmp_path / "x.lock", OLD_LOCK))


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"digest": None},
        {"digest": ""},
        {"digest": "sha256:"},
        {"digest": "sha256:00"},
        {"digest": f"sha256:{sha(ZIP).upper()}"},
        {"digest": f"sha512:{sha(ZIP)}"},
    ],
)
def test_rule075_absent_or_malformed_publisher_digest_exits(tmp_path, github, fields):
    with pytest.raises(SystemExit) as exit_info:
        bump_with_digest(tmp_path, github, fields)
    assert exit_info.value.code == (
        "grpc-release-v2.0.4-windows-x64.zip: the release publishes no sha256 digest"
    )
    assert (tmp_path / "x.lock").read_text() == OLD_LOCK


def test_rule075_wrong_publisher_digest_exits_and_keeps_the_lock(tmp_path, github):
    with pytest.raises(SystemExit) as exit_info:
        bump_with_digest(tmp_path, github, {"digest": f"sha256:{DIGEST}"})
    assert exit_info.value.code == (
        "grpc-release-v2.0.4-windows-x64.zip: sha256 does not match the release digest"
    )
    assert (tmp_path / "x.lock").read_text() == OLD_LOCK


def test_rule075_bare_hex_publisher_digest_is_accepted(tmp_path, github):
    bump_with_digest(tmp_path, github, {"digest": sha(ZIP)})
    assert updater.read_lock(tmp_path / "x.lock") == ("2.0.4", sha(ZIP))


@pytest.fixture
def direct_http(monkeypatch):
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    return monkeypatch


@pytest.mark.parametrize(
    "token, authorization",
    [(None, None), ("", None), (FAKE_TOKEN, f"Bearer {FAKE_TOKEN}")],
)
def test_rule075_get_sends_agent_accept_and_optional_bearer_token(
    direct_http, token, authorization
):
    if token is not None:
        direct_http.setenv("GITHUB_TOKEN", token)
    with http_server(200, body=b"payload") as (url, seen):
        assert updater._get(url) == b"payload"
    assert seen[0]["User-Agent"] == "dengjen-nvda-update"
    assert seen[0]["Accept"] == "application/json"
    assert seen[0]["Authorization"] == authorization


def test_rule075_get_follows_a_redirect_to_another_origin(direct_http):
    direct_http.setenv("GITHUB_TOKEN", FAKE_TOKEN)
    with (
        http_server(200, body=b"asset") as (target, target_seen),
        http_server(302, [("Location", target)]) as (url, origin_seen),
    ):
        assert updater._get(url) == b"asset"
    assert origin_seen[0]["Authorization"] == f"Bearer {FAKE_TOKEN}"
    assert target_seen[0]["User-Agent"] == "dengjen-nvda-update"
    assert target_seen[0]["Accept"] == "application/json"


def test_rule075_get_raises_on_an_http_error_status(direct_http):
    with (
        http_server(404) as (url, _seen),
        pytest.raises(urllib.error.HTTPError) as error,
    ):
        updater._get(url)
    assert error.value.code == 404
