"""Real wxPython, stubbed NVDA, a fake profile manager, and drivers for the two dialogs."""

import builtins
import importlib
import os
import sys
import types
from pathlib import Path

import wx

HERE = Path(__file__).resolve().parent
LEGACY_ADDON = Path(
    os.environ.get("PROFILE_DIALOG_LEGACY")
    or HERE.parents[4] / "legacy/dengjen-nvda/addon"
)
NEW_DIR = Path(os.environ.get("PROFILE_DIALOG_IMPL") or HERE.parent / "main")
GP_DIR = LEGACY_ADDON / "globalPlugins/dengjen_tts_global_plugin"
SYNTH_DIRS = {
    "legacy": LEGACY_ADDON / "synthDrivers/dengjen_neural_voices",
    "new": Path(
        os.environ.get("PROFILE_DIALOG_SYNTH")
        or HERE.parents[4] / "addon/synthDrivers/dengjen_neural_voices"
    ),
}

PKG = "pd_pkg"
SYNTH_PKG = "dengjen_neural_voices"
MANAGER_MODULES = {
    "legacy": f"{SYNTH_PKG}.domain.app_profiles",
    "new": f"{SYNTH_PKG}.adapters.nvda.profile_store",
}


class FakeProfileManager:
    """set/get/delete/list with the real manager's merge and name rules."""

    def __init__(self):
        self.profiles = {}
        self.calls = []

    @staticmethod
    def _key(exe_name):
        name = exe_name.lower()
        return name if name and not name.startswith("__") else None

    def get_profile(self, exe_name):
        return dict(self.profiles.get(self._key(exe_name), {}))

    def set_profile(self, exe_name, **settings):
        self.calls.append(("set", exe_name, settings))
        key = self._key(exe_name)
        if key is None:
            return
        merged = {**self.profiles.get(key, {}), **settings}
        self.profiles[key] = {k: v for k, v in merged.items() if v is not None}

    def delete_profile(self, exe_name):
        self.calls.append(("delete", exe_name))
        self.profiles.pop(self._key(exe_name), None)

    def list_profiles(self):
        return sorted((name, dict(data)) for name, data in self.profiles.items())


class Env:
    """What one test can seed and observe."""

    def __init__(self, config_path):
        self.config_path = Path(config_path)
        self.piper_dir = self.config_path / "dengjen/voices/piper"
        self.kokoro_dir = self.config_path / "dengjen/voices/kokoro"
        self.manager = FakeProfileManager()
        self.synth = None
        self.boxes = []
        self.box_result = wx.OK
        self.modals = []
        self.frame = None
        self.module = None

    def use_dengjen_voices(self, *voice_ids, name="dengjen_neural_voices"):
        self.synth = types.SimpleNamespace(
            name=name, availableVoices={v: object() for v in voice_ids}
        )

    def message_box(self, message, caption="", style=wx.OK, parent=None):
        self.boxes.append((message, caption, style, parent))
        return self.box_result

    def run_modal(self, dialog, callback=None):
        self.modals.append((dialog, callback))

    def edit_dialog(self, exe_name="", profile=None):
        return self.module.DengjenEditProfileDialog(
            self.frame, exe_name=exe_name, profile=profile
        )

    def list_dialog(self, profiles=None):
        self.manager.profiles.update(profiles or {})
        return self.module.DengjenAppProfileDialog()


