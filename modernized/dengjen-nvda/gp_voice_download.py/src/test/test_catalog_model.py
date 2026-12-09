"""Catalog model: parsing, sorting, quality/language text, file types, preview and RT URLs (RULE-051, RULE-063)."""

import pytest
import support
from support import CONFIG, voice_dict

PIPER_PREFIX = "https://huggingface.co/rhasspy/piper-voices/resolve/c10ece1aade47bb51c153c893d14e5bf8e5b7117"
RT_PREFIX = "https://huggingface.co/datasets/mush42/piper-rt/resolve/3bb19612bf875256fe00540149831e025d824080"


@pytest.mark.parametrize(
    ("value", "text"),
    [("x_low", "X Low"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
)
def test_rule063_quality_level_str(vd, value, text):
    assert str(vd.mod.PiperVoiceQualityLevel(value)) == text


def test_rule063_unknown_quality_is_rejected(vd):
    with pytest.raises(ValueError):
        vd.mod.PiperVoiceQualityLevel("x-low")


def test_rule063_language_str_uses_dash(vd):
    lang = vd.mod.PiperVoiceLanguage(
        "en_US", "en", "US", "English", "English", "United States"
    )
    assert str(lang) == "en-US"


def test_rule063_language_description_english_native(vd):
    lang = vd.mod.PiperVoiceLanguage(
        "en_GB", "en", "GB", "English", "English", "Great Britain"
    )
    assert lang.description == "English (Great Britain), en-GB"


def test_rule063_language_description_non_english_native_has_space_before_comma(vd):
    lang = vd.mod.PiperVoiceLanguage(
        "de_DE", "de", "DE", "Deutsch", "German", "Germany"
    )
    assert lang.description == "German (Germany) , de-DE, Deutsch"


def test_rule063_language_equality_and_hash_use_code_only(vd):
    cls = vd.mod.PiperVoiceLanguage
    a = cls("de_DE", "de", "DE", "Deutsch", "German", "Germany")
    b = cls("de_DE", "xx", "XX", "other", "other", "other")
    assert a == b and hash(a) == hash(b)
    assert a != cls("de_AT", "de", "AT", "Deutsch", "German", "Austria")
    assert a != "de_DE"


def test_rule063_file_name_and_default_download_url(vd):
    path = "en/en_US/lessac/medium/en_US-lessac-medium.onnx"
    file = vd.mod.PiperVoiceFile(path, 10, "abc")
    assert file.name == "en_US-lessac-medium.onnx"
    assert file.download_url == f"{PIPER_PREFIX}/{path}"


def test_rule051_piper_download_prefix_override_is_trimmed(vd):
    CONFIG["hosting"]["piper_download_prefix"] = " https://mirror.example/piper/// "
    file = vd.mod.PiperVoiceFile("en/a.onnx", 1, "x")
    assert file.download_url == "https://mirror.example/piper/en/a.onnx"


def test_rule051_non_https_piper_prefix_override_is_ignored(vd):
    CONFIG["hosting"]["piper_download_prefix"] = "http://mirror.example/piper"
    assert (
        vd.mod.PiperVoiceFile("en/a.onnx", 1, "x").download_url
        == f"{PIPER_PREFIX}/en/a.onnx"
    )


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("en/x/en_US-x-low.onnx", "Onnx"),
        ("en/x/en_US-x-low.onnx.json", "Config"),
        ("en/x/MODEL_CARD", "ModelCard"),
    ],
)
def test_rule063_file_type_by_suffix(vd, path, kind):
    file = vd.mod.PiperVoiceFile(path, 1, "x")
    assert file.type is getattr(vd.mod.PiperVoiceFileType, kind)


def test_rule063_unknown_suffix_raises(vd):
    with pytest.raises(ValueError, match="Unknown file type: txt"):
        _ = vd.mod.PiperVoiceFile("en/x/README.txt", 1, "x").type


def test_rule063_from_list_of_dicts_parses_every_field(vd):
    entry = voice_dict(
        key="de_DE-thorsten-high",
        name="thorsten",
        quality="high",
        family="de",
        code="de_DE",
        rt=True,
        files={
            "de/de_DE/thorsten/high/a.onnx": (12, "m1"),
            "de/de_DE/thorsten/high/a.onnx.json": (3, "m2"),
        },
        std_installed=True,
        native="Deutsch",
        english="German",
        country="Germany",
    )
    entry["num_speakers"] = 4
    entry["speaker_id_map"] = {"s0": 0}
    (voice,) = vd.mod.PiperVoice.from_list_of_dicts([entry])
    assert (voice.key, voice.name, voice.num_speakers, voice.speaker_id_map) == (
        "de_DE-thorsten-high",
        "thorsten",
        4,
        {"s0": 0},
    )
    assert voice.quality is vd.mod.PiperVoiceQualityLevel.High
    assert voice.language.description == "German (Germany) , de-DE, Deutsch"
    assert [(f.file_path, f.size_in_bytes, f.md5hash) for f in voice.files] == [
        ("de/de_DE/thorsten/high/a.onnx", 12, "m1"),
        ("de/de_DE/thorsten/high/a.onnx.json", 3, "m2"),
    ]
    assert (
        voice.has_rt_variant,
        voice.standard_variant_installed,
        voice.fast_variant_installed,
    ) == (True, True, False)


