import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
IMPL_DIR = Path(
    os.environ.get("VOICE_DOWNLOAD_IMPL") or HERE.parents[1] / "main"
).resolve()

if not (IMPL_DIR / "voice_download.py").is_file():
    raise pytest.UsageError(f"no voice_download.py in {IMPL_DIR}")

sys.path.insert(0, str(HERE.parent))

import support

support.install_stubs()


@pytest.fixture
def vd(tmp_path):
    """A fresh load of the implementation with its own voices/data folders and cleared stub state."""
    support.STATE.reset()
    support.LOG.records.clear()
    support.CONFIG["hosting"].clear()
    return support.load(IMPL_DIR, tmp_path / "root")


@pytest.fixture
def serve(vd, monkeypatch):
    """Install a scripted fake HTTP client on download_infra and return it."""

    def install(*outcomes):
        fake = support.FakeRequest(*outcomes)
        monkeypatch.setattr(vd.infra, "request", fake)
        return fake

    return install


@pytest.fixture
def installed_calls(vd):
    """Collects success_callback invocations."""
    return []


@pytest.fixture
def new_downloader(vd, installed_calls):
    """Build a downloader of the given class for `voice`, with a fake progress dialog."""

    def build(cls, voice):
        downloader = cls(voice, lambda: installed_calls.append("success"))
        downloader.progress_dialog = support.Dialog()
        return downloader

    return build


@pytest.fixture
def make_voice(vd):
    """A PiperVoice whose catalog md5 matches `bodies` ({file_path: bytes})."""

    def build(
        key="en_US-lessac-medium", bodies=None, rt=False, name="lessac", code="en_US"
    ):
        bodies = (
            bodies
            if bodies is not None
            else {f"en/en_US/lessac/medium/{key}.onnx": b"ONNXDATA"}
        )
        mod = vd.mod
        files = [
            mod.PiperVoiceFile(p, len(b), support.md5_hex(b)) for p, b in bodies.items()
        ]
        language = mod.PiperVoiceLanguage(
            code, "en", "US", "English", "English", "United States"
        )
        return mod.PiperVoice(
            key,
            name,
            mod.PiperVoiceQualityLevel.Medium,
            1,
            {},
            language,
            files,
            has_rt_variant=rt,
        )

    return build
