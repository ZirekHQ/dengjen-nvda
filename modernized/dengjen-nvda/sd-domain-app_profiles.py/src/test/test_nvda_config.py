"""Storage behaviour against a faithful model of NVDA's configuration."""

import sys

import pytest
from configobj.validate import VdtTypeError, VdtValueTooBigError, VdtValueTooSmallError
from conftest import DOMAIN
from support import APP_SPEC, INIT_FAILED, Synth, raiser

INVALID_NAMES = ["", "__many__", "__MANY__", "__spec__", "__x.exe"]


def test_rule037_shared_manager_is_an_app_profile_manager(manager):
    assert type(manager) is sys.modules[DOMAIN].AppProfileManager


def test_rule037_loading_installs_the_configspec(manager, nvda):
    assert nvda.spec_section().dict() == {"__many__": APP_SPEC}
    assert nvda.conf.spec["speech"]["synth"] == "string(default=auto)"
    assert nvda.log.calls == []


def test_rule037_loading_creates_the_missing_addon_section(manager, nvda):
    assert nvda.conf.profiles[0].dict() == {"speech": {"dengjen_neural_voices": {}}}
    assert nvda.conf._dirtyProfiles == set()


def test_rule037_loading_creates_it_in_the_active_profile(load, nvda):
    work = nvda.activate("work")
    load()
    assert work.dict() == {"speech": {"dengjen_neural_voices": {}}}
    assert nvda.conf.profiles[0].dict() == {}
    assert nvda.conf._dirtyProfiles == {"work"}


def test_rule037_loading_leaves_an_existing_section_alone(load, nvda):
    nvda.seed({"app.exe": {"rate": "40"}})
    work = nvda.activate("work")
    load()
    assert work.dict() == {}
    assert nvda.stored() == {"app.exe": {"rate": "40"}}
    assert nvda.conf._dirtyProfiles == set()


def test_rule037_failed_initialisation_is_logged_not_raised(load, nvda):
    error = RuntimeError("config broken")
    nvda.conf["speech"].isSet = raiser(error)
    manager = load()
    assert nvda.log.calls == [("exception", (INIT_FAILED,), {"exc_info": True})]
    assert nvda.log.active_errors == [error]
    with pytest.raises(KeyError):
        manager.get_profile("app.exe")


def test_rule037_without_the_spec_values_are_stored_unchecked(load, nvda):
    nvda.conf.profiles[0].merge({"speech": {"dengjen_neural_voices": {}}})
    nvda.conf["speech"].isSet = raiser(RuntimeError("config broken"))
    manager = load()
    manager.set_profile("app.exe", rate=150)
    assert manager.get_profile("app.exe") == {"rate": 150}
    assert nvda.stored() == {"app.exe": {"rate": 150}}


def test_rule037_set_then_get(manager, nvda):
    manager.set_profile("app.exe", voice="v1", variant="fast", speaker="s", rate=50)
    expected = {"voice": "v1", "variant": "fast", "speaker": "s", "rate": 50}
    assert manager.get_profile("app.exe") == expected
    assert nvda.stored() == {"app.exe": expected}


def test_rule037_names_are_lowercased_on_every_method(manager, nvda):
    manager.set_profile("NotePad.EXE", rate=10)
    assert nvda.stored() == {"notepad.exe": {"rate": 10}}
    assert manager.get_profile("NOTEPAD.exe") == {"rate": 10}
    manager.delete_profile("Notepad.Exe")
    assert nvda.stored() == {}


def test_rule037_writing_a_name_in_another_case_updates_the_same_profile(manager, nvda):
    manager.set_profile("firefox", rate=40, voice="v")
    manager.set_profile("FireFox", rate=50)
    assert nvda.stored() == {"firefox": {"rate": 50, "voice": "v"}}
    assert manager.list_profiles() == [("firefox", {"rate": 50, "voice": "v"})]


def test_rule037_names_are_not_stripped(manager):
    manager.set_profile(" a.exe", rate=10)
    assert manager.get_profile("a.exe") == {}
    assert manager.get_profile(" a.exe") == {"rate": 10}


@pytest.mark.parametrize("exe", ["_app.exe", "app__.exe", " "])
def test_rule037_unusual_but_valid_names(manager, exe):
    manager.set_profile(exe, rate=10)
    assert manager.get_profile(exe) == {"rate": 10}


