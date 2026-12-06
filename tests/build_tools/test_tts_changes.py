import sys

import pytest

import update_dengjen_tts as updater
from tests.build_tools.tts_support import (
    DLL,
    ENTRIES,
    EXE,
    NOTICE_PATH,
    PROTO_BYTES,
    VERSION,
    file_hashes,
    http_server,
    installed_stamp,
    lock_text,
    make_zip,
    release,
    sha,
    tree,
)

FAKE_TOKEN = "ghp_" + "0" * 36
HASH = "c" * 64
GOOD = file_hashes(ENTRIES)
NEW_ENTRIES = {EXE: b"exe-4", "NOTICE": b"notice-4", "new.dll": b"new"}


def assert_rejected(install):
    with pytest.raises(SystemExit):
        install.fetch()


def installed_then_upgraded(install, marker_extra=()):
    install.release()
    for name, entry in ((EXE, EXE), (DLL, DLL), (NOTICE_PATH, "NOTICE")):
        install.put(name, ENTRIES[entry])
    old = [installed_stamp(make_zip(ENTRIES)), EXE, DLL, *marker_extra]
    install.marker.write_text("".join(f"{line}\n" for line in old))
    return install.release(NEW_ENTRIES, version="4.0.0")


@pytest.mark.parametrize(
    "files",
    [
        {},
        {"NOTICE": GOOD["NOTICE"], DLL: GOOD[DLL]},
        {**GOOD, DLL: "c" * 63},
        {**GOOD, DLL: "c" * 65},
        {**GOOD, DLL: "C" * 64},
        {**GOOD, DLL: "z" * 64},
        {**GOOD, "": HASH},
        {**GOOD, "nested/x.dll": HASH},
        {**GOOD, "nested\\x.dll": HASH},
        {**GOOD, "../x.dll": HASH},
        {**GOOD, "..\\x.dll": HASH},
        {**GOOD, "/abs/x.dll": HASH},
        {**GOOD, "C:x.dll": HASH},
        {**GOOD, "other.exe": HASH},
        {**GOOD, "README.md": HASH},
        {**GOOD, NOTICE_PATH: HASH},
        {**GOOD, "nested/dengjen-tts-grpc.exe": HASH},
    ],
)
def test_rule074_fetch_rejects_a_lock_with_bad_file_lines(install, files):
    install.release(files=files)
    assert_rejected(install)
    assert install.calls == []
    assert install.tree() == {}


@pytest.mark.parametrize(
    "name, installed_as",
    [(EXE, EXE), (DLL, DLL), ("NOTICE", NOTICE_PATH), ("second.dll", "second.dll")],
)
@pytest.mark.parametrize("damage", ["altered", "missing"])
def test_rule074_damaged_file_is_reported_and_reinstalled(
    install, capsys, name, installed_as, damage
):
    entries = {**ENTRIES, "second.dll": b"second"}
    install.release(entries)
    install.fetch()
    path = install.bin / installed_as
    path.write_bytes(b"tampered") if damage == "altered" else path.unlink()
    capsys.readouterr()
    install.fetch()
    assert capsys.readouterr().out.splitlines() == [
        f"dengjen-tts-grpc: {name} does not match dengjen-tts.lock; reinstalling.",
        "Installed dengjen-tts-grpc 3.3.1.",
    ]
    assert path.read_bytes() == entries[name]
    assert len(install.calls) == 2


@pytest.mark.parametrize(
    "names", [[], [EXE, DLL], [DLL], [EXE, DLL, "../x.dll", "NOTICE"]]
)
def test_rule074_poisoned_marker_does_not_pass_an_altered_exe(install, names):
    payload = install.release()
    install.fetch()
    install.put(EXE, b"tampered")
    install.marker.write_text("\n".join([installed_stamp(payload), *names]))
    install.fetch()
    assert (install.bin / EXE).read_bytes() == b"exe-3"
    assert len(install.calls) == 2


def test_rule074_zip_entry_with_a_drive_prefix_is_not_installed(install):
    install.release({**ENTRIES, "C:drive.dll": b"no"}, files=GOOD)
    install.fetch()
    installed = install.tree()
    del installed[install.marker.name]
    assert installed == {
        EXE: ENTRIES[EXE],
        DLL: ENTRIES[DLL],
        NOTICE_PATH: ENTRIES["NOTICE"],
    }


