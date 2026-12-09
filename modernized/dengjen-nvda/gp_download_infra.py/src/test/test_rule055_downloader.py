"""RULE-055 (P1): BaseVoiceDownloader download/install/completion workflow."""

import os
import threading
from concurrent.futures import Future

import pytest
import support
from support import LOG, STATE


class Voice:
    key = "en_US-fake-medium"


@pytest.fixture
def make(di):
    events = []

    class Downloader(di.BaseVoiceDownloader):
        install_error = None

        def _download_work(self):
            return "RESULT"

        def _install(self, result):
            events.append(("install", result, os.path.isdir(self.download_dir)))
            if self.install_error is not None:
                raise self.install_error

        def _progress_title(self):
            return "TITLE"

        def _success_message(self):
            return "SUCCESS MSG"

        def _failure_message(self):
            return "FAILURE MSG"

    def build(install_error=None):
        def success():
            events.append(("success", os.path.exists(downloader.download_dir)))

        downloader = Downloader(Voice(), success)
        downloader.install_error = install_error
        downloader.progress_dialog = support._Dialog()
        return downloader

    build.events = events
    return build


def test_rule055_download_dir_is_created_under_downloads_by_voice_key(di, tmp_path):
    downloader = di.BaseVoiceDownloader(Voice(), None)
    expected = os.path.join(str(tmp_path / "voices"), ".downloads", "en_US-fake-medium")
    assert downloader.download_dir == expected
    assert os.path.isdir(expected)
    assert downloader.progress_dialog is None
    assert di.BaseVoiceDownloader(Voice(), None).download_dir == expected


def test_rule055_update_progress_marshals_through_call_after(make):
    downloader = make()
    dialog = downloader.progress_dialog
    downloader.update_progress(37)
    assert STATE.after_calls == [(dialog.Update, (37, "Downloaded: 37%"))]
    assert dialog.updates == [(37, "Downloaded: 37%")]


def test_rule055_success_installs_then_cleans_up_then_calls_back(make):
    downloader = make()
    STATE.message_box_result = 8  # wx.NO
    downloader.done_callback("RESULT")
    assert make.events == [("install", "RESULT", True), ("success", False)]
    assert not os.path.exists(downloader.download_dir)
    assert "progress_dialog" not in vars(downloader)


def test_rule055_success_reports_installing_progress_then_hides_dialog(make):
    downloader = make()
    dialog = downloader.progress_dialog
    downloader.done_callback("RESULT")
    assert dialog.updates == [(0, "Installing voice")]
    assert dialog.calls == ["Hide", "Destroy"]


def test_rule055_success_message_box_arguments(make):
    downloader = make()
    downloader.done_callback("RESULT")
    assert STATE.message_boxes == [
        (
            ("SUCCESS MSG", "Voice downloaded", 10 | 256),
            {"parent": "MAIN_FRAME"},
        )
    ]


def test_rule055_restart_is_scheduled_after_200ms_only_on_yes(make):
    downloader = make()
    STATE.message_box_result = 2  # wx.YES
    downloader.done_callback("RESULT")
    assert STATE.later_calls == [(200, sys_core().restart)]


def test_rule055_no_restart_when_user_declines(make):
    downloader = make()
    STATE.message_box_result = 8  # wx.NO
    downloader.done_callback("RESULT")
    assert STATE.later_calls == []


def test_rule055_future_exception_result_shows_failure_and_keeps_download_dir(make):
    downloader = make()
    marker = os.path.join(downloader.download_dir, "voice.onnx.part")
    open(marker, "wb").close()
    error = RuntimeError("network down")
    downloader.done_callback(error)
    assert make.events == []
    assert os.path.exists(marker)
    assert STATE.message_boxes == [
        (("FAILURE MSG", "Download failed"), {"style": 512, "parent": "MAIN_FRAME"})
    ]
    assert LOG.at("error") == [
        (
            "error",
            "Failed to download voice.\nException: network down",
            {"exc_info": error},
        )
    ]
    assert STATE.later_calls == []


def test_rule055_failure_hides_and_destroys_dialog_without_install_progress(make):
    downloader = make()
    dialog = downloader.progress_dialog
    downloader.done_callback(ValueError("x"))
    assert dialog.updates == []
    assert dialog.calls == ["Hide", "Destroy"]
    assert "progress_dialog" not in vars(downloader)


@pytest.mark.parametrize(
    "error",
    ["VoiceInstallError", OSError("disk full"), ValueError("bad"), KeyError("k")],
    ids=["voice-install-error", "os-error", "value-error", "key-error"],
)
def test_rule055_any_install_exception_is_a_failure_and_does_not_escape(
    di, make, error
):
    if error == "VoiceInstallError":
        error = di.VoiceInstallError("corrupt archive")
    downloader = make(install_error=error)
    marker = os.path.join(downloader.download_dir, "keep.me")
    open(marker, "wb").close()
    downloader.done_callback("RESULT")
    assert os.path.exists(marker)
    assert [e[0] for e in make.events] == ["install"]
    assert STATE.message_boxes[0][0][1] == "Download failed"
    assert len(STATE.message_boxes) == 1
    assert LOG.at("error")[0][2] == {"exc_info": error}
    assert LOG.at("error")[0][1] == f"Failed to download voice.\nException: {error}"
    assert STATE.later_calls == []


def test_rule055_wrapper_none_callback_never_reads_future(di):
    class Boom:
        def result(self):
            raise AssertionError("result must not be read")

    assert di.BaseVoiceDownloader._done_callback_wrapper(None, Boom()) is None


def test_rule055_wrapper_passes_future_result(di):
    future = Future()
    future.set_result("RESULT")
    seen = []
    di.BaseVoiceDownloader._done_callback_wrapper(seen.append, future)
    assert seen == ["RESULT"]


def test_rule055_wrapper_passes_future_exception_as_result(di):
    future = Future()
    error = OSError("boom")
    future.set_exception(error)
    seen = []
    di.BaseVoiceDownloader._done_callback_wrapper(seen.append, future)
    assert seen == [error]
    assert seen[0] is error


def test_rule055_download_shows_dialog_runs_work_and_completes(make):
    downloader = make()
    downloader.progress_dialog = None
    done = threading.Event()
    original = downloader.success_callback
    downloader.success_callback = lambda: (original(), done.set())
    STATE.message_box_result = 8
    downloader.download()
    assert done.wait(10)
    dialog = STATE.dialogs[-1]
    assert dialog.init_kwargs == {
        "title": "TITLE",
        "message": "Retrieving download information...",
        "parent": "MAIN_FRAME",
    }
    assert "CenterOnScreen" in dialog.calls
    assert [e[:2] for e in make.events] == [("install", "RESULT"), ("success", False)]


@pytest.mark.parametrize(
    "hook, args",
    [
        ("_download_work", ()),
        ("_install", ("result",)),
        ("_progress_title", ()),
        ("_success_message", ()),
        ("_failure_message", ()),
    ],
)
def test_rule055_abstract_hooks_raise_not_implemented(di, hook, args):
    downloader = di.BaseVoiceDownloader(Voice(), None)
    with pytest.raises(NotImplementedError):
        getattr(downloader, hook)(*args)


def test_rule055_voice_install_error_is_an_exception(di):
    assert issubclass(di.VoiceInstallError, Exception)


def sys_core():
    import sys

    return sys.modules["core"]
