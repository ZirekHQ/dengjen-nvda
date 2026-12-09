"""Installs the fakes in sys.modules and loads the old file or the new package."""

import builtins
import importlib.util
import inspect
import os
import sys
import types
from pathlib import Path

from fakes import Action, Executor, Log, Menu, make_synth, make_wx, tr

HERE = Path(__file__).resolve().parent
LEGACY_ADDON = Path(
    os.environ.get("GP_INIT_LEGACY") or HERE.parents[4] / "legacy/dengjen-nvda/addon"
)
NEW_DIR = Path(os.environ.get("GP_INIT_IMPL_DIR") or HERE.parent / "main")
GP_DIR = LEGACY_ADDON / "globalPlugins/dengjen_tts_global_plugin"
SYNTH_DIR = LEGACY_ADDON / "synthDrivers/dengjen_neural_voices"

PKG = "dengjen_tts_global_plugin"
SYNTH_PKG = "dengjen_neural_voices"


def _existing(path):
    if not path.is_file():
        raise FileNotFoundError(f"required source is missing: {path}")
    return path


class ProfileManager:
    """Scripted profiles; applying them is the real legacy `apply_profile_dict`."""

    def __init__(self, real_apply):
        self.profiles = {}
        self.lookups = []
        self.applied = []
        self.lookup_error = None
        self._real_apply = real_apply

    def get_profile(self, exe_name):
        self.lookups.append(exe_name)
        if self.lookup_error:
            raise self.lookup_error
        return dict(self.profiles.get(exe_name, {}))

    def apply_profile_dict(self, profile, synth_driver):
        self.applied.append(dict(profile))
        return self._real_apply(self, profile, synth_driver)


class Env:
    """What one test can seed and observe."""

    def __init__(self):
        self.log = Log()
        self.core_action = Action()
        self.executor = Executor()
        self.tray = Menu()
        self.preferences = Menu()
        self.app_args = types.SimpleNamespace(secure=False)
        self.main_frame = types.SimpleNamespace(
            sysTrayIcon=types.SimpleNamespace(
                menu=self.tray, preferencesMenu=self.preferences
            )
        )
        self.synth = None
        self.nvda_language = "fr_FR"
        self.installed = []
        self.catalog = []
        self.catalog_error = None
        self.config = {}
        self.timers, self.pending, self.modals = [], [], []
        self.spoken, self.feedback, self.backends, self.loads = [], [], [], []
        self.managers, self.profile_dialogs, self.local_installs = [], [], []
        self.manager_error = self.profile_dialog_error = self.modal_error = None
        self.exports = {}
        self.module = None
        self.profile_manager = None

    def use_synth(self, **settings):
        self.synth = make_synth(**settings)
        return self.synth

    def plugin(self):
        return self.module.GlobalPlugin()

    def start_nvda(self):
        self.core_action.notify()

    def run_voice_check(self):
        self.start_nvda()
        self.timers[-1].fire()

    def run_pending(self):
        pending, self.pending = self.pending, []
        for function, args in pending:
            function(*args)

    def finish_catalog_read(self):
        self.executor.run()
        self.run_pending()

    def offer_check(self):
        self.run_voice_check()
        self.finish_catalog_read()

    def run_modal(self, dialog, callback=None):
        if self.modal_error:
            raise self.modal_error
        self.modals.append((dialog, callback))

    def answer(self, retval):
        _, callback = self.modals[-1]
        callback(retval)

    def focus(self, plugin, app_name):
        app = types.SimpleNamespace(appName=app_name)
        self.focus_object(plugin, types.SimpleNamespace(appModule=app))

    def focus_object(self, plugin, obj):
        calls = []
        plugin.event_gainFocus(obj, lambda: calls.append("next"))
        assert calls == ["next"]


