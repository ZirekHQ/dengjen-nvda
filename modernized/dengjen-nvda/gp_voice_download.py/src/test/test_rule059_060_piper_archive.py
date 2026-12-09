"""RULE-059 (voice key), RULE-060 (local Piper archive), SEC-010 (archive limits)."""

import json
import tarfile

import pytest
from support import jb, make_tar, tree

CONFIG_FIELDS = {
    "language": {"code": "de-DE"},
    "dataset": "my-set",
    "audio": {"quality": "x-low"},
}


@pytest.fixture
def archive(vd):
    def build(name, members):
        folder = vd.root / "incoming"
        folder.mkdir(parents=True, exist_ok=True)
        return make_tar(folder / name, members)

    return build


@pytest.fixture
def install(vd, archive):
    def run(name, members, voices_dir=None, **kwargs):
        path = archive(name, members)
        return vd.mod.install_voice_from_tar_archive(
            path, voices_dir or vd.voices, **kwargs
        )

    return run


def piper(stem="en_US-lessac-medium", extra=()):
    return [(f"{stem}.onnx", b"ONNX"), (f"{stem}.onnx.json", jb({"x": 1})), *extra]


def read_sidecar(directory):
    return json.loads((directory / "voice.json").read_text())


def test_rule059_key_from_single_onnx_filename_and_install_layout(vd, install):
    members = piper(extra=[("MODEL_CARD", b"card"), ("README.md", b"readme")])
    assert install("whatever.tar.gz", members) == "en_US-lessac-medium"
    voice_dir = vd.voices / "en_US-lessac-medium"
    assert tree(voice_dir) == [
        "MODEL_CARD",
        "en_US-lessac-medium.onnx",
        "en_US-lessac-medium.onnx.json",
        "voice.json",
    ]
    assert (voice_dir / "en_US-lessac-medium.onnx").read_bytes() == b"ONNX"
    assert read_sidecar(voice_dir) == {
        "model_type": "piper",
        "name": "lessac",
        "language": "en_US",
        "description": "",
    }


def test_rule059_language_is_normalized_and_dash_quality_gets_underscore(vd, install):
    assert install("a.tar.gz", piper("en-us-amy-x-low")) == "en_US-amy-x_low"


def test_rule059_quality_keeps_its_case(vd, install):
    assert install("a.tar.gz", piper("en_US-amy-High")) == "en_US-amy-High"


def test_rule059_pattern_is_not_anchored_at_the_end(vd, install):
    assert (
        install("a.tar.gz", piper("en_US-lessac-medium-extra")) == "en_US-lessac-medium"
    )


def test_rule059_plus_rt_name_is_kept_in_key_and_stripped_in_sidecar(vd, install):
    assert install("a.tar.gz", piper("en_US-fake+RT-medium")) == "en_US-fake+RT-medium"
    assert read_sidecar(vd.voices / "en_US-fake+RT-medium")["name"] == "fake"


def test_rule059_two_onnx_files_take_the_key_from_the_tar_gz_name(vd, install):
    members = [
        ("a.onnx", b"1"),
        ("b.onnx", b"2"),
        ("cfg.json", jb({})),
    ]
    assert install("en_US-lessac-medium.tar.gz", members) == "en_US-lessac-medium"
    assert tree(vd.voices / "en_US-lessac-medium") == [
        "a.onnx",
        "b.onnx",
        "cfg.json",
        "voice.json",
    ]


def test_rule059_config_supplies_key_when_filename_does_not_match(vd, install):
    members = [("cfg.json", jb(CONFIG_FIELDS)), ("model.onnx", b"ONNX")]
    assert install("x.tar.gz", members) == "de_DE-my_set-x_low"
    assert read_sidecar(vd.voices / "de_DE-my_set-x_low") == {
        "model_type": "piper",
        "name": "my_set",
        "language": "de_DE",
        "description": "",
    }


def test_rule059_config_coerces_dataset_and_quality_to_text(vd, install):
    cfg = {"language": {"code": "en_US"}, "dataset": 7, "audio": {"quality": "high"}}
    assert (
        install("x.tar.gz", [("c.json", jb(cfg)), ("m.onnx", b"1")]) == "en_US-7-high"
    )


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"language": {"code": "en_US"}, "dataset": "d"},
        {"language": "en_US", "dataset": "d", "audio": {}},
        [],
    ],
)
def test_rule059_config_missing_fields_raises_with_advice(vd, install, config):
    with pytest.raises(ValueError, match="Voice config is missing required fields"):
        install("x.tar.gz", [("c.json", jb(config)), ("m.onnx", b"1")])
    assert tree(vd.voices) == []


def test_rule060_missing_onnx_or_config_raises(vd, install):
    with pytest.raises(FileNotFoundError, match="Required files not found in archive"):
        install("en_US-a-low.tar.gz", [("en_US-a-low.onnx.json", jb({}))])
    with pytest.raises(FileNotFoundError, match="Required files not found in archive"):
        install("en_US-a-low.tar.gz", [("en_US-a-low.onnx", b"1")])
    assert tree(vd.voices) == []


