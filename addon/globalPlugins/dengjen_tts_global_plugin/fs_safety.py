"""Path containment, staged installs and atomic writes under the voices folder."""

import os
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath


def is_relative_inside(path_text):
    posix, windows = PurePosixPath(path_text), PureWindowsPath(path_text)
    return not (
        posix.is_absolute()
        or windows.root
        or windows.drive
        or ".." in posix.parts
        or ".." in windows.parts
    )


def require_contained_path(path_text):
    if not path_text or not is_relative_inside(path_text):
        raise ValueError(f"Path escapes its folder: {path_text!r}")


def require_voice_key(key):
    is_single_component = (
        PurePosixPath(key).name == key and PureWindowsPath(key).name == key
    )
    if not (key and is_single_component and is_relative_inside(key)):
        raise ValueError(f"Voice key resolves outside the voices directory: {key!r}")


_RESERVED_STEMS = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{n}" for n in range(1, 10)}
    | {f"LPT{n}" for n in range(1, 10)}
)


def _is_unsafe_component(part):
    stem = part.split(".")[0].rstrip(" ").upper()
    return (
        stem in _RESERVED_STEMS
        or ":" in part
        or part.endswith((".", " "))
        or any(ord(ch) < 32 for ch in part)
    )


def member_path(name):
    """An archive member name with `/` separators and no empty or `.` parts.

    `..` parts are kept.
    """
    parts = name.replace("\\", "/").split("/")
    return "/".join(part for part in parts if part not in ("", "."))


def require_safe_member_name(name):
    """Reject archive member names that Windows treats as devices, streams or other files."""
    if any(_is_unsafe_component(part) for part in member_path(name).split("/") if part):
        raise ValueError(f"Unsafe archive member name: {name!r}")


@contextmanager
def staging_dir(root):
    """A scratch folder beside `root`, outside voice listing, that is always removed."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    staging = root.with_name(f".staging_{uuid.uuid4().hex}")
    # Not mkdtemp: on Windows its owner-only permissions would follow the installed voice.
    staging.mkdir()
    try:
        yield staging
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def merge_into(staging, target):
    """Publish a finished staging folder atomically; files in `target` that the staging lacks stay."""
    restore_stranded_backup(target)
    if target.exists():
        shutil.copytree(
            target, staging, dirs_exist_ok=True, copy_function=_copy_if_absent
        )
        swap_in(staging, target)
    else:
        staging.rename(target)


def write_text_atomic(dst: Path, content: str) -> None:
    """Atomically write UTF-8 `content` to `dst` via a same-directory temp file."""
    tmp = dst.with_name(f".{dst.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _copy_if_absent(src, dst):
    if not Path(dst).exists():
        shutil.copy2(src, dst)


def _backup_of(target):
    root = target.parent
    return root.with_name(f".previous_{root.name}_{target.name}")


def restore_stranded_backup(target):
    """Bring back the voice an interrupted swap left only under its backup name."""
    backup = _backup_of(target)
    if backup.exists() and not target.exists():
        backup.rename(target)


def swap_in(staging, target):
    """Replace `target` with `staging`, restoring the old folder if the rename fails."""
    restore_stranded_backup(target)
    backup = _backup_of(target)
    shutil.rmtree(backup, ignore_errors=True)
    if target.exists():
        target.rename(backup)
    try:
        staging.rename(target)
    except OSError:
        if backup.exists():
            backup.rename(target)
        raise
    shutil.rmtree(backup, ignore_errors=True)
