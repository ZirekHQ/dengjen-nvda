from site_scons.site_tools.NVDATool.typings import (
    AddonInfo,
    BrailleTables,
    SymbolDictionaries,
)
from site_scons.site_tools.NVDATool.utils import _

addon_info = AddonInfo(
    addon_name="dengjen_neural_voices",
    addon_summary=_("Dengjen Neural Voices"),
    addon_description=_(
        """Adds fast, local neural text-to-speech voices to NVDA. Provides a synthesizer driver for Piper voice models via the dengjen engine, together with a voice manager for downloading and installing voices."""
    ),
    addon_version="4.3.0",
    addon_changelog=_(
        "Updated the speech engine to Dengjen 6.0.1. "
        "Added a setting for the pause between sentences. "
        "The add-on now restarts its speech helper and reloads its voices if the helper stops."
    ),
    addon_author="Musharraf Omer (original) <ibnomer2011@hotmail.com>, Ali Ustek (maintainer) <13117393+austek@users.noreply.github.com>",
    addon_url="https://github.com/zirekhq/dengjen-nvda",
    addon_sourceURL="https://github.com/zirekhq/dengjen-nvda",
    addon_docFileName="readme.html",
    addon_minimumNVDAVersion="2026.1",
    addon_lastTestedNVDAVersion="2026.3.3",
    addon_updateChannel=None,
    addon_license="GPL 2",
    addon_licenseURL="https://www.gnu.org/licenses/old-licenses/gpl-2.0.html",
)

pythonSources: list[str] = [
    "addon/globalPlugins/*/*.py",
    "addon/synthDrivers/*/*.*",
    "addon/synthDrivers/*/domain/*.py",
    "addon/synthDrivers/*/ports/*.py",
    "addon/synthDrivers/*/adapters/*.py",
    "addon/synthDrivers/*/adapters/*/*.py",
]

i18nSources: list[str] = pythonSources + ["buildVars.py", "addon/installTasks.py"]

excludedFiles: list[str] = [
    "_cygrpc/private_key_signing/*.cc",
    "_cygrpc/private_key_signing/*.h",
    "protobuf/internal/_parameterized.py",
    "protobuf/internal/testing_refleaks.py",
]

baseLanguage: str = "en"

markdownExtensions: list[str] = []

brailleTables: BrailleTables = {}
symbolDictionaries: SymbolDictionaries = {}