def test_rule074_release_without_dlls_is_not_downloaded_twice(install, capsys):
    install.release({EXE: b"exe-3", "NOTICE": b"notice-3"})
    install.fetch()
    capsys.readouterr()
    install.fetch()
    assert len(install.calls) == 1
    assert capsys.readouterr().out == "dengjen-tts-grpc 3.3.1 already installed.\n"


@pytest.mark.parametrize(
    "entries, files",
    [
        (NEW_ENTRIES, {**file_hashes(NEW_ENTRIES), EXE: HASH}),
        (NEW_ENTRIES, {**file_hashes(NEW_ENTRIES), "new.dll": HASH}),
        (NEW_ENTRIES, {**file_hashes(NEW_ENTRIES), "NOTICE": HASH}),
        (NEW_ENTRIES, {**file_hashes(NEW_ENTRIES), "absent.dll": HASH}),
        ({**NEW_ENTRIES, "extra.dll": b"e"}, file_hashes(NEW_ENTRIES)),
        ({EXE: b"exe-4", "new.dll": b"new"}, file_hashes(NEW_ENTRIES)),
        ({"NOTICE": b"notice-4", "new.dll": b"new"}, file_hashes(NEW_ENTRIES)),
    ],
)
def test_rule074_zip_entries_must_equal_the_locked_files(install, entries, files):
    installed_then_upgraded(install)
    install.release(entries, version="4.0.0", files=files)
    before = install.tree()
    assert_rejected(install)
    assert len(install.calls) == 1
    assert install.tree() == before


def test_rule074_marker_lists_the_stamp_then_the_engine_files(install):
    entries = {**ENTRIES, "second.dll": b"second", "nested/x.dll": b"no"}
    payload = install.release(entries)
    install.fetch()
    lines = install.marker.read_text().splitlines()
    assert lines[0] == installed_stamp(payload)
    assert sorted(lines[1:]) == sorted([EXE, DLL, "second.dll"])


@pytest.mark.parametrize("stray", ["stray.dll", "stray.exe", "STRAY.DLL"])
@pytest.mark.parametrize("already_installed", [False, True])
def test_rule074_unrecorded_engine_file_stops_fetch_untouched(
    install, stray, already_installed
):
    install.release()
    if already_installed:
        install.fetch()
    install.put(stray, b"planted")
    before, downloads = install.tree(), len(install.calls)
    with pytest.raises(SystemExit) as exit_info:
        install.fetch()
    assert stray in str(exit_info.value.code)
    assert len(install.calls) == downloads
    assert install.tree() == before


def test_rule074_upgrade_deletes_recorded_files_the_new_lock_drops(install):
    install.put("recorded.exe", b"r")
    install.put("notes.txt", b"n")
    payload = installed_then_upgraded(install, ["recorded.exe"])
    install.fetch()
    files = install.tree()
    marker = files.pop(install.marker.name).decode().splitlines()
    assert files == {
        EXE: b"exe-4",
        "new.dll": b"new",
        NOTICE_PATH: b"notice-4",
        "notes.txt": b"n",
    }
    assert marker[0] == installed_stamp(payload, "4.0.0")
    assert sorted(marker[1:]) == sorted([EXE, "new.dll"])


def test_rule074_recorded_dll_outside_the_lock_is_not_skipped_over(install):
    payload = install.release()
    install.fetch()
    install.put("planted.dll", b"planted")
    install.marker.write_text(f"{installed_stamp(payload)}\nplanted.dll\n")
    install.fetch()
    assert "planted.dll" not in install.tree()
    assert len(install.calls) == 2


def test_rule074_interrupted_upgrade_can_be_reverted_without_cleanup(install):
    install.release()
    install.fetch()
    notices = (install.bin / NOTICE_PATH).parent
    (install.bin / NOTICE_PATH).unlink()
    notices.rmdir()
    install.release(NEW_ENTRIES, version="4.0.0")
    with pytest.raises(FileNotFoundError):
        install.fetch()
    notices.mkdir()
    install.release()
    install.fetch()
    assert "new.dll" not in install.tree()
    assert install.tree()[EXE] == b"exe-3"


def interrupt(install, entries, version):
    (install.bin / NOTICE_PATH).unlink(missing_ok=True)
    (install.bin / NOTICE_PATH).parent.rmdir()
    install.release(entries, version=version)
    with pytest.raises(FileNotFoundError):
        install.fetch()
    (install.bin / NOTICE_PATH).parent.mkdir()