@pytest.mark.parametrize("exe", INVALID_NAMES)
def test_rule037_invalid_names_do_nothing(manager, nvda, exe):
    before = nvda.conf.profiles[0].dict()
    assert manager.get_profile(exe) == {}
    assert manager.set_profile(exe, rate=10, voice=None) is None
    assert manager.delete_profile(exe) is None
    assert nvda.conf.profiles[0].dict() == before
    assert nvda.spec_section().dict() == {"__many__": APP_SPEC}


@pytest.mark.parametrize("method", ["get_profile", "set_profile", "delete_profile"])
def test_rule037_none_name_raises(manager, method):
    with pytest.raises(AttributeError):
        getattr(manager, method)(None)


def test_rule037_get_unknown_app_writes_nothing(manager, nvda):
    assert manager.get_profile("Never.exe") == {}
    assert nvda.conf.profiles[0].dict() == {"speech": {"dengjen_neural_voices": {}}}


@pytest.mark.intended_change
def test_rule037_merely_queried_app_is_not_listed(manager, nvda):
    manager.get_profile("never.exe")
    assert "never.exe" not in nvda.spec_section()
    assert manager.list_profiles() == []
    nvda.conf.switch()
    assert manager.list_profiles() == []


@pytest.mark.intended_change
def test_rule037_applying_for_an_unknown_app_does_not_list_it(manager):
    assert manager.apply_for_exe("never.exe", Synth()) is False
    assert manager.list_profiles() == []


def test_rule037_save_after_a_lookup_is_still_validated(manager, nvda):
    manager.get_profile("a.exe")
    manager.set_profile("a.exe", rate="50")
    assert manager.get_profile("a.exe") == {"rate": 50}
    assert nvda.spec_section()["a.exe"] == APP_SPEC


def test_rule037_app_saved_in_an_inactive_layer_is_found_when_active(manager, nvda):
    assert manager.get_profile("a.exe") == {}
    nvda.activate("work", {"a.exe": {"rate": "7"}})
    assert manager.get_profile("a.exe") == {"rate": 7}


def test_rule037_set_without_settings_only_registers_the_name(manager, nvda):
    manager.set_profile("a.exe")
    assert nvda.stored() is None
    assert manager.list_profiles() == [("a.exe", {})]


def test_rule037_set_with_only_none_writes_an_empty_profile(manager, nvda):
    manager.set_profile("a.exe", voice=None, rate=None)
    assert nvda.stored() == {"a.exe": {}}
    assert manager.list_profiles() == [("a.exe", {})]


def test_rule037_set_converts_numeric_strings(manager, nvda):
    manager.set_profile("a.exe", rate="60")
    assert nvda.stored() == {"a.exe": {"rate": 60}}
    assert manager.get_profile("a.exe") == {"rate": 60}


@pytest.mark.parametrize(
    "key, value, error",
    [
        ("rate", 101, VdtValueTooBigError),
        ("volume", -1, VdtValueTooSmallError),
        ("pitch", "high", VdtTypeError),
        ("voice", 5, VdtTypeError),
    ],
)
def test_rule037_set_rejects_invalid_values_without_clamping(
    manager, nvda, key, value, error
):
    with pytest.raises(error):
        manager.set_profile("a.exe", speaker="kept", **{key: value})
    assert nvda.stored() == {"a.exe": {"speaker": "kept"}}


def test_rule037_set_keeps_unknown_keys(manager):
    manager.set_profile("a.exe", inflection="x")
    assert manager.get_profile("a.exe") == {"inflection": "x"}


def test_rule037_get_drops_dunder_keys(manager, nvda):
    nvda.seed({"a.exe": {"__note": "x", "voice": "", "extra": "y"}})
    assert manager.get_profile("a.exe") == {"voice": "", "extra": "y"}


def test_rule037_get_converts_stored_strings_to_int(manager, nvda):
    nvda.seed({"a.exe": {"rate": "60", "voice": "v"}})
    assert manager.get_profile("a.exe") == {"rate": 60, "voice": "v"}


def test_rule037_listing_first_leaves_values_as_stored(manager, nvda):
    nvda.seed({"a.exe": {"rate": "60"}})
    assert manager.list_profiles() == [("a.exe", {"rate": "60"})]
    assert manager.get_profile("a.exe") == {"rate": "60"}


def test_rule037_set_after_listing_first_skips_validation(manager, nvda):
    nvda.seed({"a.exe": {"rate": "60"}})
    manager.list_profiles()
    manager.set_profile("a.exe", rate=150)
    assert manager.get_profile("a.exe") == {"rate": 150}
    assert nvda.stored() == {"a.exe": {"rate": 150}}


