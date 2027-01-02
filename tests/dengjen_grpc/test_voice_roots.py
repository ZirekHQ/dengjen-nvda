"""The helper loads voices from the add-on's voice directory and the folders linked into it."""

import os

import pytest


def launch_environment(vm, world):
    vm.start_grpc_server()
    return world.popen.instances[0].kwargs["env"]


@pytest.fixture
def voices(vm, tmp_path, monkeypatch):
    base = tmp_path / "dengjen"
    monkeypatch.setattr(vm, "DENGJEN_VOICES_BASE_DIR", str(base))
    (base / "voices" / "piper").mkdir(parents=True)
    return base / "voices"


def link(source, target):
    try:
        os.symlink(target, source, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("this account cannot create links")


def folder(path):
    path.mkdir(parents=True)
    return path


def roots(env):
    return env["DENGJEN_GRPC_VOICE_ROOTS"].split(os.pathsep)


def test_a_linked_voice_folder_is_allowed(vm, world, voices, tmp_path):
    outside = folder(tmp_path / "elsewhere" / "amy")
    link(voices / "piper" / "amy", outside)

    env = launch_environment(vm, world)

    assert roots(env) == [str(voices), os.path.realpath(outside)]


def test_a_link_inside_a_linked_folder_is_allowed(vm, world, voices, tmp_path):
    engine = folder(tmp_path / "engine")
    voice = folder(tmp_path / "voice")
    link(voices / "kokoro", engine)
    link(engine / "amy", voice)

    env = launch_environment(vm, world)

    assert roots(env)[1:] == sorted(map(os.path.realpath, [engine, voice]))


def test_a_linked_voice_config_allows_its_folder(vm, world, voices, tmp_path):
    outside = folder(tmp_path / "configs")
    (outside / "amy.onnx.json").write_text("{}")
    voice = folder(voices / "piper" / "amy")
    link(voice / "amy.onnx.json", outside / "amy.onnx.json")

    env = launch_environment(vm, world)

    assert roots(env)[1:] == [os.path.realpath(outside)]


@pytest.mark.parametrize("name", ["model.onnx", "gone", "a" + os.pathsep + "b"])
def test_links_the_helper_cannot_use_add_no_root(vm, world, voices, tmp_path, name):
    target = tmp_path / name
    if name == "model.onnx":
        target.write_text("")
    elif name != "gone":
        target.mkdir()
    link(voices / "piper" / name, target)

    env = launch_environment(vm, world)

    assert "DENGJEN_GRPC_VOICE_ROOTS" not in env


def test_links_that_stay_inside_the_voices_directory_add_no_root(vm, world, voices):
    link(voices / "piper" / "alias", folder(voices / "piper" / "amy"))

    env = launch_environment(vm, world)

    assert "DENGJEN_GRPC_VOICE_ROOTS" not in env


def test_the_helper_is_pointed_at_the_voices_directory(vm, world):
    env = launch_environment(vm, world)
    assert env["DENGJEN_VOICES_DIR"] == os.path.join(
        vm.DENGJEN_VOICES_BASE_DIR, "voices"
    )


@pytest.mark.parametrize(
    "name",
    [
        "DENGJEN_GRPC_VOICES_DIR",
        "DENGJEN_GRPC_VOICES_CATALOGUE_URL",
        "DENGJEN_GRPC_VOICES_FILES_BASE_URL",
        "DENGJEN_GRPC_VOICES_MODEL_TYPE",
        "DENGJEN_GRPC_VOICE_ROOTS",
    ],
)
def test_inherited_voice_settings_do_not_reach_the_helper(vm, world, monkeypatch, name):
    monkeypatch.setenv(name, "elsewhere")
    assert name not in launch_environment(vm, world)


def test_folders_inside_a_linked_folder_add_no_root_of_their_own(
    vm, world, voices, tmp_path
):
    engine = folder(tmp_path / "engine")
    folder(engine / "amy")
    sibling = folder(tmp_path / "engine-two")
    link(voices / "kokoro", engine)
    link(voices / "other", sibling)

    env = launch_environment(vm, world)

    assert sorted(roots(env)[1:]) == sorted(map(os.path.realpath, [engine, sibling]))


def test_a_separator_in_the_voices_path_turns_linked_voices_off(
    vm, world, tmp_path, monkeypatch
):
    base = tmp_path / f"a{os.pathsep}b"
    monkeypatch.setattr(vm, "DENGJEN_VOICES_BASE_DIR", str(base))
    folder(base / "voices")
    link(base / "voices" / "piper", folder(tmp_path / "elsewhere"))

    env = launch_environment(vm, world)

    assert "DENGJEN_GRPC_VOICE_ROOTS" not in env
