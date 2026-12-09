"""Duck-typed paths: configuration objects without NVDA's private members."""

import pytest
from support import APP_SPEC, PlainConf, PlainSection, duck, raiser


def test_rule037_plain_config_gets_the_section_and_spec(plain):
    conf = PlainConf()
    conf["speech"].clear()
    conf["speech"]["dengjen_neural_voices"] = PlainSection()
    plain(conf=conf)
    voices = conf["speech"]["dengjen_neural_voices"]
    assert voices.spec == {"app_profiles": {"__many__": APP_SPEC}}


def test_rule037_missing_addon_section_is_assigned_an_empty_dict(plain, nvda):
    conf = PlainConf()
    conf["speech"].clear()
    plain(conf=conf)
    assert conf["speech"] == {"dengjen_neural_voices": {}}
    assert [call[0] for call in nvda.log.calls] == ["exception"]


def test_rule037_plain_dict_round_trip(plain):
    manager, conf = plain()
    manager.set_profile("A.exe", rate=150, voice="v")
    assert conf.apps == {"a.exe": {"rate": 150, "voice": "v"}}
    manager.set_profile("a.exe", voice=None, absent=None)
    assert manager.get_profile("a.exe") == {"rate": 150}
    assert manager.list_profiles() == [("a.exe", {"rate": 150})]
    manager.delete_profile("a.exe")
    assert conf.apps == {}


def test_rule037_plain_dict_get_and_delete_unknown_create_no_entry(plain):
    manager, conf = plain()
    assert manager.get_profile("a.exe") == {}
    manager.delete_profile("a.exe")
    assert conf.apps == {}


def test_rule037_plain_dict_set_without_settings_creates_entry(plain):
    manager, conf = plain()
    manager.set_profile("a.exe")
    assert conf.apps == {"a.exe": {}}


def test_rule037_none_and_dunder_entries_are_filtered(plain):
    manager, _ = plain({"a.exe": {"rate": 40, "__spec__": "x", "other": None}})
    assert manager.get_profile("a.exe") == {"rate": 40}
    assert manager.list_profiles() == [("a.exe", {"rate": 40})]


def test_rule037_dict_method_is_preferred(plain):
    class WithDict:
        def dict(self):
            return {"voice": "v1", "__desc__": "skip", "rate": None, "pitch": 50}

        def items(self):
            return [("voice", "wrong")]

    manager, _ = plain({"a.exe": WithDict()})
    assert manager.get_profile("a.exe") == {"voice": "v1", "pitch": 50}


@pytest.mark.parametrize("entry", ["text", 5, None, ["rate"]])
def test_rule037_non_mapping_entry_is_empty(plain, entry):
    manager, _ = plain({"a.exe": entry})
    assert manager.get_profile("a.exe") == {}
    assert manager.list_profiles() == [("a.exe", {})]


def test_rule037_section_without_items_lists_nothing(plain):
    manager, _ = plain("not a section")
    assert manager.list_profiles() == []


def test_rule037_spec_is_copied_from_many(plain):
    spec = {"__many__": {"rate": "integer"}}
    manager, _ = plain(duck({}, _spec=spec))
    manager.get_profile("Code.exe")
    assert spec["code.exe"] == {"rate": "integer"}
    assert spec["code.exe"] is not spec["__many__"]


@pytest.mark.parametrize(
    "spec",
    [
        {},
        {"__many__": "no copy method"},
        {"__many__": {"rate": "integer"}, "a.exe": "own"},
    ],
)
def test_rule037_spec_is_otherwise_left_alone(plain, spec):
    before = dict(spec)
    manager, _ = plain(duck({}, _spec=spec))
    manager.get_profile("a.exe")
    manager.set_profile("a.exe")
    assert spec == before


