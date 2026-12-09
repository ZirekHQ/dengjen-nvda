import pytest
import support

SUCCESS = (
    "Successfully downloaded the Kokoro multilingual voice.\n"
    "To use this voice, you need to restart NVDA.\n"
    "Do you want to restart NVDA now?"
)
FAILURE = (
    "Cannot download the Kokoro voice.\nPlease check your connection and try again."
)


@pytest.fixture
def synchronous(kk, monkeypatch):
    monkeypatch.setattr(kk.infra, "THREAD_POOL_EXECUTOR", support.ImmediateExecutor())
    return kk


def test_rule055_new_downloader_uses_a_stable_download_folder(kk):
    callback = object()
    downloader = kk.mod.KokoroVoiceDownloader(callback)
    assert downloader.voice.key == "kokoro-multilingual"
    assert downloader.success_callback is callback
    assert downloader.progress_dialog is None
    assert support.tree(kk.voices) == [".downloads", ".downloads/kokoro-multilingual"]


def test_rule055_titles_and_messages(kk):
    downloader = kk.mod.KokoroVoiceDownloader(lambda: None)
    assert downloader._progress_title() == "Downloading Kokoro multilingual voice"
    assert downloader._success_message() == SUCCESS
    assert downloader._failure_message() == FAILURE


def test_rule055_catalog_install_runs_to_an_installed_voice(synchronous, serve_all):
    kk = synchronous
    serve_all(kk)
    done = []
    assert kk.mod.KokoroCatalog().install(lambda: done.append(True)) is None

    (dialog,) = support.UI.dialogs
    assert dialog.init_kwargs == {
        "title": "Downloading Kokoro multilingual voice",
        "message": "Retrieving download information...",
        "parent": "MAIN_FRAME",
    }
    assert dialog.updates[-1] == (0, "Installing voice")
    assert done == [True]
    assert kk.mod.KokoroCatalog().is_installed() is True
    assert (kk.install_dir / "model.onnx").read_bytes() == b"body of onnx/model.onnx"
    assert not (kk.voices / ".downloads" / "kokoro-multilingual").exists()
    assert support.UI.message_boxes == [
        ((SUCCESS, "Voice downloaded", 10 | 256), {"parent": "MAIN_FRAME"})
    ]
    assert support.UI.later_calls == []


def test_rule055_failed_download_keeps_files_and_installs_nothing(
    synchronous, serve_all
):
    kk = synchronous
    serve_all(kk, {"tokenizer.json": b"tampered"})
    done = []
    kk.mod.KokoroCatalog().install(lambda: done.append(True))

    assert done == []
    assert not kk.kokoro_dir.exists()
    assert (kk.voices / ".downloads" / "kokoro-multilingual" / "model.onnx").is_file()
    assert support.UI.message_boxes == [
        ((FAILURE, "Download failed"), {"style": 512, "parent": "MAIN_FRAME"})
    ]


def test_rule055_failed_install_reports_failure_and_keeps_downloads(
    synchronous, serve_all, monkeypatch
):
    kk = synchronous
    serve_all(kk)

    def disk_full(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("shutil.copy", disk_full)
    done = []
    kk.mod.KokoroCatalog().install(lambda: done.append(True))

    assert done == []
    assert kk.mod.KokoroCatalog().is_installed() is False
    assert (kk.voices / ".downloads" / "kokoro-multilingual" / "model.onnx").is_file()
    assert support.UI.message_boxes[0][0] == (FAILURE, "Download failed")
    assert isinstance(
        support.LOG.at("error")[-1][2]["exc_info"], kk.mod.VoiceInstallError
    )