@pytest.mark.parametrize(
    "stored, error", [("150", VdtValueTooBigError), ("x", VdtTypeError)]
)
def test_rule037_stored_invalid_number_raises_on_get_and_list(
    manager, nvda, stored, error
):
    nvda.seed({"a.exe": {"rate": stored}})
    with pytest.raises(error):
        manager.get_profile("a.exe")
    with pytest.raises(error):
        manager.list_profiles()


def test_rule037_list_is_sorted_and_hides_dunder_sections(manager, nvda):
    nvda.seed(
        {
            "zed.exe": {"voice": "z"},
            "__many__": {"voice": "default"},
            "__other": {"voice": "o"},
            "Beta.exe": {"voice": "b"},
            "alpha.exe": {},
        }
    )
    assert manager.list_profiles() == [
        ("Beta.exe", {"voice": "b"}),
        ("alpha.exe", {}),
        ("zed.exe", {"voice": "z"}),
    ]


def test_rule037_mixed_case_stored_name_is_not_found(manager, nvda):
    nvda.seed({"Notepad.EXE": {"rate": "60"}})
    assert manager.get_profile("Notepad.EXE") == {}
    assert ("Notepad.EXE", {"rate": "60"}) in manager.list_profiles()


@pytest.mark.intended_change
def test_rule037_missed_mixed_case_lookup_adds_no_entry(manager, nvda):
    nvda.seed({"Notepad.EXE": {"rate": "60"}})
    manager.get_profile("Notepad.EXE")
    assert manager.list_profiles() == [("Notepad.EXE", {"rate": "60"})]


def test_rule037_app_looked_up_before_it_is_saved_lists_validated(manager, nvda):
    assert manager.get_profile("later.exe") == {}
    nvda.activate("work", {"later.exe": {"rate": "40"}})
    assert manager.list_profiles() == [("later.exe", {"rate": 40})]
    assert manager.get_profile("later.exe") == {"rate": 40}


def test_rule037_delete_forgets_an_earlier_lookup(manager, nvda):
    manager.get_profile("later.exe")
    manager.delete_profile("later.exe")
    nvda.activate("work", {"later.exe": {"rate": "40"}})
    assert manager.list_profiles() == [("later.exe", {"rate": "40"})]


def test_rule037_scalar_entry_lists_as_empty_profile(manager, nvda):
    nvda.seed({"junk": "text"})
    assert manager.list_profiles() == [("junk", {})]


def test_rule037_active_profile_overlays_the_base(manager, nvda):
    nvda.seed({"a.exe": {"voice": "base", "rate": "40"}})
    nvda.activate("work", {"a.exe": {"rate": "70"}})
    assert manager.get_profile("a.exe") == {"voice": "base", "rate": 70}


def test_rule037_set_writes_only_the_active_profile(manager, nvda):
    work = nvda.activate("work")
    manager.set_profile("a.exe", rate=70)
    assert work["speech"]["dengjen_neural_voices"]["app_profiles"].dict() == {
        "a.exe": {"rate": 70}
    }
    assert nvda.stored(0) is None
    assert nvda.conf._dirtyProfiles == {"work"}


def test_rule037_none_removes_the_key(manager, nvda):
    manager.set_profile("a.exe", voice="v1", rate=50)
    manager.set_profile("a.exe", voice=None)
    assert manager.get_profile("a.exe") == {"rate": 50}
    assert nvda.stored() == {"a.exe": {"rate": 50}}


def test_rule037_none_removes_only_from_the_active_profile(manager, nvda):
    nvda.seed({"a.exe": {"rate": "40"}})
    nvda.activate("work", {"a.exe": {"rate": "70"}})
    assert manager.get_profile("a.exe") == {"rate": 70}
    manager.set_profile("a.exe", rate=None)
    assert manager.get_profile("a.exe") == {"rate": 40}
    assert nvda.stored(0) == {"a.exe": {"rate": "40"}}
    assert nvda.stored(1) == {"a.exe": {}}


def test_rule037_none_marks_the_active_profile_dirty(manager, nvda):
    nvda.activate("work", {"a.exe": {}})
    manager.set_profile("a.exe", rate=None)
    assert nvda.conf._dirtyProfiles == {"work"}