def _stub(monkeypatch, name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    monkeypatch.setitem(sys.modules, name, module)
    return module


def _package(monkeypatch, name, *folders):
    _stub(monkeypatch, name, __path__=[str(f) for f in folders])


def purge():
    for name in list(sys.modules):
        if name.split(".")[0] in (PKG, SYNTH_PKG):
            del sys.modules[name]


def _stub_nvda(monkeypatch, env):
    monkeypatch.setattr(builtins, "_", lambda text: text, raising=False)
    _stub(monkeypatch, "addonHandler", initTranslation=lambda: None)
    _stub(
        monkeypatch,
        "gui",
        mainFrame=env.frame,
        messageBox=env.message_box,
        runScriptModalDialog=env.run_modal,
    )
    _stub(monkeypatch, "synthDriverHandler", getSynth=lambda: env.synth)
    log = types.SimpleNamespace(exception=lambda *args, **kwargs: None)
    _stub(monkeypatch, "logHandler", log=log)
    app_args = types.SimpleNamespace(configPath=str(env.config_path), secure=False)
    _stub(monkeypatch, "globalVars", appArgs=app_args)


def _stub_synth_package(monkeypatch, env, kind):
    """Each implementation gets the synth package it ships with.

    Only the manager's home for this implementation exists, so a wrong import fails.
    """
    synth_dir = SYNTH_DIRS[kind]
    _package(monkeypatch, SYNTH_PKG, synth_dir)
    _package(monkeypatch, f"{SYNTH_PKG}.domain", synth_dir / "domain")
    _package(monkeypatch, f"{SYNTH_PKG}.adapters", synth_dir / "adapters")
    _package(monkeypatch, f"{SYNTH_PKG}.adapters.nvda", synth_dir / "adapters/nvda")
    if kind == "new":
        _stub(monkeypatch, MANAGER_MODULES["legacy"])
    _stub(monkeypatch, MANAGER_MODULES[kind], app_profile_manager=env.manager)


def load(monkeypatch, env, kind):
    impl_dir = GP_DIR if kind == "legacy" else NEW_DIR
    if not (impl_dir / "profile_dialog.py").is_file():
        raise FileNotFoundError(f"no profile_dialog.py in {impl_dir}")
    purge()
    monkeypatch.setattr(sys, "path", list(sys.path))
    _stub_nvda(monkeypatch, env)
    _stub_synth_package(monkeypatch, env, kind)
    # GP_DIR second: components and sized_controls are not part of the rewrite.
    _package(monkeypatch, PKG, impl_dir, GP_DIR)
    return importlib.import_module(f"{PKG}.profile_dialog")


def fire(control, binder):
    event = wx.CommandEvent(binder.typeId, control.GetId())
    event.SetEventObject(control)
    control.GetEventHandler().ProcessEvent(event)


def click(button):
    fire(button, wx.EVT_BUTTON)


def activate_item(list_ctrl, index=0):
    event = wx.ListEvent(wx.EVT_LIST_ITEM_ACTIVATED.typeId, list_ctrl.GetId())
    event.SetEventObject(list_ctrl)
    event.SetIndex(index)
    list_ctrl.GetEventHandler().ProcessEvent(event)


def button(dialog, ident):
    return wx.Window.FindWindowById(ident, dialog)


def closes(dialog, ident):
    """Press a dialog button. True when wx then hid the dialog."""
    # A modeless wx dialog is hidden on accept or cancel but gets no return code.
    dialog.Show()
    click(button(dialog, ident))
    return not dialog.IsShown()


def press_ok(dialog):
    """Press OK. True when the event was passed on and the dialog accepted it."""
    return closes(dialog, wx.ID_OK)


def fill(dialog, name=None, voice=None, rate=None, volume=None, pitch=None):
    texts = (
        (dialog.exe_ctrl, name),
        (dialog.rate_ctrl, rate),
        (dialog.volume_ctrl, volume),
        (dialog.pitch_ctrl, pitch),
    )
    for ctrl, value in texts:
        if value is not None:
            ctrl.SetValue(value)
    if voice is not None:
        dialog.voice_choice.SetSelection(dialog.voice_choice.GetStrings().index(voice))


def submit(env, **values):
    """Fill the opened edit dialog and press OK; as NVDA does, call back only if it closed."""
    dialog, callback = env.modals[-1]
    fill(dialog, **values)
    accepted = press_ok(dialog)
    if accepted:
        callback(wx.ID_OK)
    return accepted


def cancel(env, **values):
    dialog, callback = env.modals[-1]
    fill(dialog, **values)
    callback(wx.ID_CANCEL)


def rows(list_ctrl):
    return [
        tuple(list_ctrl.GetItemText(i, col) for col in range(3))
        for i in range(list_ctrl.GetItemCount())
    ]


def voices(dialog):
    return list(dialog.voice_choice.GetStrings())
