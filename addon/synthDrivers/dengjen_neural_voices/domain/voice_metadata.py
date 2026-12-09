"""The addon-owned voice.json sidecar.

Decouples NVDA-facing voice identity (name/language/model_type) from each
`dengjen-tts` model backend's own config format, and from Piper's
`lang-name-quality` directory-name convention -- both of which are owned by
the engine/catalog, not by us. Voices installed before this module existed
have no sidecar; read_or_migrate() falls back to the legacy directory-name
parse `DengjenVoice.from_path` used to do inline, and writes the sidecar so
later reads skip the fallback. read() does the same parse without writing.
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

VOICE_METADATA_FILENAME = "voice.json"


@dataclass(frozen=True)
class VoiceMetadata:
    model_type: str
    name: str
    language: str
    description: str = ""


def write(voice_dir: Path, metadata: VoiceMetadata) -> None:
    (voice_dir / VOICE_METADATA_FILENAME).write_text(
        json.dumps(asdict(metadata)), encoding="utf-8"
    )


def _migrate_legacy_piper_directory_name(voice_dir: Path) -> VoiceMetadata:
    try:
        lang, name, _quality = voice_dir.name.split("-")
    except ValueError:
        raise ValueError(f"Invalid voice path: {voice_dir}")
    return VoiceMetadata(
        model_type="piper", name=name.replace("+RT", ""), language=lang
    )


def _parse_sidecar(text: str) -> VoiceMetadata:
    data = json.loads(text)
    if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
        raise ValueError("voice.json fields must all be strings")
    return VoiceMetadata(**data)


def _read_sidecar(voice_dir: Path) -> VoiceMetadata | None:
    sidecar_path = voice_dir / VOICE_METADATA_FILENAME
    if not sidecar_path.exists():
        return None
    try:
        return _parse_sidecar(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return None


def read(voice_dir: Path) -> VoiceMetadata:
    """Return the voice's metadata without writing to the folder.

    Raises ValueError when the folder has no usable sidecar and its name is not a
    legacy voice name.
    """
    found = _read_sidecar(voice_dir)
    if found is not None:
        return found
    return _migrate_legacy_piper_directory_name(voice_dir)


def read_or_migrate(voice_dir: Path) -> VoiceMetadata:
    found = _read_sidecar(voice_dir)
    if found is not None:
        return found

    metadata = _migrate_legacy_piper_directory_name(voice_dir)
    try:
        write(voice_dir, metadata)
    except OSError:
        pass
    return metadata
