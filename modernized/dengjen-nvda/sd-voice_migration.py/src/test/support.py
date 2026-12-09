import importlib.util
import os
import shutil
import types
from pathlib import Path

OLD_ADDON = "sonata_neural_voices"
SKIPPED_MESSAGE = "Skipping voices migration: sonata_neural_voices is still installed"


def load_module(source):
    """The way installTasks.py loads it: by path, never put in sys.modules."""
    spec = importlib.util.spec_from_file_location("_dengjen_voice_migration", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def addon(name=OLD_ADDON, **attrs):
    return types.SimpleNamespace(name=name, **attrs)


def old_piper(config):
    return config / "sonata" / "voices" / "piper"


def new_piper(config):
    return config / "dengjen" / "voices" / "piper"


def write(path, data=b"data"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def write_voice(voices_dir, key, data=b"model"):
    write(voices_dir / key / "model.onnx", data)
    return voices_dir / key


def tree(root):
    """Relative posix path to file bytes, or None for a folder."""
    found = {}
    for current, dirs, files in os.walk(root):
        for name in dirs:
            found[Path(current, name).relative_to(root).as_posix()] = None
        for name in files:
            path = Path(current, name)
            found[path.relative_to(root).as_posix()] = path.read_bytes()
    return found


def copied_message(config, count):
    source = os.path.join(str(config), "sonata", "voices", "piper")
    return f"Copied {count} voice(s) from {source}"


def _folders(config):
    return os.path.join(str(config), "sonata"), os.path.join(str(config), "dengjen")


def migrated_message(config):
    old, new = _folders(config)
    return f"Migrated voices from {old} to {new}"


def left_in_place_message(config):
    old, new = _folders(config)
    return f"Voices in {old} already exist in {new}; left in place"


def failed_message(config):
    old, new = _folders(config)
    return f"Could not migrate voices from {old} to {new}"


def fail_copy(monkeypatch, key, error):
    """copytree of voice `key` leaves a half-written destination and raises."""
    real = shutil.copytree

    def copytree(src, dst, *args, **kwargs):
        if os.path.basename(os.fspath(src)) != key:
            return real(src, dst, *args, **kwargs)
        os.makedirs(dst)
        Path(dst, "partial.bin").write_bytes(b"half")
        raise error

    monkeypatch.setattr(shutil, "copytree", copytree)


def fail_rename(monkeypatch, source_name, error):
    """os.rename raises for a source with this base name. Returns the attempts."""
    real = os.rename
    attempts = []

    def rename(src, dst, *args, **kwargs):
        attempts.append((os.fspath(src), os.fspath(dst)))
        if os.path.basename(os.fspath(src)) == source_name:
            raise error
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "rename", rename)
    return attempts


def fail_every_rename(monkeypatch, error):
    attempts = []

    def rename(src, dst, *args, **kwargs):
        attempts.append((os.fspath(src), os.fspath(dst)))
        raise error

    monkeypatch.setattr(os, "rename", rename)
    return attempts


def fail_import_of(monkeypatch, step, key, error):
    if step == "copytree":
        fail_copy(monkeypatch, key, error)
    else:
        fail_rename(monkeypatch, f"{key}.importing", error)


def make_dangling_link(link, target):
    """A junction on Windows (needs no privilege), a symlink elsewhere."""
    target.mkdir()
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)
    target.rmdir()
