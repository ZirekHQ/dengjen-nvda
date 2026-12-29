"""Test suites of the add-on and the source archive the guest runs them from."""

import subprocess
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from scripts.winvm.manifest import WinvmError

DRIVER = Path("addon/synthDrivers/dengjen_neural_voices")
BUNDLES = "dengjen_neural_voices-*.nvda-addon"
BUILD_STEPS = (
    ("python3", "update_dengjen_tts.py", "fetch"),
    ("python3", "vendor_libs.py", "fetch"),
    (
        "uv",
        "run",
        "--no-project",
        "--with-requirements",
        "requirements-build.txt",
        "scons",
    ),
)
JOB_SCRIPT = r"""@echo off
mkdir C:\work\src
tar -xf \\host.lan\Data\src.zip -C C:\work\src || exit /b 90
cd /d C:\work\src || exit /b 91
copy /y \\host.lan\Data\args.txt C:\work\args.txt >nul || exit /b 92
C:\venv\Scripts\python.exe -m pytest @C:\work\args.txt
exit /b %ERRORLEVEL%
"""
SETUP_CODES = (90, 91, 92, 93)
PATH_OPTIONS = (
    "-c",
    "--basetemp",
    "--config-file",
    "--confcutdir",
    "--cov",
    "--cov-config",
    "--debug",
    "--deselect",
    "--ignore",
    "--ignore-glob",
    "--junit-xml",
    "--junitxml",
    "--log-file",
    "--rootdir",
)


@dataclass(frozen=True)
class Suite:
    targets: tuple[str, ...]
    timeout_s: int = 1500
    latency: bool = False


SUITES = {
    "unit": Suite(("tests/",)),
    "gui": Suite(("tests_gui/",)),
    "contract": Suite(("tests_contract/",), latency=True),
    "latency": Suite(
        ("tests_contract/test_synthesis_latency_contract.py",), latency=True
    ),
    "e2e": Suite(("tests_e2e/",)),
}


def pytest_args(suite: Suite, extra: Sequence[str]) -> str:
    """Return the text of pytest's argument file, which keeps arguments away from batch quoting."""
    targets = () if _selects_paths(suite, extra) else suite.targets
    return "".join(f"{argument}\n" for argument in (*targets, *extra))


def _selects_paths(suite: Suite, extra: Sequence[str]) -> bool:
    """Tell whether `extra` names a path in the suite that is not an option's value."""
    roots = tuple(f"{target.split('/')[0]}/" for target in suite.targets)
    return any(
        argument.removeprefix("./").startswith(roots) and previous not in PATH_OPTIONS
        for previous, argument in zip(("", *extra), extra)
    )


def build_bundle(repo: Path) -> Path:
    # scons treats a bundle as up to date after edits inside addon/, so a stale one would be tested.
    for stale in repo.glob(BUNDLES):
        stale.unlink()
    for step in BUILD_STEPS:
        _run(step, repo)
    bundles = list(repo.glob(BUNDLES))
    if len(bundles) != 1:
        raise WinvmError(f"the build made {len(bundles)} add-on bundles, expected one")
    return bundles[0]


def source_files(repo: Path, bundle: Path) -> list[Path]:
    """List the working tree with uncommitted files, plus the ignored files the tests need."""
    listed = _run(("git", "ls-files", "-co", "--exclude-standard", "-z"), repo).split(
        "\0"
    )
    tree = [repo / name for name in listed if name]
    built = [
        path for part in ("lib", "bin") for path in (repo / DRIVER / part).rglob("*")
    ]
    return sorted({path for path in (*tree, *built, bundle) if path.is_file()})


def write_archive(repo: Path, files: list[Path], dest: Path) -> None:
    with zipfile.ZipFile(
        dest, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False
    ) as archive:
        for path in files:
            archive.write(path, path.relative_to(repo))


def _run(argv: Sequence[str], cwd: Path) -> str:
    try:
        result = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, check=False
        )
    except OSError as error:
        raise WinvmError(f"cannot start {argv[0]}: {error}") from error
    if result.returncode:
        raise WinvmError(
            f"`{' '.join(argv)}` failed: {(result.stderr or result.stdout).strip()[-2000:]}"
        )
    return result.stdout