def test_rule074_interrupted_upgrade_drops_old_files_before_writing_new(install):
    install.release()
    install.fetch()
    interrupt(install, NEW_ENTRIES, "4.0.0")
    files = install.tree()
    assert DLL not in files
    assert (files[EXE], files["new.dll"]) == (b"exe-4", b"new")


def test_rule074_interrupted_install_has_written_all_but_the_notice(install):
    interrupt(install, {"NOTICE": b"n4", EXE: b"exe-4"}, "4.0.0")
    assert install.tree()[EXE] == b"exe-4"


def test_rule074_two_interrupted_upgrades_leave_nothing_unrecorded(install):
    install.release()
    install.fetch()
    interrupt(install, NEW_ENTRIES, "4.0.0")
    interrupt(install, {EXE: b"exe-5", "NOTICE": b"n5", "five.dll": b"5"}, "5.0.0")
    install.release()
    install.fetch()
    files = install.tree()
    assert {"new.dll", "five.dll"}.isdisjoint(files)
    assert files[EXE] == b"exe-3"
    assert f"{install.marker.name}.pending" not in files


def test_rule074_locked_stale_file_stays_on_record(install, monkeypatch):
    install.release()
    install.fetch()
    interrupt(install, NEW_ENTRIES, "4.0.0")
    install.release({EXE: b"exe-5", "NOTICE": b"n5"}, version="5.0.0")
    unlink = type(install.bin).unlink

    def locked(path, *args, **kwargs):
        if path.name == "new.dll":
            raise PermissionError("in use")
        unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(install.bin), "unlink", locked)
        with pytest.raises(PermissionError):
            install.fetch()
    install.fetch()
    assert "new.dll" not in install.tree()


def test_rule074_stale_file_already_gone_does_not_stop_fetch(install, monkeypatch):
    installed_then_upgraded(install)
    unlink = type(install.bin).unlink

    def gone_first(path, *args, **kwargs):
        if path.name == DLL:
            unlink(path)
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(type(install.bin), "unlink", gone_first)
    install.fetch()
    assert DLL not in install.tree()


@pytest.mark.skipif(sys.platform != "win32", reason="needs case-insensitive names")
def test_rule074_stale_names_differing_only_in_case_are_deleted_once(install):
    installed_then_upgraded(install, marker_extra=(DLL.upper(),))
    install.fetch()
    assert DLL not in install.tree()


def test_rule074_skip_records_the_files_of_a_one_line_marker(install):
    payload = install.release()
    install.fetch()
    install.marker.write_text(f"{installed_stamp(payload)}\n")
    install.put(f"{install.marker.name}.pending", b"")
    install.fetch()
    assert len(install.calls) == 1
    assert f"{install.marker.name}.pending" not in install.tree()
    install.release({EXE: b"exe-4", "NOTICE": b"n"}, version="4.0.0")
    install.fetch()
    assert DLL not in install.tree()


def test_rule074_failed_record_write_keeps_the_previous_record(install, monkeypatch):
    install.release()
    install.fetch()
    before = install.marker.read_bytes()

    def disk_full(path, *_args, **_kwargs):
        path.write_bytes(b"")
        raise OSError("disk full")

    monkeypatch.setattr(type(install.marker), "write_text", disk_full)
    with pytest.raises(OSError, match="disk full"):
        install.fetch()
    assert install.marker.read_bytes() == before


@pytest.mark.parametrize(
    "name", ["x\ny.dll", "x y.dll", " lead.dll", "ONNXRUNTIME.dll"]
)
def test_rule074_rule075_bump_rejects_a_name_the_lock_cannot_hold(
    tmp_path, github, name
):
    old = lock_text(HASH, GOOD, VERSION)
    lock = tmp_path / "x.lock"
    lock.write_text(old)
    payload = make_zip({**ENTRIES, name: b"x"})
    github.serve(lambda _url: [release(payload=payload)], payload)
    with pytest.raises(SystemExit):
        updater.bump(None, lock)
    assert lock.read_text() == old


def test_rule074_fetch_rejects_names_differing_only_in_case(install):
    install.release(files={**GOOD, DLL.upper(): HASH})
    assert_rejected(install)
    assert install.calls == []


