"""Voice list without a Dengjen synth: behaviour shared by both implementations (RULE-039)."""

import json
from pathlib import Path

import pytest
from support import voices


def make(root, *names):
    for name in names:
        (root / name).mkdir(parents=True)


def sidecar(root, name, data):
    make(root, name)
    (root / name / "voice.json").write_text(json.dumps(data), encoding="utf-8")


def test_rule039_missing_voice_roots_give_only_the_empty_choice(env):
    assert voices(env.edit_dialog()) == [""]


def test_rule039_one_missing_root_is_fine(env):
    make(env.piper_dir, "en_US-amy-low")
    assert voices(env.edit_dialog()) == ["", "en_US-amy-low"]


def test_rule039_both_roots_are_listed_sorted(env):
    make(env.piper_dir, "en_US-amy-low")
    sidecar(
        env.kokoro_dir,
        "af_heart",
        {"model_type": "kokoro", "name": "heart", "language": "en_US"},
    )
    make(env.piper_dir, "de_DE-karl-low")
    assert voices(env.edit_dialog()) == [
        "",
        "af_heart",
        "de_DE-karl-low",
        "en_US-amy-low",
    ]


def test_rule039_rt_marker_is_removed_and_duplicates_merge(env):
    make(env.piper_dir, "en_US-amy-low", "en_US-amy+RT-low", "en_US-lessac+RT-medium")
    make(env.kokoro_dir, "en_US-amy-low")
    assert voices(env.edit_dialog()) == ["", "en_US-amy-low", "en_US-lessac-medium"]


def test_rule039_unreadable_voice_folder_stays_listed(env, monkeypatch):
    make(env.piper_dir, "en_US-amy-low")
    exists = Path.exists

    def denied(path, *args, **kwargs):
        if path.name == "voice.json":
            raise PermissionError("access is denied")
        return exists(path, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", denied)
    assert voices(env.edit_dialog()) == ["", "en_US-amy-low"]


def test_rule039_files_are_not_voices(env):
    make(env.piper_dir, "en_US-amy-low")
    (env.piper_dir / "en_US-file-low").write_text("x", encoding="utf-8")
    assert voices(env.edit_dialog()) == ["", "en_US-amy-low"]


def test_rule039_piper_plus_root_is_not_scanned(env):
    make(env.piper_dir.parent / "piper-plus", "ja_JP-test-medium")
    assert voices(env.edit_dialog()) == [""]


def test_rule039_valid_sidecar_is_listed_and_left_unchanged(env):
    data = {
        "model_type": "kokoro",
        "name": "heart",
        "language": "en_US",
        "description": "test voice",
    }
    sidecar(env.kokoro_dir, "af_heart", data)
    before = (env.kokoro_dir / "af_heart/voice.json").read_bytes()
    assert voices(env.edit_dialog()) == ["", "af_heart"]
    assert (env.kokoro_dir / "af_heart/voice.json").read_bytes() == before


@pytest.mark.parametrize("voice_json", [None, "not json"])
def test_rule039_fallback_lists_a_three_part_folder_and_writes_nothing(env, voice_json):
    make(env.piper_dir, "en_US-amy+RT-low")
    voice_file = env.piper_dir / "en_US-amy+RT-low/voice.json"
    if voice_json is not None:
        voice_file.write_text(voice_json, encoding="utf-8")
    before = voice_file.read_bytes() if voice_json is not None else None
    assert voices(env.edit_dialog()) == ["", "en_US-amy-low"]
    assert (voice_file.read_bytes() if voice_file.exists() else None) == before
