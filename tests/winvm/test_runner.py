import subprocess
import sys
import time

import pytest

from scripts.winvm.manifest import WINVM_DIR

pytestmark = pytest.mark.skipif(
    sys.platform != "win32", reason="the runner is a Windows PowerShell script"
)

RUNNER = WINVM_DIR / "guest" / "runner.ps1"
GUEST_SHARE = r"\\host.lan\Data"
GUEST_WORK = r"C:\work"
WAIT_S = 30


@pytest.fixture
def share(tmp_path):
    """Run the real runner script against a local directory instead of the host's share."""
    share, work = tmp_path / "the share", tmp_path / "the work"
    share.mkdir()
    text = RUNNER.read_text(encoding="utf-8")
    assert GUEST_SHARE in text
    assert GUEST_WORK in text
    script = tmp_path / "runner.ps1"
    script.write_text(
        text.replace(GUEST_WORK, str(work)).replace(GUEST_SHARE, str(share)),
        encoding="utf-8",
    )
    argv = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    with subprocess.Popen([*argv, "-File", str(script)]) as runner:
        try:
            yield share
        finally:
            runner.kill()


def _submit(share, job_id):
    pending = share / "job.id.tmp"
    pending.write_text(job_id)
    pending.replace(share / "job.id")


def _await(path):
    deadline = time.monotonic() + WAIT_S
    while not path.exists():
        assert time.monotonic() < deadline, f"the runner never wrote {path.name}"
        time.sleep(0.2)


def _run(share, job_id):
    _submit(share, job_id)
    result = share / f"exit.{job_id}"
    _await(result)
    log = (share / f"job.{job_id}.log").read_text(encoding="utf-8", errors="replace")
    return int(result.read_text()), log


def test_runner_reports_the_code_and_the_output_of_a_job(share):
    (share / "job.cmd").write_text("@echo hello\n@exit /b 7\n")

    code, log = _run(share, "first")

    assert code == 7
    assert "hello" in log


def test_runner_reports_its_own_failure_and_takes_the_next_job(share):
    code, log = _run(share, "broken")

    assert code == 93
    assert "job.cmd" in log

    (share / "job.cmd").write_text("@exit /b 0\n")
    assert _run(share, "next")[0] == 0


def test_runner_reports_a_result_later_without_a_second_run(share):
    (share / "job.cmd").write_text("@echo ran>>runs.txt\n@exit /b 7\n")
    obstacle = share / "exit.late.tmp"
    obstacle.mkdir()

    _submit(share, "late")
    _await(share / "job.late.log")
    time.sleep(3)
    assert not (share / "exit.late").exists()
    obstacle.rmdir()
    _await(share / "exit.late")

    assert int((share / "exit.late").read_text()) == 7
    runs = share.parent / "the work" / "runs.txt"
    assert runs.read_text().split() == ["ran"]
