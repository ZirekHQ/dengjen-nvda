import re
import shutil
from datetime import date, timedelta
from pathlib import Path

import pytest

from scripts.winvm.manifest import WINVM_DIR, Age, age, fingerprint, load

REPO = Path(__file__).resolve().parents[2]
PIN = re.compile(r"^([A-Za-z0-9._-]+)==([^\s;\\]+)", re.MULTILINE)


def _pins(path):
    text = path.read_text(encoding="utf-8")
    return {
        (re.sub(r"[-_.]+", "-", name).lower(), version)
        for name, version in PIN.findall(text)
    }


def test_manifest_pins_image_and_iso_by_digest():
    manifest = load()

    assert manifest.image.startswith("dockurr/windows@sha256:")
    assert (
        manifest.iso.sha256
        == "67cec5865eaa037a72ddc633a717a10a2bed50778862267223ddb9c60ef5da68"
    )


def test_every_installer_has_a_full_hash():
    installers = load().installers

    assert {item.name for item in installers} == {
        "python-setup.exe",
        "vc_redist.x64.exe",
    }
    assert all(re.fullmatch(r"[0-9a-f]{64}", item.sha256) for item in installers)


@pytest.mark.parametrize(
    ("days", "expected"),
    [
        (0, Age.FRESH),
        (74, Age.FRESH),
        (75, Age.WARN),
        (84, Age.WARN),
        (85, Age.EXPIRED),
    ],
)
def test_age_limits(days, expected):
    start = date(2027, 1, 1)

    assert age(start, start + timedelta(days=days), load()) is expected


@pytest.fixture
def tool_copy(tmp_path):
    copy = tmp_path / "winvm"
    (copy / "guest").mkdir(parents=True)
    shutil.copy(WINVM_DIR / "winvm.toml", copy)
    (copy / "guest" / "runner.ps1").write_bytes(b"one\ntwo\n")
    return copy


def test_fingerprint_ignores_line_endings(tool_copy):
    before = fingerprint(tool_copy)

    (tool_copy / "guest" / "runner.ps1").write_bytes(b"one\r\ntwo\r\n")

    assert fingerprint(tool_copy) == before


@pytest.mark.parametrize("name", ["winvm.toml", "guest/runner.ps1", "guest/new.bat"])
def test_fingerprint_changes_with_any_guest_input(tool_copy, name):
    before = fingerprint(tool_copy)

    with (tool_copy / name).open("ab") as changed:
        changed.write(b"#")

    assert fingerprint(tool_copy) != before


@pytest.mark.parametrize(
    "requirements",
    ["requirements-test.txt", "requirements-test-e2e.txt", "requirements-test-gui.txt"],
)
def test_guest_lock_holds_every_pin_of_the_test_requirements(requirements):
    missing = _pins(REPO / requirements) - _pins(
        WINVM_DIR / "guest" / "requirements.lock"
    )

    assert not missing, (
        f"regenerate scripts/winvm/guest/requirements.lock: {sorted(missing)}"
    )
