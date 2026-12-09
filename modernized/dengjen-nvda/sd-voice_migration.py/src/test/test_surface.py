import os
import types

import pytest
from conftest import SOURCE
from support import OLD_ADDON, addon, load_module, tree

LEGACY_ALL = [
    "OLD_ADDON_NAME",
    "copy_voices_from_old_dir",
    "importable_voice_keys",
    "is_old_addon_installed",
    "migrate_voices_directory",
    "old_voices_dir",
]


def test_rule070_old_addon_and_folder_names(vm):
    assert vm.OLD_ADDON_NAME == "sonata_neural_voices"
    assert vm.OLD_VOICES_DIR_NAME == "sonata"
    assert vm.VOICES_DIR_NAME == "dengjen"


def test_rule070_all_keeps_the_legacy_exports(vm):
    assert sorted(name for name in vm.__all__ if name != "STAGING_SUFFIX") == LEGACY_ALL
    assert all(hasattr(vm, name) for name in vm.__all__)


@pytest.mark.intended_change
def test_rule071_staging_suffix_is_exported(vm):
    assert vm.STAGING_SUFFIX == ".importing"
    assert sorted(vm.__all__) == sorted([*LEGACY_ALL, "STAGING_SUFFIX"])


def test_rule070_loading_by_path_has_no_side_effects(nvda):
    del nvda.app_args.configPath

    module = load_module(SOURCE)

    assert module.is_old_addon_installed([addon()]) is True
    assert nvda.addon_queries == 0
    assert nvda.log.calls == []
    assert tree(nvda.config) == {}


def test_rule070_old_voices_dir_joins_the_given_config_path(vm, tmp_path):
    result = vm.old_voices_dir(str(tmp_path))

    assert result == os.path.join(str(tmp_path), "sonata")
    assert tree(tmp_path) == {"config": None}


def test_rule070_old_voices_dir_returns_str_for_a_path_argument(vm, tmp_path):
    result = vm.old_voices_dir(tmp_path)

    assert type(result) is str
    assert result == os.path.join(str(tmp_path), "sonata")


def test_rule070_old_voices_dir_treats_empty_string_as_a_given_path(vm):
    assert vm.old_voices_dir("") == "sonata"


def test_rule070_config_path_default_is_read_at_call_time(vm, nvda, tmp_path):
    assert vm.old_voices_dir() == os.path.join(str(nvda.config), "sonata")

    nvda.app_args.configPath = str(tmp_path / "other")

    assert vm.old_voices_dir() == os.path.join(str(tmp_path / "other"), "sonata")


@pytest.mark.parametrize(
    ("addons", "expected"),
    [
        ([], False),
        ([addon()], True),
        ([addon(isPendingRemove=False)], True),
        ([addon(isPendingRemove=True)], False),
        ([addon(isPendingRemove=None)], True),
        ([addon(isPendingRemove=1)], False),
        ([addon(isDisabled=True)], True),
        ([addon("Sonata_Neural_Voices")], False),
        ([addon("dengjen_neural_voices")], False),
        ([types.SimpleNamespace()], False),
        ([addon("other"), addon()], True),
        ([addon(isPendingRemove=True), addon()], True),
    ],
)
def test_rule070_old_addon_detection(vm, nvda, addons, expected):
    assert vm.is_old_addon_installed(addons) is expected
    assert nvda.addon_queries == 0
    assert nvda.log.calls == []


@pytest.mark.parametrize(
    ("installed", "expected"), [([OLD_ADDON], True), (["other"], False)]
)
def test_rule070_old_addon_detection_defaults_to_available_addons(
    vm, nvda, installed, expected
):
    nvda.addons = [addon(name) for name in installed]

    assert vm.is_old_addon_installed() is expected
    assert nvda.addon_queries == 1
