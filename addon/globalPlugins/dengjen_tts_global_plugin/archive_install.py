"""Install a voice from a local `.tar.gz` or `.tgz` archive (Piper or MeloTTS)."""

import json
import re
import tarfile
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

from dengjen_neural_voices.domain import voice_metadata
from languageHandler import normalizeLanguage
from logHandler import log

from .fs_safety import (
    is_relative_inside,
    member_path,
    merge_into,
    require_safe_member_name,
    require_voice_key,
    restore_stranded_backup,
    staging_dir,
    swap_in,
)

MELOTTS_MODEL_TYPE = "melotts"
PINYIN_UNSUPPORTED_MESSAGE = (
    "This MeloTTS voice needs the pinyin phonemizer (Chinese), which the "
    "bundled dengjen-tts engine does not include."
)
DEFAULT_MAX_ARCHIVE_MEMBERS = 256
DEFAULT_MAX_ARCHIVE_TOTAL_BYTES = 2 * 1024**3
MAX_METADATA_BYTES = 4 * 1024**2

VOICE_INFO_REGEX = re.compile(
    r"(?P<language>[a-z]+(_|-)?([a-z]+)?)(-|_)"
    r"(?P<name>[a-z0-9_]+(\+RT)?)(-|_)"
    r"(?P<quality>(high|medium|low|x-low|x_low))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ArchiveLimits:
    max_members: int
    max_total_bytes: int


DEFAULT_LIMITS = ArchiveLimits(
    DEFAULT_MAX_ARCHIVE_MEMBERS, DEFAULT_MAX_ARCHIVE_TOTAL_BYTES
)


class ArchiveLimitError(ValueError):
    """The archive has more members or more bytes than the install limits allow."""


class ReplaceDeclinedError(Exception):
    """An existing voice would be replaced and nobody confirmed it."""


def _archive_stem(tar_path):
    name = Path(tar_path).name
    for suffix in (".tar.gz", ".tgz"):
        name = name.removesuffix(suffix)
    return name


def _resolve_member_name(names, wanted):
    return next((n for n in names if member_path(n) == member_path(wanted)), None)


def _read_members(tar, limits):
    members, folded, total = {}, set(), 0
    for count, member in enumerate(tar, start=1):
        total += member.size
        if count > limits.max_members or total > limits.max_total_bytes:
            raise ArchiveLimitError(
                "The archive is larger than the install limits allow."
            )
        require_safe_member_name(member.name)
        key = member_path(member.name).casefold()
        if key in folded:
            raise ValueError(
                f"Archive has members that collide on Windows: {member.name!r}"
            )
        folded.add(key)
        members[member.name] = member
    return members


def _read_metadata_bytes(tar, member):
    if member.size > MAX_METADATA_BYTES:
        raise ArchiveLimitError(f"Archive metadata is too large: {member.name!r}")
    return tar.extractfile(member).read()


def _read_json_member(tar, members, name):
    key = None if name is None else _resolve_member_name(members, name)
    if key is None or not members[key].isfile():
        return {}
    raw = _read_metadata_bytes(tar, members[key])
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _extract_files(tar, members, names, folder):
    for name in names:
        tar.extract(members[name], path=folder, set_attrs=False, filter="data")


def _write_sidecar(folder, metadata):
    try:
        voice_metadata.write(folder, metadata)
    except OSError:
        log.exception("Failed to write voice.json sidecar", exc_info=True)


def _voice_key_from_filename(stem):
    """Voice key from a stem like 'en_US-lessac-medium', or None when it does not fit."""
    match = VOICE_INFO_REGEX.match(stem)
    if match is None:
        return None
    info = match.groupdict()
    return "-".join(
        [
            normalizeLanguage(info["language"]),
            info["name"].replace("-", "_"),
            info["quality"].replace("-", "_"),
        ]
    )


def _voice_key_from_config(config):
    """Voice key from a Piper config's language.code, dataset and audio.quality."""
    try:
        language = config["language"]["code"]
        dataset = config["dataset"]
        quality = config["audio"]["quality"]
    except (KeyError, TypeError):
        raise ValueError(
            "Voice config is missing required fields (language.code, dataset, "
            "audio.quality). The archive filename also didn't follow the "
            "<language>-<name>-<quality> convention. Either rename the .onnx "
            "file to follow that convention, or ensure the bundled config "
            "JSON carries those fields."
        )
    return "-".join(
        [
            normalizeLanguage(language),
            str(dataset).replace("-", "_"),
            str(quality).replace("-", "_"),
        ]
    )


def _nested(names):
    return [name for name in names if "/" in member_path(name)]


def _piper_key(tar, members, onnx_files, config_files, tar_path):
    stem = Path(onnx_files[0]).stem if len(onnx_files) == 1 else _archive_stem(tar_path)
    key = _voice_key_from_filename(stem)
    if key is not None:
        return key
    raw = _read_metadata_bytes(tar, members[config_files[0]])
    config = json.loads(raw.decode("utf-8"))
    return _voice_key_from_config(config)


def _piper_metadata(voice_key):
    language, name, _quality = voice_key.split("-")
    return voice_metadata.VoiceMetadata(
        model_type="piper", name=name.replace("+RT", ""), language=language
    )


def _install_piper_archive(tar, members, tar_path, voices_dir):
    files = {n: m for n, m in members.items() if m.isfile()}
    onnx_files = [n for n in files if fnmatch(n, "*.onnx")]
    config_files = [n for n in files if fnmatch(n, "*.json") and not _nested([n])]
    if not (onnx_files and config_files):
        raise FileNotFoundError("Required files not found in archive")
    if _nested(onnx_files):
        raise ValueError("Voice model files must sit at the archive root.")
    voice_key = _piper_key(tar, members, onnx_files, config_files, tar_path)
    require_voice_key(voice_key)
    metadata = _piper_metadata(voice_key)
    wanted = [
        *onnx_files,
        *config_files,
        *(["MODEL_CARD"] if "MODEL_CARD" in members else []),
    ]
    root = Path(voices_dir)
    with staging_dir(root) as staging:
        _extract_files(tar, members, wanted, staging)
        _write_sidecar(staging, metadata)
        merge_into(staging, root / voice_key)
    return voice_key


def _is_root_manifest_candidate(name):
    bare = member_path(name)
    return (
        "/" not in bare
        and bare.endswith(".json")
        and bare != voice_metadata.VOICE_METADATA_FILENAME
    )


def _root_manifest_name(members):
    candidates = [name for name in members if _is_root_manifest_candidate(name)]
    config = _resolve_member_name(candidates, "config.json")
    if config is not None:
        return config
    return candidates[0] if len(candidates) == 1 else None


def _is_nested_melotts_manifest(tar, members, name):
    bare = member_path(name)
    if "/" not in bare or not bare.endswith(".json"):
        return False
    return _read_json_member(tar, members, name).get("model_type") == MELOTTS_MODEL_TYPE


def _reject_nested_melotts_archive(tar, members):
    if any(_is_nested_melotts_manifest(tar, members, name) for name in members):
        raise ValueError(
            "MeloTTS archive members must sit at the archive root; "
            "create the archive from inside the voice folder."
        )


def _melotts_language(manifest, sidecar):
    if sidecar.get("language"):
        return sidecar["language"]
    phonemizer = manifest.get("phonemizer") or {}
    if phonemizer.get("type") == "espeak" and phonemizer.get("voice"):
        return normalizeLanguage(phonemizer["voice"])
    raise ValueError(
        "Cannot determine this MeloTTS voice's language: add a voice.json "
        "with a `language` to the archive."
    )


def _require_model_file(manifest, members):
    model_path = manifest.get("model_path")
    if not isinstance(model_path, str) or not model_path.strip():
        raise ValueError("The MeloTTS manifest needs a `model_path`.")
    if not is_relative_inside(model_path):
        raise ValueError("The MeloTTS `model_path` must stay inside the archive.")
    member = _resolve_member_name(members, model_path)
    if member is None or not members[member].isfile():
        raise ValueError(f"The MeloTTS archive is missing `{model_path}`.")


def _require_replace_allowed(voice_key, target, confirm_replace):
    restore_stranded_backup(target)
    if target.exists() and not (
        confirm_replace is not None and confirm_replace(voice_key)
    ):
        raise ReplaceDeclinedError(
            f"Voice {voice_key} is installed and was not replaced."
        )


def _install_melotts_archive(
    tar, members, manifest, tar_path, voices_dir, confirm_replace
):
    if (manifest.get("phonemizer") or {}).get("type") == "pinyin":
        raise ValueError(PINYIN_UNSUPPORTED_MESSAGE)
    sidecar = _read_json_member(tar, members, voice_metadata.VOICE_METADATA_FILENAME)
    stem = _archive_stem(tar_path)
    language = _melotts_language(manifest, sidecar)
    _require_model_file(manifest, members)
    voice_key = f"{MELOTTS_MODEL_TYPE}-{re.sub(r'\W+', '_', stem, flags=re.ASCII)}"
    root = Path(voices_dir)
    _require_replace_allowed(voice_key, root / voice_key, confirm_replace)
    metadata = voice_metadata.VoiceMetadata(
        model_type=MELOTTS_MODEL_TYPE,
        name=sidecar.get("name") or stem,
        language=language,
        description=sidecar.get("description", ""),
    )
    files = [name for name, member in members.items() if member.isfile()]
    with staging_dir(root) as staging:
        _extract_files(tar, members, files, staging)
        voice_metadata.write(staging, metadata)
        swap_in(staging, root / voice_key)
    return voice_key


def install_archive(tar_path, voices_dir, confirm_replace=None, limits=DEFAULT_LIMITS):
    """Install the voice in `tar_path` and return its key."""
    with tarfile.open(tar_path) as tar:
        members = _read_members(tar, limits)
        root_name = _root_manifest_name(members)
        if root_name is None:
            _reject_nested_melotts_archive(tar, members)
        manifest = _read_json_member(tar, members, root_name)
        if manifest.get("model_type") == MELOTTS_MODEL_TYPE:
            return _install_melotts_archive(
                tar, members, manifest, tar_path, voices_dir, confirm_replace
            )
        return _install_piper_archive(tar, members, tar_path, voices_dir)