def test_rule074_lock_without_file_lines_names_the_pinned_version(install):
    install.release(files={})
    with pytest.raises(SystemExit) as exit_info:
        install.fetch()
    assert "'bump 3.3.1'" in str(exit_info.value.code)


def test_rule074_unreadable_marker_reinstalls(install):
    install.release()
    install.fetch()
    install.marker.write_bytes(b"\xff\xfe")
    install.fetch()
    assert len(install.calls) == 2


def test_rule074_unverified_zip_deletes_no_recorded_file(install):
    installed_then_upgraded(install)
    install.serve(b"tampered")
    before = install.tree()
    assert_rejected(install)
    assert install.tree() == before


def test_rule074_marker_deletes_only_plain_engine_names(install):
    outside = install.bin.parent / "outside.dll"
    outside.write_bytes(b"o")
    kept = {"notes.txt": b"n", "nested/inner.dll": b"i", "NOTICES/other": b"x"}
    for name, content in kept.items():
        install.put(name, content)
    hostile = ["../outside.dll", "..\\outside.dll", str(outside), "..", "."]
    installed_then_upgraded(install, [*hostile, "", *kept, "NOTICES"])
    install.fetch()
    files = install.tree()
    assert outside.read_bytes() == b"o"
    assert {name: files[name] for name in kept} == kept
    assert DLL not in files


def test_rule074_one_line_marker_upgrades_when_files_are_all_locked(install):
    install.put(EXE, b"old")
    install.put(DLL, b"old")
    install.marker.write_text(f"1.0.0 {HASH}")
    payload = install.release()
    install.fetch()
    lines = install.marker.read_text().splitlines()
    assert lines[0] == installed_stamp(payload)
    assert sorted(lines[1:]) == sorted([EXE, DLL])
    assert (install.bin / EXE).read_bytes() == b"exe-3"


def test_rule074_one_line_marker_does_not_excuse_a_dropped_dll(install):
    install.put("old.dll", b"old")
    install.marker.write_text(f"1.0.0 {HASH}")
    install.release()
    before = install.tree()
    with pytest.raises(SystemExit) as exit_info:
        install.fetch()
    assert "old.dll" in str(exit_info.value.code)
    assert install.calls == []
    assert install.tree() == before


def test_rule074_rule075_bump_writes_sorted_file_lines(tmp_path, github):
    entries = {
        "zlib.dll": b"z",
        DLL: b"ort",
        "NOTICE": b"notice",
        EXE: b"exe",
        "Abc.DLL": b"a",
        "nested/x.dll": b"no",
        "README.md": b"no",
    }
    payload = make_zip(entries)
    github.serve(lambda _url: [release(payload=payload)], payload)
    updater.bump(None, tmp_path / "x.lock")
    names = ["Abc.DLL", "NOTICE", EXE, DLL, "zlib.dll"]
    expected = {name: sha(entries[name]) for name in names}
    assert (tmp_path / "x.lock").read_text() == lock_text(
        sha(payload), expected, "2.0.4", proto=sha(PROTO_BYTES)
    )


def test_rule074_rule075_bumped_lock_pins_what_fetch_installs(install, github):
    payload = make_zip(ENTRIES)
    github.serve(lambda _url: [release(payload=payload)], payload)
    updater.bump(None, install.lock)
    assert install.lock.read_text() == lock_text(
        sha(payload), GOOD, "2.0.4", proto=sha(PROTO_BYTES)
    )
    install.serve(payload)
    install.fetch()
    assert tree(install.bin)[EXE] == b"exe-3"


def test_rule075_bump_rejects_a_zip_without_the_exe(tmp_path, github):
    old = lock_text(HASH, GOOD, VERSION)
    lock = tmp_path / "x.lock"
    lock.write_text(old)
    payload = make_zip({"NOTICE": b"n", DLL: b"ort"})
    github.serve(lambda _url: [release(payload=payload)], payload)
    with pytest.raises(SystemExit):
        updater.bump(None, lock)
    assert lock.read_text() == old


def test_rule075_redirect_target_does_not_receive_the_token(monkeypatch):
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("GITHUB_TOKEN", FAKE_TOKEN)
    with (
        http_server(200, body=b"asset") as (target, target_seen),
        http_server(302, [("Location", target)]) as (url, _origin_seen),
    ):
        assert updater._get(url) == b"asset"
    assert target_seen[0]["Authorization"] is None
