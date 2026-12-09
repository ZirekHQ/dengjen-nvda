"""RULE-062 intended change: replacing an installed voice from a local archive asks first.

Runs against the new implementation only. These fail on the legacy module by design: it never
passes `confirm_replace` and has no silent-cancel path for ReplaceDeclinedError.
"""

import pytest
import support
from support import ICON_QUESTION, ID_OK, NO, STATE, YES, YES_NO

pytestmark = pytest.mark.intended_change


def run_install(new_impl, behavior, on_installed=None):
    STATE.install_behavior = behavior
    new_impl.install_voice_from_local_file(on_installed)
    dialog, callback = STATE.modal_calls[-1]
    dialog.fx_path = "/tmp/melo.tar.gz"
    callback(ID_OK)


def asking(answers):
    def behavior(filepath, voices_dir, confirm_replace=None):
        answers.append(confirm_replace("zh_CN-melo"))
        return "zh_CN-melo"

    return behavior


def test_rule062_install_passes_a_confirm_replace_callback(new_impl):
    run_install(new_impl, asking([]))
    filepath, voices_dir, kwargs = STATE.install_calls[0]
    assert (filepath, voices_dir) == ("/tmp/melo.tar.gz", support.VOICES_DIR)
    assert callable(kwargs["confirm_replace"])


def test_rule062_confirm_replace_asks_yes_no_question_and_yes_replaces(new_impl):
    answers = []
    STATE.box_results = [YES]
    run_install(new_impl, asking(answers))
    question = STATE.boxes[0]
    assert question.message == "Voice zh_CN-melo is already installed. Replace it?"
    assert question.style == YES_NO | ICON_QUESTION
    assert answers == [True]


def test_rule062_confirm_replace_no_declines(new_impl):
    answers = []
    STATE.box_results = [NO]
    run_install(new_impl, asking(answers))
    assert answers == [False]


def test_rule062_declined_replace_is_a_silent_cancel(new_impl):
    installed = []

    def decline(filepath, voices_dir, confirm_replace=None):
        raise support.ReplaceDeclinedError(
            "Voice zh_CN-melo is installed and was not replaced."
        )

    run_install(new_impl, decline, on_installed=installed.append)
    assert STATE.boxes == []
    assert installed == []
    assert support.LOG.at("error") == []


def test_rule062_other_install_failures_still_show_the_error_box(new_impl):
    def fail(filepath, voices_dir, confirm_replace=None):
        raise ValueError("bad archive")

    run_install(new_impl, fail)
    assert [b.caption for b in STATE.boxes] == ["Voice installation failed"]
