import subprocess
import sys
import zipfile

import pytest

from scripts.winvm import suites
from scripts.winvm.manifest import WinvmError
from scripts.winvm.suites import (
    JOB_SCRIPT,
    SUITES,
    build_bundle,
    pytest_args,
    source_files,
    write_archive,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="winvm needs a Linux host"
)

DRIVER = "addon/synthDrivers/dengjen_neural_voices"


def _write(path, content=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    _write(root / ".gitignore", b"lib/\nbin/\n*.nvda-addon\n*.log\n")
    _write(root / "tests" / "kept.py")
    _write(root / "tests" / "with space é.py")
    _write(root / "tests" / "deleted.py")
    git = [
        "git",
        "-C",
        str(root),
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
    ]
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run(
        [*git, "-c", "commit.gpgsign=false", "commit", "-qm", "x"], check=True
    )
    (root / "tests" / "deleted.py").unlink()
    _write(root / "tests" / "probe.py")
    _write(root / "noise.log")
    _write(root / DRIVER / "lib" / "grpc.pyd")
    _write(root / DRIVER / "bin" / "server.exe")
    _write(root / "dengjen_neural_voices-1.0.0.nvda-addon", b"bundle")
    return root


def test_archive_holds_the_working_tree_and_the_built_files(repo, tmp_path):
    bundle = repo / "dengjen_neural_voices-1.0.0.nvda-addon"

    write_archive(repo, source_files(repo, bundle), tmp_path / "src.zip")

    with zipfile.ZipFile(tmp_path / "src.zip") as archive:
        assert sorted(archive.namelist()) == sorted(
            [
                ".gitignore",
                "tests/kept.py",
                "tests/with space é.py",
                "tests/probe.py",
                f"{DRIVER}/lib/grpc.pyd",
                f"{DRIVER}/bin/server.exe",
                "dengjen_neural_voices-1.0.0.nvda-addon",
            ]
        )
        assert archive.read("dengjen_neural_voices-1.0.0.nvda-addon") == b"bundle"


def test_source_files_outside_a_repository_is_an_expected_failure(tmp_path):
    with pytest.raises(WinvmError, match="git"):
        source_files(tmp_path, tmp_path / "bundle")


@pytest.fixture
def builder(monkeypatch):
    """Stand in for the build tools; `fails` names the step that breaks."""
    state = {
        "steps": [],
        "fails": None,
        "output": "dengjen_neural_voices-2.0.0.nvda-addon",
    }

    def run(argv, *, cwd, **_kwargs):
        step = next(
            name
            for name in ("update_dengjen_tts.py", "vendor_libs.py", "scons")
            if name in argv
        )
        state["steps"].append(step)
        if step == state["fails"]:
            return subprocess.CompletedProcess(argv, 1, "", f"{step} broke")
        if step == "scons" and state["output"]:
            _write(cwd / state["output"], b"new")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(suites.subprocess, "run", run)
    return state


def test_build_never_returns_an_older_bundle(repo, builder):
    assert build_bundle(repo).name == "dengjen_neural_voices-2.0.0.nvda-addon"
    assert [path.name for path in repo.glob("*.nvda-addon")] == [
        "dengjen_neural_voices-2.0.0.nvda-addon"
    ]


@pytest.mark.parametrize("step", ["update_dengjen_tts.py", "vendor_libs.py", "scons"])
def test_failed_build_step_stops_the_build(repo, builder, step):
    builder["fails"] = step

    with pytest.raises(WinvmError, match="broke"):
        build_bundle(repo)

    assert builder["steps"][-1] == step


def test_build_without_a_bundle_is_a_failure(repo, builder):
    builder["output"] = None

    with pytest.raises(WinvmError, match="bundle"):
        build_bundle(repo)


def test_pytest_arguments_travel_one_per_line():
    assert pytest_args(SUITES["e2e"], ["-k", "a or b"]) == "tests_e2e/\n-k\na or b\n"


@pytest.mark.parametrize(
    ("suite", "extra", "expected"),
    [
        ("e2e", ["tests_e2e/test_a.py"], ["tests_e2e/test_a.py"]),
        ("unit", ["-x", "tests/test_a.py::test_b"], ["-x", "tests/test_a.py::test_b"]),
        ("unit", ["tests_gui/test_a.py"], ["tests/", "tests_gui/test_a.py"]),
        ("unit", ["-k", "tests"], ["tests/", "-k", "tests"]),
        (
            "unit",
            ["--deselect", "tests/test_a.py::test_b"],
            ["tests/", "--deselect", "tests/test_a.py::test_b"],
        ),
        ("unit", ["-c", "tests/a.ini"], ["tests/", "-c", "tests/a.ini"]),
        ("gui", ["--cov", "tests_gui/"], ["tests_gui/", "--cov", "tests_gui/"]),
        (
            "unit",
            ["--cov-config", "tests/a.ini"],
            ["tests/", "--cov-config", "tests/a.ini"],
        ),
        ("unit", ["--debug", "tests/a.log"], ["tests/", "--debug", "tests/a.log"]),
        ("unit", ["--tb=short", "tests/test_a.py"], ["--tb=short", "tests/test_a.py"]),
        ("unit", ["--lf", "tests/test_a.py"], ["--lf", "tests/test_a.py"]),
        ("unit", ["./tests/test_a.py"], ["./tests/test_a.py"]),
    ],
    ids=[
        "file",
        "test",
        "other-suite",
        "keyword",
        "option-value",
        "short-option-value",
        "coverage-value",
        "coverage-config-value",
        "debug-value",
        "after-attached-value",
        "after-flag",
        "dot-prefix",
    ],
)
def test_a_path_inside_the_suite_replaces_the_whole_suite(suite, extra, expected):
    assert pytest_args(SUITES[suite], extra).splitlines() == expected


def test_job_separates_setup_failures_from_pytest_failures():
    setup, _, rest = JOB_SCRIPT.partition("-m pytest")

    assert setup.count("|| exit /b 9") == 3
    assert rest.endswith("\nexit /b %ERRORLEVEL%\n")


def test_suites_that_measure_latency_are_marked():
    assert {name for name, suite in SUITES.items() if suite.latency} == {
        "contract",
        "latency",
    }
