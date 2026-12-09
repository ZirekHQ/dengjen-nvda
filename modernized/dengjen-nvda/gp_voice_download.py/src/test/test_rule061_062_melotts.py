"""RULE-061 (MeloTTS archive acceptance), RULE-062 (MeloTTS install and replacement)."""

import inspect
import json
import tarfile

import pytest
from support import jb, make_tar, tree

MANIFEST = {
    "model_type": "melotts",
    "model_path": "model.onnx",
    "phonemizer": {"type": "espeak", "voice": "en-us"},
}


def manifest(**changes):
    data = {**MANIFEST, **changes}
    return {k: v for k, v in data.items() if v is not None}


def melo(config=None, extra=()):
    return [("config.json", jb(config or manifest())), ("model.onnx", b"MODEL"), *extra]


@pytest.fixture
def install(vd):
    def run(name, members, voices_dir=None, **kwargs):
        folder = vd.root / "incoming"
        folder.mkdir(parents=True, exist_ok=True)
        path = make_tar(folder / name, members)
        return vd.mod.install_voice_from_tar_archive(
            path, voices_dir or vd.voices, **kwargs
        )

    return run


def approve_replacement(vd):
    """Install kwargs that approve a replacement. Empty when the implementation has no confirm_replace (legacy never asks)."""
    params = inspect.signature(vd.mod.install_voice_from_tar_archive).parameters
    return (
        {"confirm_replace": lambda voice_key: True}
        if "confirm_replace" in params
        else {}
    )


def sidecar(directory):
    return json.loads((directory / "voice.json").read_text())


def test_rule061_accepted_archive_installs_under_melotts_stem_key(vd, install):
    assert install("my voice.v1.tar.gz", melo()) == "melotts-my_voice_v1"
    voice_dir = vd.voices / "melotts-my_voice_v1"
    assert tree(voice_dir) == ["config.json", "model.onnx", "voice.json"]
    assert sidecar(voice_dir) == {
        "model_type": "melotts",
        "name": "my voice.v1",
        "language": "en_US",
        "description": "",
    }


def test_rule061_tgz_stem_is_stripped_too(vd, install):
    assert install("Ana-Maria.tgz", melo()) == "melotts-Ana_Maria"


def test_rule061_non_ascii_name_characters_become_underscores(vd, install):
    assert install("voz\u00e9-1.tar.gz", melo()) == "melotts-voz_1"


def test_rule061_sidecar_language_name_and_description_win(vd, install):
    side = {"language": "fr_FR", "name": "Marie", "description": "Une voix"}
    install("m.tar.gz", melo(extra=[("voice.json", jb(side))]))
    assert sidecar(vd.voices / "melotts-m") == {
        "model_type": "melotts",
        "name": "Marie",
        "language": "fr_FR",
        "description": "Une voix",
    }


def test_rule061_sidecar_without_language_falls_back_to_espeak_voice(vd, install):
    install("m.tar.gz", melo(extra=[("voice.json", jb({"name": "N"}))]))
    assert sidecar(vd.voices / "melotts-m")["language"] == "en_US"
    assert sidecar(vd.voices / "melotts-m")["name"] == "N"


def test_rule061_unreadable_or_non_object_sidecar_is_ignored(vd, install):
    install("a.tar.gz", melo(extra=[("voice.json", b"{not json")]))
    install("b.tar.gz", melo(extra=[("voice.json", jb(["x"]))]))
    assert sidecar(vd.voices / "melotts-a")["language"] == "en_US"
    assert sidecar(vd.voices / "melotts-b")["name"] == "b"


def test_rule061_language_cannot_be_determined_raises(vd, install):
    cfg = manifest(phonemizer={"type": "other", "voice": "en"})
    with pytest.raises(
        ValueError, match="Cannot determine this MeloTTS voice's language"
    ):
        install("m.tar.gz", melo(cfg))
    assert tree(vd.voices) == []


def test_rule061_espeak_without_voice_raises(vd, install):
    with pytest.raises(ValueError, match="Cannot determine"):
        install("m.tar.gz", melo(manifest(phonemizer={"type": "espeak"})))