def test_rule037_none_swallows_a_dirty_marking_error(manager, nvda):
    manager.set_profile("a.exe", voice="v", rate=5)
    nvda.conf._markWriteProfileDirty = raiser(RuntimeError("read only"))
    manager.set_profile("a.exe", voice=None)
    assert nvda.stored() == {"a.exe": {"rate": 5}}


def test_rule037_none_swallows_an_update_section_error(manager, nvda):
    manager.set_profile("a.exe", rate=5)
    nvda.live_section()["a.exe"]._getUpdateSection = raiser(RuntimeError("no"))
    manager.set_profile("a.exe", rate=None)
    assert nvda.stored() == {"a.exe": {"rate": 5}}
    assert manager.get_profile("a.exe") == {"rate": 5}


def test_rule037_delete_removes_from_every_active_profile(manager, nvda):
    nvda.seed({"a.exe": {"rate": "40"}, "b.exe": {"rate": "1"}})
    nvda.activate("one", {"a.exe": {"rate": "50"}})
    nvda.activate("two", {"a.exe": {"rate": "60"}})
    manager.delete_profile("a.exe")
    assert nvda.stored(0) == {"b.exe": {"rate": "1"}}
    assert nvda.stored(1) == {}
    assert nvda.stored(2) == {}
    assert nvda.conf._dirtyProfiles == {"one", "two"}
    assert manager.get_profile("a.exe") == {}


def test_rule037_delete_forgets_the_name(manager, nvda):
    manager.set_profile("a.exe", rate=5)
    manager.delete_profile("a.exe")
    assert manager.list_profiles() == []
    assert "a.exe" not in nvda.spec_section()
    assert nvda.conf._dirtyProfiles == set()


def test_rule037_recreated_profile_is_validated_again(manager):
    manager.set_profile("a.exe", rate=5)
    manager.delete_profile("a.exe")
    with pytest.raises(VdtValueTooBigError):
        manager.set_profile("a.exe", rate=101)


def test_rule037_delete_unknown_app_still_writes_and_marks_dirty(manager, nvda):
    work = nvda.activate("work")
    manager.delete_profile("ghost.exe")
    assert work.dict() == {"speech": {"dengjen_neural_voices": {"app_profiles": {}}}}
    assert nvda.conf._dirtyProfiles == {"work"}


def test_rule037_delete_swallows_a_dirty_marking_error(manager, nvda):
    manager.set_profile("a.exe", rate=5)
    nvda.conf._markWriteProfileDirty = raiser(RuntimeError("read only"))
    assert manager.delete_profile("a.exe") is None
    assert nvda.stored() == {}


@pytest.mark.intended_change
def test_rule037_delete_logs_a_dirty_marking_error_at_debug(manager, nvda):
    manager.set_profile("a.exe", rate=5)
    nvda.conf._markWriteProfileDirty = raiser(RuntimeError("read only"))
    manager.delete_profile("a.exe")
    assert nvda.log.calls == [
        (
            "debug",
            ("Dengjen: could not mark the write profile dirty",),
            {"exc_info": True},
        )
    ]


def test_rule037_delete_swallows_an_update_section_error(manager, nvda):
    manager.set_profile("a.exe", rate=5)
    nvda.live_section()._getUpdateSection = raiser(RuntimeError("no"))
    assert manager.delete_profile("a.exe") is None
    assert nvda.stored() == {}
    assert manager.list_profiles() == []


@pytest.mark.intended_change
def test_rule037_delete_logs_an_update_section_error_at_debug(manager, nvda):
    manager.set_profile("a.exe", rate=5)
    nvda.live_section()._getUpdateSection = raiser(RuntimeError("no"))
    manager.delete_profile("a.exe")
    assert nvda.log.calls[0] == (
        "debug",
        ("Dengjen: could not read the update section",),
        {"exc_info": True},
    )


def test_rule037_delete_skips_a_broken_profile(manager, nvda):
    class Broken:
        def get(self, key):
            raise RuntimeError("corrupt")

    manager.set_profile("a.exe", rate=5)
    nvda.conf.profiles.insert(0, Broken())
    assert manager.delete_profile("a.exe") is None
    assert nvda.stored(1) == {}


@pytest.mark.parametrize(
    "call",
    [
        lambda m: m.get_profile("a.exe"),
        lambda m: m.set_profile("a.exe", rate=1),
        lambda m: m.delete_profile("a.exe"),
        lambda m: m.list_profiles(),
    ],
)
def test_rule037_missing_speech_section_raises(manager, nvda, call):
    nvda.module.conf = {}
    with pytest.raises(KeyError):
        call(manager)