def test_rule060_bundled_voice_json_is_overwritten_by_the_canonical_sidecar(
    vd, install
):
    members = piper(extra=[("voice.json", jb({"name": "Hijack", "language": "xx"}))])
    install("a.tar.gz", members)
    assert read_sidecar(vd.voices / "en_US-lessac-medium") == {
        "model_type": "piper",
        "name": "lessac",
        "language": "en_US",
        "description": "",
    }


def test_rule060_creates_missing_voices_folder(vd, install):
    target = vd.root / "fresh" / "voices"
    assert install("a.tar.gz", piper(), voices_dir=target) == "en_US-lessac-medium"
    assert (target / "en_US-lessac-medium" / "en_US-lessac-medium.onnx").is_file()


def test_rule060_reinstall_overwrites_files_in_place(vd, install):
    install("a.tar.gz", piper())
    members = [
        ("en_US-lessac-medium.onnx", b"NEW"),
        ("en_US-lessac-medium.onnx.json", jb({})),
    ]
    install("a.tar.gz", members)
    assert (
        vd.voices / "en_US-lessac-medium" / "en_US-lessac-medium.onnx"
    ).read_bytes() == b"NEW"


def test_rule060_key_resolving_outside_voices_is_rejected_before_any_write(vd, install):
    cfg = {
        "language": {"code": "en_US"},
        "dataset": "d",
        "audio": {"quality": "x/../.."},
    }
    with pytest.raises(
        ValueError, match="Voice key resolves outside the voices directory"
    ):
        install("a.tar.gz", [("c.json", jb(cfg)), ("model.onnx", b"1")])
    assert tree(vd.root) == ["data", "incoming", "incoming/a.tar.gz", "voices"]


def escape_members():
    return [
        ("en_US-evil-low.onnx", b"1"),
        ("en_US-evil-low.onnx.json", jb({})),
        ("../escape.onnx", b"EVIL"),
    ]


def test_rule060_data_filter_blocks_members_that_escape_the_voice_folder(vd, install):
    with pytest.raises((tarfile.FilterError, ValueError)):
        install("en_US-evil-low.tar.gz", escape_members())
    assert not (vd.voices / "escape.onnx").exists()
    assert not (vd.root / "escape.onnx").exists()


@pytest.mark.intended_change
def test_rule060_tgz_name_installs_under_the_same_key_as_tar_gz(vd, install):
    members = [("a.onnx", b"1"), ("b.onnx", b"2"), ("cfg.json", jb({}))]
    first = install("en_US-lessac-medium.tar.gz", members)
    second = install("en_US-lessac-medium.tgz", members, voices_dir=vd.root / "voices2")
    assert first == second == "en_US-lessac-medium"


@pytest.mark.intended_change
def test_rule060_archive_with_nested_files_is_rejected(vd, install):
    members = [
        ("sub/en_US-nest-low.onnx", b"1"),
        ("sub/en_US-nest-low.onnx.json", jb({})),
    ]
    with pytest.raises(FileNotFoundError):
        install("en_US-nest-low.tar.gz", members)
    assert tree(vd.voices) == []


@pytest.mark.intended_change
def test_rule060_target_that_is_the_voices_root_is_rejected(vd, install):
    cfg = {"language": {"code": "en_US"}, "dataset": "d", "audio": {"quality": "x/.."}}
    with pytest.raises(ValueError):
        install("a.tar.gz", [("c.json", jb(cfg)), ("model.onnx", b"1")])
    assert tree(vd.voices) == []


@pytest.mark.intended_change
def test_rule060_failed_install_leaves_nothing_behind(vd, install):
    with pytest.raises(ValueError):
        install("en_US-evil-low.tar.gz", escape_members())
    assert tree(vd.voices) == []


@pytest.mark.intended_change
def test_sec010_archive_over_member_count_limit_is_rejected(vd, install, monkeypatch):
    monkeypatch.setattr(vd.mod, "MAX_ARCHIVE_MEMBERS", 4)
    extras = [(f"junk{i}.txt", b"x") for i in range(10)]
    with pytest.raises(ValueError):
        install("en_US-lessac-medium.tar.gz", piper(extra=extras))
    assert tree(vd.voices) == []


@pytest.mark.intended_change
def test_sec010_archive_at_member_count_limit_is_accepted(vd, install, monkeypatch):
    monkeypatch.setattr(vd.mod, "MAX_ARCHIVE_MEMBERS", 2)
    assert install("a.tar.gz", piper()) == "en_US-lessac-medium"


@pytest.mark.intended_change
def test_sec010_archive_over_total_size_limit_is_rejected(vd, install, monkeypatch):
    monkeypatch.setattr(vd.mod, "MAX_ARCHIVE_TOTAL_BYTES", 100)
    members = [
        ("en_US-lessac-medium.onnx", b"A" * 90),
        ("en_US-lessac-medium.onnx.json", b"B" * 20),
    ]
    with pytest.raises(ValueError):
        install("a.tar.gz", members)
    assert tree(vd.voices) == []


@pytest.mark.intended_change
def test_sec010_archive_at_total_size_limit_is_accepted(vd, install, monkeypatch):
    monkeypatch.setattr(vd.mod, "MAX_ARCHIVE_TOTAL_BYTES", 100)
    members = [
        ("en_US-lessac-medium.onnx", b"A" * 90),
        ("en_US-lessac-medium.onnx.json", b"B" * 10),
    ]
    assert install("a.tar.gz", members) == "en_US-lessac-medium"