def test_rule061_pinyin_phonemizer_is_refused_even_with_a_sidecar_language(vd, install):
    cfg = manifest(phonemizer={"type": "pinyin"})
    members = melo(cfg, extra=[("voice.json", jb({"language": "zh_CN"}))])
    with pytest.raises(ValueError, match="needs the pinyin phonemizer"):
        install("m.tar.gz", members)
    assert tree(vd.voices) == []


@pytest.mark.parametrize("value", [None, "", "   ", 7, ["model.onnx"]])
def test_rule061_model_path_must_be_a_non_blank_string(vd, install, value):
    cfg = manifest(model_path=value)
    with pytest.raises(ValueError, match="needs a `model_path`"):
        install("m.tar.gz", melo(cfg))


@pytest.mark.parametrize(
    "path",
    [
        "/model.onnx",
        "../model.onnx",
        "a/../../model.onnx",
        "C:\\model.onnx",
        "C:model.onnx",
        "a\\..\\model.onnx",
    ],
)
def test_rule061_model_path_must_stay_inside_the_archive(vd, install, path):
    with pytest.raises(ValueError, match="must stay inside the archive"):
        install("m.tar.gz", melo(manifest(model_path=path)))
    assert tree(vd.voices) == []


def test_rule061_model_path_missing_from_archive_raises(vd, install):
    with pytest.raises(ValueError, match="missing `other.onnx`"):
        install("m.tar.gz", melo(manifest(model_path="other.onnx")))


def test_rule061_model_path_that_is_a_directory_counts_as_missing(vd, install):
    members = [
        ("config.json", jb(manifest(model_path="model.onnx"))),
        ("dir", "model.onnx"),
    ]
    with pytest.raises(ValueError, match="missing `model.onnx`"):
        install("m.tar.gz", members)


def test_rule061_dot_slash_prefix_in_archive_and_model_path_is_ignored(vd, install):
    members = [
        ("./config.json", jb(manifest(model_path="./sub/model.onnx"))),
        ("./sub/model.onnx", b"M"),
    ]
    assert install("m.tar.gz", members) == "melotts-m"
    assert tree(vd.voices / "melotts-m") == [
        "config.json",
        "sub",
        "sub/model.onnx",
        "voice.json",
    ]


def test_rule061_config_json_is_preferred_among_root_manifests(vd, install):
    other = manifest(model_path="nope.onnx")
    install("m.tar.gz", melo(extra=[("other.json", jb(other))]))
    assert (vd.voices / "melotts-m" / "other.json").is_file()


def test_rule061_single_root_json_is_the_manifest_even_if_not_called_config(
    vd, install
):
    members = [("melo.json", jb(manifest())), ("model.onnx", b"M")]
    assert install("m.tar.gz", members) == "melotts-m"


def test_rule061_voice_json_is_not_a_manifest_candidate(vd, install):
    members = [
        ("melo.json", jb(manifest())),
        ("voice.json", jb({"model_type": "melotts", "model_path": "zzz"})),
        ("model.onnx", b"M"),
    ]
    assert install("m.tar.gz", members) == "melotts-m"


def test_rule061_two_root_jsons_without_config_json_is_not_treated_as_melotts(
    vd, install
):
    members = [
        ("a.json", jb(manifest())),
        ("b.json", jb(manifest())),
        ("model.onnx", b"M"),
    ]
    with pytest.raises(ValueError):
        install("m.tar.gz", members)
    assert not [p for p in tree(vd.voices) if p.startswith("melotts-")]


def test_rule061_nested_melotts_manifest_is_rejected_with_advice(vd, install):
    members = [("voice/config.json", jb(manifest())), ("voice/model.onnx", b"M")]
    with pytest.raises(ValueError, match="members must sit at the archive root"):
        install("m.tar.gz", members)
    assert tree(vd.voices) == []


def test_rule061_nested_manifest_is_ignored_when_a_root_manifest_exists(vd, install):
    members = melo(extra=[("old/config.json", jb(manifest()))])
    assert install("m.tar.gz", members) == "melotts-m"
    assert (vd.voices / "melotts-m" / "old" / "config.json").is_file()


