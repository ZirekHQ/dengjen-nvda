"""RULE-063 (catalog source order) and RULE-064 (installed voices leave the list)."""

import json

import pytest
import support
from support import CONFIG, JsonResponse, voice_dict

DEFAULT_LIST = "https://huggingface.co/rhasspy/piper-voices/raw/c10ece1aade47bb51c153c893d14e5bf8e5b7117/voices.json"
DEFAULT_RT_LIST = "https://huggingface.co/datasets/mush42/piper-rt/raw/3bb19612bf875256fe00540149831e025d824080/voices.json"

LESSAC = "en_US-lessac-medium"
THORSTEN = "de_DE-thorsten-high"


def catalog(*dicts):
    return {d["key"]: d for d in dicts}


def de():
    return voice_dict(
        key=THORSTEN, name="thorsten", quality="high", family="de", code="de_DE"
    )


def en():
    return voice_dict(key=LESSAC)


def write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def keys(voices):
    return [v.key for v in voices]


def test_rule063_cache_is_read_without_going_online(vd, serve):
    fake = serve()
    write(vd.cache_path, catalog(en(), de()))
    assert keys(vd.mod.get_available_voices()) == [THORSTEN, LESSAC]
    assert fake.calls == []


def test_rule063_cache_file_name_embeds_both_revision_prefixes(vd):
    assert vd.cache_path.name == "piper-voices-c10ece1aade4-3bb19612bf87.json"


def test_rule063_without_cache_fetches_both_lists_and_writes_the_cache(vd, serve):
    std = catalog(en(), de())
    rt = {"en_US-lessac+RT-medium": {"base": LESSAC}}
    fake = serve(JsonResponse(std), JsonResponse(rt))
    voices = vd.mod.get_available_voices()
    assert fake.urls == [DEFAULT_LIST, DEFAULT_RT_LIST]
    assert keys(voices) == [THORSTEN, LESSAC]
    assert {v.key: v.has_rt_variant for v in voices} == {THORSTEN: False, LESSAC: True}
    stored = json.loads(vd.cache_path.read_text(encoding="utf-8"))
    assert list(stored) == [LESSAC, THORSTEN]
    assert (
        stored[LESSAC]["has_rt_variant"] is True
        and stored[THORSTEN]["has_rt_variant"] is False
    )


def test_rule063_cache_is_written_with_indent_2_and_unescaped_unicode(vd, serve):
    entry = voice_dict(key=LESSAC, native="Français")
    serve(JsonResponse(catalog(entry)), JsonResponse({}))
    vd.mod.get_available_voices()
    text = vd.cache_path.read_text(encoding="utf-8")
    assert "Français" in text and '\n  "en_US-lessac-medium": {' in text


def test_rule051_list_urls_honor_hosting_overrides(vd, serve):
    CONFIG["hosting"]["piper_list_url"] = "https://mirror.example/piper.json"
    CONFIG["hosting"]["rt_list_url"] = "https://mirror.example/rt.json/"
    fake = serve(JsonResponse(catalog(en())), JsonResponse({}))
    vd.mod.get_available_voices()
    assert fake.urls == [
        "https://mirror.example/piper.json",
        "https://mirror.example/rt.json",
    ]


def test_rule063_force_online_refetches_even_with_cache(vd, serve):
    write(vd.cache_path, catalog(de()))
    fake = serve(JsonResponse(catalog(en())), JsonResponse({}))
    assert keys(vd.mod.get_available_voices(force_online=True)) == [LESSAC]
    assert len(fake.calls) == 2
    assert list(json.loads(vd.cache_path.read_text())) == [LESSAC]


def test_rule063_unreadable_cache_is_refreshed_online(vd, serve):
    vd.cache_path.write_text("{broken", encoding="utf-8")
    serve(JsonResponse(catalog(en())), JsonResponse({}))
    assert keys(vd.mod.get_available_voices()) == [LESSAC]
    assert support.LOG.at("exception")


def test_rule063_offline_falls_back_to_the_bundled_snapshot_without_writing_a_cache(
    vd, serve
):
    write(vd.bundled_path, catalog(de()))
    serve(OSError("offline"))
    assert keys(vd.mod.get_available_voices()) == [THORSTEN]
    assert not vd.cache_path.exists()


def test_rule063_http_error_status_also_falls_back_to_bundled(vd, serve):
    write(vd.bundled_path, catalog(de()))
    serve(JsonResponse(status=503))
    assert keys(vd.mod.get_available_voices()) == [THORSTEN]


def test_rule063_second_list_failing_falls_back_to_bundled(vd, serve):
    write(vd.bundled_path, catalog(de()))
    serve(JsonResponse(catalog(en())), OSError("rt down"))
    assert keys(vd.mod.get_available_voices()) == [THORSTEN]
    assert not vd.cache_path.exists()


def test_rule063_offline_without_a_usable_bundled_snapshot_reraises(vd, serve):
    serve(OSError("offline"))
    with pytest.raises(OSError, match="offline"):
        vd.mod.get_available_voices()


def test_rule063_forced_refresh_reports_failure_instead_of_serving_bundled(vd, serve):
    write(vd.bundled_path, catalog(de()))
    serve(OSError("offline"))
    with pytest.raises(OSError, match="offline"):
        vd.mod.get_available_voices(force_online=True)


