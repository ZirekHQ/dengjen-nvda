"""
Tests for profile_dialog_logic.py: the wx-free decisions behind the app
profile dialogs. The dialogs themselves are covered by tests_gui/ on Windows.
"""

import json
import os
from pathlib import Path

import pytest

from tests.conftest import GLOBAL_PLUGIN_PKG_DIR, load_module_from_path

logic = load_module_from_path(
    "dengjen_tts_global_plugin._profile_dialog_logic_under_test",
    os.path.join(GLOBAL_PLUGIN_PKG_DIR, "profile_dialog_logic.py"),
    package="dengjen_tts_global_plugin",
)

AMY = "en_US-amy-low"
VALID = {"model_type": "kokoro", "name": "heart", "language": "en_US"}


def folder(root, name, voice_json=None):
    (root / name).mkdir(parents=True)
    if voice_json is not None:
        (root / name / "voice.json").write_text(voice_json, encoding="utf-8")
    return root / name


@pytest.mark.parametrize(
    ("typed", "expected"),
    [("Firefox", "firefox"), ("  NOTEPAD.exe \t", "notepad.exe"), ("  ", "")],
)
def test_normalize_app_name_strips_and_lowercases(typed, expected):
    assert logic.normalize_app_name(typed) == expected


@pytest.mark.parametrize(
    ("name", "reserved"),
    [("__x", True), ("__", True), ("_x", False), ("x__", False), ("", False)],
)
def test_reserved_names_start_with_two_underscores(name, reserved):
    assert logic.is_reserved_app_name(name) is reserved


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("50", 50),
        (" 50 ", 50),
        ("0", 0),
        ("100", 100),
        ("-10", 0),
        ("150", 100),
        ("", None),
        ("   ", None),
        ("abc", None),
        ("5.5", None),
    ],
)
def test_parse_percent_limits_to_0_100_or_none(text, expected):
    assert logic.parse_percent(text) == expected


@pytest.mark.parametrize(
    ("text", "valid"),
    [
        ("50", True),
        (" 50 ", True),
        ("150", True),
        ("", True),
        ("   ", True),
        ("abc", False),
        ("5.5", False),
        ("50%", False),
    ],
)
def test_a_percent_field_is_empty_or_a_whole_number(text, valid):
    assert logic.is_percent_text(text) is valid


@pytest.mark.parametrize(
    ("value", "expected"), [(None, ""), (0, "0"), (65, "65"), ("x", "x")]
)
def test_field_text_blanks_none_only(value, expected):
    assert logic.field_text(value) == expected


def test_voice_choices_start_with_the_empty_choice():
    assert logic.voice_choices([AMY], "") == ["", AMY]


def test_voice_choices_keep_an_unlisted_saved_voice_at_the_end():
    assert logic.voice_choices([AMY], "gone") == ["", AMY, "gone"]


def test_voice_choices_do_not_repeat_a_listed_saved_voice():
    assert logic.voice_choices([AMY], AMY) == ["", AMY]


def test_settings_to_carry_over_keeps_only_set_variant_and_speaker():
    profile = {"voice": AMY, "rate": 40, "variant": "fast", "speaker": ""}
    assert logic.settings_to_carry_over(profile) == {"variant": "fast"}


def test_settings_to_carry_over_of_an_empty_profile_is_empty():
    assert logic.settings_to_carry_over({}) == {}


class TestInstalledVoiceIds:
    def scan(self, *roots):
        return logic.installed_voice_ids([str(root) for root in roots])

    def test_missing_roots_give_nothing(self, tmp_path):
        assert self.scan(tmp_path / "piper", tmp_path / "kokoro") == []

    def test_roots_are_merged_and_sorted(self, tmp_path):
        piper, kokoro = tmp_path / "piper", tmp_path / "kokoro"
        folder(piper, AMY)
        folder(piper, "de_DE-karl-low")
        folder(kokoro, "af_heart", json.dumps(VALID))
        assert self.scan(piper, kokoro) == ["af_heart", "de_DE-karl-low", AMY]

    def test_rt_marker_is_removed_and_duplicates_merge(self, tmp_path):
        folder(tmp_path, AMY)
        folder(tmp_path, "en_US-amy+RT-low")
        assert self.scan(tmp_path) == [AMY]

    def test_files_are_not_voices(self, tmp_path):
        folder(tmp_path, AMY)
        (tmp_path / "en_US-file-low").write_text("x", encoding="utf-8")
        assert self.scan(tmp_path) == [AMY]

    @pytest.mark.parametrize(
        "name",
        [".downloads", "random", "one-two", "a-b-c-d", "en_US-half-low.importing"],
    )
    def test_folders_the_driver_would_not_load_are_skipped(self, tmp_path, name):
        folder(tmp_path, name)
        folder(tmp_path, AMY)
        assert self.scan(tmp_path) == [AMY]

    def test_staging_folder_with_a_valid_sidecar_is_skipped(self, tmp_path):
        folder(tmp_path, "af_heart.importing", json.dumps(VALID))
        assert self.scan(tmp_path) == []

    @pytest.mark.parametrize(
        "voice_json",
        [
            "not json",
            "[]",
            json.dumps({"model_type": "kokoro", "name": "heart"}),
            json.dumps({**VALID, "name": 5}),
            json.dumps({**VALID, "extra": "field"}),
        ],
    )
    def test_invalid_sidecar_without_a_three_part_name_is_skipped(
        self, tmp_path, voice_json
    ):
        folder(tmp_path, "broken", voice_json)
        folder(tmp_path, AMY)
        assert self.scan(tmp_path) == [AMY]

    @pytest.mark.parametrize("voice_json", [None, "not json"])
    def test_three_part_folder_is_listed_and_nothing_is_written(
        self, tmp_path, voice_json
    ):
        voice = folder(tmp_path, "en_US-amy+RT-low", voice_json)
        before = sorted(path.name for path in voice.iterdir())
        assert self.scan(tmp_path) == [AMY]
        assert sorted(path.name for path in voice.iterdir()) == before
        sidecar = voice / "voice.json"
        assert (voice_json is None) != sidecar.exists()

    def test_valid_sidecar_is_listed_and_left_unchanged(self, tmp_path):
        folder(tmp_path, "af_heart", json.dumps(VALID))
        before = (tmp_path / "af_heart" / "voice.json").read_bytes()
        assert self.scan(tmp_path) == ["af_heart"]
        assert (tmp_path / "af_heart" / "voice.json").read_bytes() == before

    def test_unreadable_voice_folder_stays_listed_and_is_logged(
        self, tmp_path, monkeypatch
    ):
        folder(tmp_path, AMY)
        logged = []
        monkeypatch.setattr(logic.log, "exception", logged.append)
        exists = Path.exists

        def denied(path, *args, **kwargs):
            if path.name == "voice.json":
                raise PermissionError("access is denied")
            return exists(path, *args, **kwargs)

        monkeypatch.setattr(Path, "exists", denied)
        assert self.scan(tmp_path) == [AMY]
        assert len(logged) == 1
