"""Voice manager facade: the names the rest of the global plugin imports."""

from . import DengjenGrpcBackend
from .voice_manager_dialog import DengjenVoiceManagerDialog
from .voice_manager_installed_panel import InstalledDengjenVoicesPanel
from .voice_manager_kokoro_panel import KokoroVoicesPanel
from .voice_manager_local_install import install_voice_from_local_file
from .voice_manager_online_panel import OnlinePiperVoicesPanel
from .voice_manager_preview import play_remote_mp3

__all__ = [
    "DengjenGrpcBackend",
    "DengjenVoiceManagerDialog",
    "InstalledDengjenVoicesPanel",
    "KokoroVoicesPanel",
    "OnlinePiperVoicesPanel",
    "install_voice_from_local_file",
    "play_remote_mp3",
]