def test_rule063_unreadable_cache_after_a_refresh_raises_runtime_error(vd, serve):
    serve(JsonResponse(catalog(en())), JsonResponse({}))
    vd.tts.failure = OSError("cannot list installed voices")
    with pytest.raises(
        RuntimeError, match="Failed to read the voice list cache that was just written"
    ):
        vd.mod.get_available_voices()


def test_rule063_local_catalog_prefers_cache_over_bundled_and_never_goes_online(
    vd, serve
):
    fake = serve()
    write(vd.cache_path, catalog(en()))
    write(vd.bundled_path, catalog(de()))
    assert keys(vd.mod.get_local_catalog()) == [LESSAC]
    assert fake.calls == []


def test_rule063_local_catalog_uses_bundled_when_no_cache(vd):
    write(vd.bundled_path, catalog(de()))
    assert keys(vd.mod.get_local_catalog()) == [THORSTEN]


def test_rule063_local_catalog_skips_an_unreadable_cache(vd):
    vd.cache_path.write_text("[", encoding="utf-8")
    write(vd.bundled_path, catalog(de()))
    assert keys(vd.mod.get_local_catalog()) == [THORSTEN]


def test_rule063_local_catalog_is_empty_when_nothing_is_readable(vd):
    assert vd.mod.get_local_catalog() == []
    vd.bundled_path.write_text("nope", encoding="utf-8")
    assert vd.mod.get_local_catalog() == []


def test_rule063_cache_with_everything_installed_gives_empty_list_not_bundled(vd):
    write(vd.cache_path, catalog(en()))
    write(vd.bundled_path, catalog(de()))
    vd.tts.installed[:] = [LESSAC]
    assert vd.mod.get_local_catalog() == []


def test_rule063_catalog_not_a_mapping_is_unreadable(vd):
    write(vd.cache_path, [en()])
    assert vd.mod.get_local_catalog() == []


def test_rule064_nothing_installed_lists_voice_with_both_flags_false(vd):
    write(vd.cache_path, catalog(voice_dict(key=LESSAC, rt=True)))
    (voice,) = vd.mod.get_local_catalog()
    assert (voice.standard_variant_installed, voice.fast_variant_installed) == (
        False,
        False,
    )


def test_rule064_installed_lookup_uses_the_grpc_backend_class(vd):
    write(vd.cache_path, catalog(en()))
    vd.mod.get_local_catalog()
    assert len(vd.tts.backends) == 1 and isinstance(
        vd.tts.backends[0], vd.backend_class
    )


def test_rule064_both_variants_installed_hides_the_voice(vd):
    write(vd.cache_path, catalog(voice_dict(key=LESSAC, rt=True)))
    vd.tts.installed[:] = [LESSAC, "en_US-lessac+RT-medium"]
    assert vd.mod.get_local_catalog() == []


def test_rule064_standard_installed_and_no_fast_variant_hides_the_voice(vd):
    write(vd.cache_path, catalog(voice_dict(key=LESSAC, rt=False)))
    vd.tts.installed[:] = [LESSAC]
    assert vd.mod.get_local_catalog() == []


def test_rule064_standard_installed_with_fast_variant_missing_stays_listed(vd):
    write(vd.cache_path, catalog(voice_dict(key=LESSAC, rt=True)))
    vd.tts.installed[:] = [LESSAC]
    (voice,) = vd.mod.get_local_catalog()
    assert (voice.standard_variant_installed, voice.fast_variant_installed) == (
        True,
        False,
    )


def test_rule064_fast_only_install_stays_listed(vd):
    write(vd.cache_path, catalog(voice_dict(key=LESSAC, rt=True)))
    vd.tts.installed[:] = ["en_US-lessac+RT-medium"]
    (voice,) = vd.mod.get_local_catalog()
    assert (voice.standard_variant_installed, voice.fast_variant_installed) == (
        False,
        True,
    )


def test_rule064_fast_only_install_of_voice_without_fast_variant_stays_listed(vd):
    write(vd.cache_path, catalog(voice_dict(key=LESSAC, rt=False)))
    vd.tts.installed[:] = ["en_US-lessac+RT-medium"]
    (voice,) = vd.mod.get_local_catalog()
    assert voice.fast_variant_installed is True


def test_rule064_installed_flags_override_whatever_the_file_stored(vd):
    write(
        vd.cache_path,
        catalog(
            voice_dict(key=LESSAC, rt=True, std_installed=True, fast_installed=True)
        ),
    )
    (voice,) = vd.mod.get_local_catalog()
    assert (voice.standard_variant_installed, voice.fast_variant_installed) == (
        False,
        False,
    )


def test_rule064_key_without_three_parts_counts_as_both_variants(vd):
    write(vd.cache_path, catalog(voice_dict(key="odd", rt=True)))
    vd.tts.installed[:] = ["odd"]
    assert vd.mod.get_local_catalog() == []


def test_rule064_only_uninstalled_voices_are_returned_in_family_order(vd):
    write(vd.cache_path, catalog(en(), de()))
    vd.tts.installed[:] = [THORSTEN]
    assert keys(vd.mod.get_local_catalog()) == [LESSAC]