def _stub(monkeypatch, name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    monkeypatch.setitem(sys.modules, name, module)
    parent, _, child = name.rpartition(".")
    if parent in sys.modules and parent != PKG:
        setattr(sys.modules[parent], child, module)
    return module


def _init_translation():
    # NVDA installs the add-on's `_` into the calling module only.
    inspect.currentframe().f_back.f_globals["_"] = tr


def _stub_nvda(monkeypatch, env):
    monkeypatch.setattr(builtins, "_", lambda text: f"core:{text}", raising=False)
    monkeypatch.setitem(sys.modules, "wx", make_wx(env))
    _stub(monkeypatch, "addonHandler", initTranslation=_init_translation)
    _stub(monkeypatch, "core", postNvdaStartup=env.core_action)
    _stub(monkeypatch, "logHandler", log=env.log)
    _stub(monkeypatch, "globalVars", appArgs=env.app_args)
    base = type("GlobalPlugin", (), {})
    _stub(monkeypatch, "globalPluginHandler", GlobalPlugin=base)
    _stub(monkeypatch, "synthDriverHandler", getSynth=lambda: env.synth)
    _stub(monkeypatch, "languageHandler", getLanguage=lambda: env.nvda_language)
    _stub(monkeypatch, "ui", message=lambda text: env.spoken.append(text))
    _stub(monkeypatch, "tones", beep=lambda hz, ms: env.spoken.append(("beep", hz, ms)))
    _stub(
        monkeypatch,
        "gui",
        mainFrame=env.main_frame,
        runScriptModalDialog=env.run_modal,
    )


def _real_apply(monkeypatch, env):
    """Borrow the real method; its module needs only `config` and `configobj` to import."""
    _stub(monkeypatch, "config", conf={"speech": {}})
    _stub(monkeypatch, "configobj", ConfigObj=lambda *args, **kwargs: {})
    path = _existing(SYNTH_DIR / "domain/app_profiles.py")
    spec = importlib.util.spec_from_file_location("gp_real_app_profiles", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env.log.records.clear()
    return module.AppProfileManager.apply_profile_dict


def _speech_system(env):
    def load_all(backend):
        env.loads.append(backend)
        return iter(env.installed)

    return type(
        "DengjenTextToSpeechSystem",
        (),
        {"load_all_voices_from_nvda_config_dir": staticmethod(load_all)},
    )


def _backend(env):
    class DengjenGrpcBackend:
        def __init__(self):
            env.backends.append(self)

    return DengjenGrpcBackend


def _stub_synth_package(monkeypatch, env):
    env.exports = {
        "DENGJEN_VOICES_DIR": "/fake/dengjen/voices",
        "DengjenTextToSpeechSystem": _speech_system(env),
        "aio": types.ModuleType("aio"),
        "helpers": types.ModuleType("helpers"),
        "voice_migration": types.ModuleType("voice_migration"),
    }
    _stub(monkeypatch, SYNTH_PKG, __path__=[], **env.exports)
    for name in ("domain", "adapters", "adapters.nvda"):
        _stub(monkeypatch, f"{SYNTH_PKG}.{name}", __path__=[])
    env.exports["DengjenGrpcBackend"] = _backend(env)
    _stub(
        monkeypatch,
        f"{SYNTH_PKG}.adapters.dengjen_grpc",
        DengjenGrpcBackend=env.exports["DengjenGrpcBackend"],
    )
    _stub(monkeypatch, f"{SYNTH_PKG}._config", DengjenConfig=env.config)
    env.profile_manager = ProfileManager(_real_apply(monkeypatch, env))
    for name in ("domain.app_profiles", "adapters.nvda.profile_store"):
        _stub(
            monkeypatch,
            f"{SYNTH_PKG}.{name}",
            app_profile_manager=env.profile_manager,
        )


def _dialog_siblings(env):
    def voice_manager_dialog(initial_language=None):
        if env.manager_error:
            raise env.manager_error
        env.managers.append(types.SimpleNamespace(initial_language=initial_language))
        return env.managers[-1]

    def profile_dialog():
        if env.profile_dialog_error:
            raise env.profile_dialog_error
        env.profile_dialogs.append(object())
        return env.profile_dialogs[-1]

    return {
        "voice_manager": {
            "DengjenVoiceManagerDialog": voice_manager_dialog,
            "install_voice_from_local_file": lambda on_installed=None: (
                env.local_installs.append(on_installed)
            ),
        },
        "profile_dialog": {"DengjenAppProfileDialog": profile_dialog},
    }


def _service_siblings(env):
    def get_local_catalog():
        if env.catalog_error:
            raise env.catalog_error
        return env.catalog

    return {
        "download_infra": {"THREAD_POOL_EXECUTOR": env.executor},
        "voice_download": {"get_local_catalog": get_local_catalog},
        "feedback": {
            "open_bug_report": lambda: env.feedback.append("bug"),
            "open_feature_request": lambda: env.feedback.append("feature"),
        },
    }


def _exec_module(monkeypatch, name, path, search=None):
    spec = importlib.util.spec_from_file_location(
        name, path, submodule_search_locations=search
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def purge():
    for name in list(sys.modules):
        if name.split(".")[0] in (PKG, SYNTH_PKG):
            del sys.modules[name]


def load(monkeypatch, env, target):
    folder = {"old": GP_DIR, "new": NEW_DIR}[target]
    entry = _existing(folder / "__init__.py")
    logic = _existing(GP_DIR / "language_offer_logic.py")
    purge()
    _stub_nvda(monkeypatch, env)
    _stub_synth_package(monkeypatch, env)
    for name, attrs in {**_dialog_siblings(env), **_service_siblings(env)}.items():
        _stub(monkeypatch, f"{PKG}.{name}", **attrs)
    _exec_module(monkeypatch, f"{PKG}.language_offer_logic", logic)
    env.module = _exec_module(monkeypatch, PKG, entry, search=[str(folder)])
    return env