def test_rule037_delete_clears_section_cache_and_spec(plain):
    update = {"a.exe": {"rate": 50}}
    section = duck(
        {"a.exe": {"rate": 50}},
        _getUpdateSection=lambda: update,
        _cache={"a.exe": "cached", "b.exe": "kept"},
        _spec={"a.exe": "spec"},
    )
    manager, _ = plain(section)
    manager.delete_profile("a.exe")
    assert section == {}
    assert update == {}
    assert section._cache == {"b.exe": "kept"}
    assert section._spec == {}


@pytest.mark.parametrize(
    "spec", [object(), duck({}, pop=raiser(RuntimeError("frozen")))]
)
def test_rule037_delete_tolerates_an_unusable_spec(plain, spec):
    section = duck({"a.exe": {}}, _spec=spec)
    manager, _ = plain(section)
    assert manager.delete_profile("a.exe") is None
    assert section == {}


def test_rule037_delete_swallows_a_section_delete_error(plain):
    class Frozen(dict):
        def __delitem__(self, key):
            raise RuntimeError("frozen")

    manager, conf = plain(Frozen({"a.exe": {}}))
    assert manager.delete_profile("a.exe") is None
    assert conf.apps == {"a.exe": {}}


def test_rule037_key_is_removed_through_the_update_section(plain):
    update = {"rate": 5}
    target = duck({"rate": 5}, _getUpdateSection=lambda: update, _cache={"rate": 5})
    manager, _ = plain({"a.exe": target})
    manager.set_profile("a.exe", rate=None)
    assert update == {}
    assert target == {"rate": 5}
    assert target._cache == {}


@pytest.mark.parametrize(
    "get_update", [lambda: None, lambda: object(), raiser(RuntimeError("no"))]
)
def test_rule037_key_removal_falls_back_to_the_target_pop(plain, get_update):
    target = duck({"rate": 5}, _getUpdateSection=get_update)
    manager, _ = plain({"a.exe": target})
    manager.set_profile("a.exe", rate=None)
    assert target == {}


def test_rule037_key_removal_uses_delitem_when_there_is_no_pop(plain):
    class DelOnly:
        def __init__(self):
            self.data = {"rate": 5}

        def __delitem__(self, key):
            del self.data[key]

    target = DelOnly()
    manager, _ = plain({"a.exe": target})
    manager.set_profile("a.exe", rate=None, missing=None)
    assert target.data == {}


def test_rule037_key_removal_ignores_a_target_it_cannot_edit(plain):
    manager, conf = plain({"a.exe": "text"})
    assert manager.set_profile("a.exe", rate=None) is None
    assert conf.apps == {"a.exe": "text"}


def _profile(apps, **attrs):
    voices = {"dengjen_neural_voices": {"app_profiles": apps}}
    return duck({"speech": voices}, **attrs)


def test_rule037_delete_edits_profiles_without_dirty_tracking(plain):
    manager, conf = plain()
    apps = {"a.exe": {}, "b.exe": {}}
    conf.profiles = [_profile(apps, name="p1")]
    manager.delete_profile("a.exe")
    assert apps == {"b.exe": {}}


def test_rule037_only_named_edited_profiles_are_marked_dirty(plain):
    manager, conf = plain()
    conf._dirtyProfiles = set()
    unnamed, named = {"a.exe": {}}, {"a.exe": {}}
    conf.profiles = [
        _profile(unnamed),
        _profile({}, name="untouched"),
        _profile(named, name="p1"),
    ]
    manager.delete_profile("a.exe")
    assert unnamed == {} and named == {}
    assert conf._dirtyProfiles == {"p1"}


def test_rule037_delete_skips_profiles_of_the_wrong_shape(plain):
    manager, conf = plain()
    apps = {"a.exe": {}}
    conf.profiles = [
        None,
        5,
        {},
        {"speech": "text"},
        {"speech": {"dengjen_neural_voices": None}},
        _profile(None),
        _profile(apps),
    ]
    assert manager.delete_profile("a.exe") is None
    assert apps == {}