def test_rule063_from_list_of_dicts_sorts_by_family_and_is_stable(vd):
    entries = [
        voice_dict(
            key="fr_FR-b-low", family="fr", code="fr_FR", name="b", quality="low"
        ),
        voice_dict(
            key="de_DE-z-low", family="de", code="de_DE", name="z", quality="low"
        ),
        voice_dict(
            key="de_DE-a-low", family="de", code="de_DE", name="a", quality="low"
        ),
        voice_dict(
            key="ar_JO-k-low", family="ar", code="ar_JO", name="k", quality="low"
        ),
    ]
    keys = [v.key for v in vd.mod.PiperVoice.from_list_of_dicts(entries)]
    assert keys == ["ar_JO-k-low", "de_DE-z-low", "de_DE-a-low", "fr_FR-b-low"]


def test_rule063_from_list_of_dicts_empty(vd):
    assert vd.mod.PiperVoice.from_list_of_dicts([]) == []


def test_rule063_from_list_of_dicts_missing_field_raises_keyerror(vd):
    entry = voice_dict()
    del entry["speaker_id_map"]
    with pytest.raises(KeyError):
        vd.mod.PiperVoice.from_list_of_dicts([entry])


def test_rule063_voice_flags_default_false(vd, make_voice):
    voice = make_voice()
    assert (
        voice.has_rt_variant,
        voice.standard_variant_installed,
        voice.fast_variant_installed,
    ) == (False, False, False)


def test_rule063_preview_url_defaults_to_speaker_zero(vd, make_voice):
    voice = make_voice()
    assert voice.get_preview_url() == (
        "https://rhasspy.github.io/piper-samples/samples/en/en_US/lessac/medium/speaker_0.mp3"
    )


def test_rule063_preview_url_speaker_family_lowercased_quality_value(vd):
    mod = vd.mod
    lang = mod.PiperVoiceLanguage("de_DE", "DE", "DE", "Deutsch", "German", "Germany")
    voice = mod.PiperVoice(
        "de_DE-x-x_low", "x", mod.PiperVoiceQualityLevel.XLow, 2, {}, lang, []
    )
    assert voice.get_preview_url(3) == (
        "https://rhasspy.github.io/piper-samples/samples/de/de_DE/x/x_low/speaker_3.mp3"
    )


def test_rule058_rt_url_requires_rt_variant(vd, make_voice):
    with pytest.raises(
        ValueError, match="Voice `en_US-lessac-medium` has no RT variant"
    ):
        make_voice().get_rt_variant_download_url()


def test_rule058_rt_url_uses_rt_key_and_default_prefix(vd, make_voice):
    voice = make_voice(rt=True)
    assert (
        voice.get_rt_variant_download_url()
        == f"{RT_PREFIX}/en_US-lessac+RT-medium.tar.gz"
    )


def test_rule058_rt_url_from_rt_key_input_is_the_same(vd, make_voice):
    voice = make_voice(key="en_US-lessac+RT-medium", rt=True)
    assert (
        voice.get_rt_variant_download_url()
        == f"{RT_PREFIX}/en_US-lessac+RT-medium.tar.gz"
    )


def test_rule058_rt_url_key_without_three_parts_is_used_verbatim(vd, make_voice):
    voice = make_voice(key="odd", rt=True)
    assert voice.get_rt_variant_download_url() == f"{RT_PREFIX}/odd.tar.gz"


def test_rule051_rt_download_prefix_override(vd, make_voice):
    CONFIG["hosting"]["rt_download_prefix"] = "https://mirror.example/rt/"
    voice = make_voice(rt=True)
    assert (
        voice.get_rt_variant_download_url()
        == "https://mirror.example/rt/en_US-lessac+RT-medium.tar.gz"
    )


def test_rule051_rt_download_prefix_non_https_ignored(vd, make_voice):
    CONFIG["hosting"]["rt_download_prefix"] = "ftp://mirror.example/rt"
    assert make_voice(rt=True).get_rt_variant_download_url().startswith(RT_PREFIX)


def test_support_builders_are_self_consistent():
    assert support.md5_hex(b"") == "d41d8cd98f00b204e9800998ecf8427e"