def test_rule061_nested_json_that_is_not_melotts_is_not_rejected(vd, install):
    members = [
        ("sub/x.json", jb({"model_type": "other"})),
        ("en_US-a-low.onnx", b"1"),
        ("en_US-a-low.onnx.json", b"{}"),
    ]
    assert install("m.tar.gz", members) == "en_US-a-low"


def test_rule062_only_regular_files_are_extracted(vd, install):
    members = melo() + [("dir", "emptydir"), ("symlink", "link", "model.onnx")]
    install("m.tar.gz", members)
    assert tree(vd.voices / "melotts-m") == ["config.json", "model.onnx", "voice.json"]


def test_rule062_failed_extraction_keeps_the_old_voice_and_cleans_staging(vd, install):
    old = vd.voices / "melotts-m"
    old.mkdir(parents=True)
    (old / "keep.txt").write_text("old")
    members = melo(extra=[("../evil.bin", b"EVIL")])
    with pytest.raises((tarfile.FilterError, ValueError)):
        install("m.tar.gz", members, **approve_replacement(vd))
    assert tree(vd.voices) == ["melotts-m", "melotts-m/keep.txt"]


def test_rule062_failed_fresh_install_leaves_no_staging_folder(vd, install):
    with pytest.raises((tarfile.FilterError, ValueError)):
        install("m.tar.gz", melo(extra=[("../evil.bin", b"EVIL")]))
    assert tree(vd.voices) == []


@pytest.mark.intended_change
def test_rule062_replacing_an_existing_voice_asks_and_refuses_by_default(vd, install):
    install("m.tar.gz", melo())
    before = {
        p: (vd.voices / p).read_bytes()
        for p in tree(vd.voices)
        if (vd.voices / p).is_file()
    }
    new_members = [("config.json", jb(manifest())), ("model.onnx", b"NEWMODEL")]
    with pytest.raises(vd.mod.ReplaceDeclinedError):
        install("m.tar.gz", new_members)
    after = {
        p: (vd.voices / p).read_bytes()
        for p in tree(vd.voices)
        if (vd.voices / p).is_file()
    }
    assert after == before


@pytest.mark.intended_change
def test_rule062_declined_confirmation_leaves_existing_voice_untouched(vd, install):
    install("m.tar.gz", melo())
    asked = []

    def decline(voice_key):
        asked.append(voice_key)
        return False

    with pytest.raises(vd.mod.ReplaceDeclinedError):
        install(
            "m.tar.gz",
            [("config.json", jb(manifest())), ("model.onnx", b"NEW")],
            confirm_replace=decline,
        )
    assert asked == ["melotts-m"]
    assert (vd.voices / "melotts-m" / "model.onnx").read_bytes() == b"MODEL"
    assert tree(vd.voices) == [
        "melotts-m",
        "melotts-m/config.json",
        "melotts-m/model.onnx",
        "melotts-m/voice.json",
    ]


@pytest.mark.intended_change
def test_rule062_accepted_confirmation_replaces_the_voice_without_leftovers(
    vd, install
):
    install("m.tar.gz", melo(extra=[("old_only.txt", b"x")]))
    asked = []

    def accept(voice_key):
        asked.append(voice_key)
        return True

    install(
        "m.tar.gz",
        [("config.json", jb(manifest())), ("model.onnx", b"NEW")],
        confirm_replace=accept,
    )
    assert asked == ["melotts-m"]
    assert tree(vd.voices) == [
        "melotts-m",
        "melotts-m/config.json",
        "melotts-m/model.onnx",
        "melotts-m/voice.json",
    ]
    assert (vd.voices / "melotts-m" / "model.onnx").read_bytes() == b"NEW"


@pytest.mark.intended_change
def test_rule062_fresh_install_does_not_ask(vd, install):
    asked = []
    install("m.tar.gz", melo(), confirm_replace=lambda key: asked.append(key) or False)
    assert asked == []
    assert (vd.voices / "melotts-m" / "model.onnx").is_file()
