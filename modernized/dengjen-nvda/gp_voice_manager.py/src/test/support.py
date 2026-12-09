"""Fakes for voice_manager tests. NVDA/wx base classes are plain recording classes, never mocks."""

import builtins
import collections
import contextlib
import importlib
import importlib.util
import os
import sys
import types
from pathlib import Path

PKG = "vm_pkg"
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
LEGACY_GP = REPO / "legacy/dengjen-nvda/addon/globalPlugins/dengjen_tts_global_plugin"
NEW_DIR = Path(os.environ.get("VOICE_MANAGER_IMPL") or HERE.parents[0] / "main")

VOICES_DIR = "/fake/nvda/dengjen-voices"
HOME_DIR = "/home/fake"
YES, OK, NO, CANCEL = 2, 4, 8, 16
YES_NO = YES | NO
ICON_WARNING, ICON_ERROR, ICON_QUESTION, ICON_INFORMATION = 256, 512, 1024, 2048
ID_OK, ID_CANCEL = 5100, 5101
LIST_STATE_FOCUSED = 1
FD_OPEN = 1
SND_PURGE, SND_FILENAME = 64, 131072

Box = collections.namedtuple("Box", "message caption style parent")


class RecordingLog:
    def __init__(self):
        self.records = []

    def __getattr__(self, name):
        if name in ("debug", "info", "warning", "error", "exception"):

            def write(msg, *args, **kwargs):
                self.records.append((name, msg, kwargs))

            return write
        raise AttributeError(name)

    def at(self, level):
        return [r for r in self.records if r[0] == level]


LOG = RecordingLog()


class Lang:
    def __init__(self, code, family, name_english, description):
        self.code, self.family = code, family
        self.name_english, self.description = name_english, description

    def __eq__(self, other):
        return isinstance(other, Lang) and self.code == other.code

    def __hash__(self):
        return hash(self.code)

    def __repr__(self):
        return f"Lang({self.code})"


class FakeFuture:
    def __init__(self, result=None, exc=None):
        self._result, self._exc, self.callbacks = result, exc, []

    def result(self):
        if self._exc is not None:
            raise self._exc
        return self._result

    def exception(self):
        return self._exc

    def add_done_callback(self, fn):
        self.callbacks.append(fn)

    def complete(self):
        for fn in self.callbacks:
            fn(self)


class State:
    def reset(self):
        self.boxes = []
        self.texts = []
        self.box_results = []
        self.after_calls = []
        self.modal_calls = []
        self.synth = FakeSynth("dengjen_neural_voices", "")
        self.installed_voices = []
        self.load_calls = []
        self.importable = []
        self.copy_result = []
        self.copy_calls = 0
        self.install_calls = []
        self.install_behavior = lambda filepath, voices_dir, **kw: "en_US-lessac-medium"
        self.available_calls = []
        self.snak_dialogs = []
        self.downloaders = []
        self.threaded = []
        self.thread_future = None
        self.http_calls = []
        self.http_response = FakeHttpResponse()
        self.decode_calls = []
        self.wav_calls = []
        self.sound_calls = []
        self.file_dialogs = []
        self.kokoro = FakeCatalog("kokoro")
        self.dictionary = FakeCatalog("dictionary")
        self.catalogs = [FakeCatalog("melotts"), self.kokoro]


STATE = State()


class Widget:
    def __init__(self, *args, **kwargs):
        self.fx_args, self.fx_kwargs = args, kwargs
        self.fx_parent = args[0] if args else kwargs.get("parent")
        self.fx_enabled, self.fx_shown = True, True
        self.fx_binds, self.fx_calls = [], []
        self.fx_layouts, self.fx_sizer_type = 0, None

    @property
    def Parent(self):
        return self.fx_parent

    def Enable(self, flag=True):
        self.fx_enabled = bool(flag)

    def Disable(self):
        self.fx_enabled = False

    def Show(self, flag=True):
        self.fx_shown = bool(flag)

    def Hide(self):
        self.fx_shown = False

    def Layout(self):
        self.fx_layouts += 1

    def SetSizerType(self, kind):
        self.fx_sizer_type = kind

    def SetSizerProps(self, **kwargs):
        self.fx_calls.append(("SetSizerProps", kwargs))

    def SetFocus(self):
        self.fx_calls.append(("SetFocus",))

    def Bind(self, event, handler, source=None):
        self.fx_binds.append((event, handler, source))

    def SetSize(self, size):
        self.fx_calls.append(("SetSize", size))

    def CenterOnScreen(self):
        self.fx_calls.append(("CenterOnScreen",))


class Labelled(Widget):
    def __init__(self, parent, ident, label="", *rest, **kwargs):
        super().__init__(parent, ident, label, *rest, **kwargs)
        self.fx_label = label

    def SetLabel(self, label):
        self.fx_label = label

    def GetLabel(self):
        return self.fx_label


class StaticText(Labelled):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        STATE.texts.append(self.fx_label)


class Choice(Widget):
    def __init__(self, *args, choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fx_items, self.fx_selection = list(choices), -1

    def SetItems(self, items):
        self.fx_items, self.fx_selection = list(items), -1

    def SetSelection(self, index):
        self.fx_selection = index

    def GetSelection(self):
        return self.fx_selection


class Notebook(Widget):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fx_pages, self.fx_selection = [], 0

    def AddPage(self, panel, label):
        self.fx_pages.append((label, panel))

    def GetPage(self, index):
        return self.fx_pages[index][1]

    def GetPageCount(self):
        return len(self.fx_pages)

    def ChangeSelection(self, index):
        self.fx_selection = index

    def GetCurrentPage(self):
        return self.GetPage(self.fx_selection)


class ButtonSizer:
    def __init__(self):
        self.buttons = []

    def AddButton(self, button):
        self.buttons.append(button)

    def Realize(self):
        self.fx_realized = True


class FileDialog(Widget):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.fx_path = ""
        STATE.file_dialogs.append(self)

    def GetPath(self):
        return self.fx_path


class SizedPanel(Widget):
    pass


class SimpleDialog(Widget):
    def __init__(self, parent, title, **kwargs):
        super().__init__(parent, title=title, **kwargs)
        self.fx_title = title
        self.addControls(self)
        self.fx_button_sizer = self.getButtons(self)


class ColumnDefn:
    def __init__(self, title, align, width, getter):
        self.title, self.align, self.width, self.getter = title, align, width, getter


class ImmutableObjectListView(Widget):
    def __init__(self, *args, columns=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.columns, self.objects, self.selected = list(columns), [], None
        self.set_calls = []

    def set_objects(self, objects, set_focus=False):
        self.objects = list(objects)
        self.set_calls.append((list(objects), set_focus))

    def get_selected(self):
        return self.selected

    def set_focused_item(self, index):
        self.fx_calls.append(("set_focused_item", index))

    def EnsureVisible(self, index):
        self.fx_calls.append(("EnsureVisible", index))

    def Select(self, index):
        self.fx_calls.append(("Select", index))

    def SetItemState(self, index, state, mask):
        self.fx_calls.append(("SetItemState", index, state, mask))


class AsyncSnakDialog:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        STATE.snak_dialogs.append(self)


class FakeSynth:
    def __init__(self, name=None, voice=None):
        if hasattr(self, "calls"):
            self.calls.append("__init__")
            return
        self.calls, self.name, self.voice = [], name, voice

    def terminate(self):
        self.calls.append("terminate")


class FakeCatalog:
    def __init__(self, model_type):
        self.model_type, self.installed, self.install_calls = model_type, False, []

    def is_installed(self):
        return self.installed

    def install(self, *callbacks):
        self.install_calls.append(callbacks)


class FakeHttpResponse:
    def __init__(self, body=b"MP3DATA", error=None):
        self.body, self.error = body, error

    def raise_for_status(self):
        if self.error is not None:
            raise self.error


class FakeDownloader:
    def __init__(self, kind, voice, success_callback):
        self.kind, self.voice, self.success_callback = kind, voice, success_callback
        self.downloaded = False
        STATE.downloaders.append(self)

    def download(self):
        self.downloaded = True


class ReplaceDeclinedError(Exception):
    pass


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod


def _call_after(fn, *args, **kwargs):
    STATE.after_calls.append((fn, args))
    fn(*args, **kwargs)


def _message_box(message, caption="", style=OK, parent=None):
    STATE.boxes.append(Box(message, caption, style, parent))
    return STATE.box_results.pop(0) if STATE.box_results else OK


def _decode(body, nchannels, sample_rate):
    STATE.decode_calls.append((body, nchannels, sample_rate))
    return "DECODED"


def _wav_write_file(path, decoded):
    STATE.wav_calls.append((path, decoded, os.path.isdir(os.path.dirname(path))))


def _play_sound(sound, flags):
    STATE.sound_calls.append((sound, flags))


def install_stubs():
    STATE.reset()
    builtins._ = lambda text: text
    _module("addonHandler", initTranslation=lambda: setattr(builtins, "_", lambda t: t))
    _module(
        "gui",
        mainFrame="MAIN_FRAME",
        messageBox=_message_box,
        runScriptModalDialog=lambda dialog, callback: STATE.modal_calls.append(
            (dialog, callback)
        ),
    )
    _module("synthDriverHandler", getSynth=lambda: STATE.synth)
    wx = _module(
        "wx",
        __path__=[],
        YES=YES,
        NO=NO,
        OK=OK,
        CANCEL=CANCEL,
        YES_NO=YES_NO,
        ICON_WARNING=ICON_WARNING,
        ICON_ERROR=ICON_ERROR,
        ICON_QUESTION=ICON_QUESTION,
        ICON_INFORMATION=ICON_INFORMATION,
        ID_OK=ID_OK,
        ID_CANCEL=ID_CANCEL,
        FD_OPEN=FD_OPEN,
        LIST_STATE_FOCUSED=LIST_STATE_FOCUSED,
        EVT_BUTTON="EVT_BUTTON",
        EVT_CHOICE="EVT_CHOICE",
        EVT_LIST_ITEM_SELECTED="EVT_LIST_ITEM_SELECTED",
        EVT_NOTEBOOK_PAGE_CHANGED="EVT_NOTEBOOK_PAGE_CHANGED",
        CallAfter=_call_after,
        GetUserHome=lambda: HOME_DIR,
        StaticText=StaticText,
        Button=Labelled,
        Choice=Choice,
        Notebook=Notebook,
        FileDialog=FileDialog,
        StdDialogButtonSizer=ButtonSizer,
    )
    wx.adv = _module("wx.adv", CommandLinkButton=Labelled)
    _module("logHandler", log=LOG)
    _module(
        "winsound",
        PlaySound=_play_sound,
        SND_PURGE=SND_PURGE,
        SND_FILENAME=SND_FILENAME,
    )
    _module("miniaudio", decode=_decode, wav_write_file=_wav_write_file)


def _load_file(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _build_package(impl_dir):
    for name in [n for n in sys.modules if n == PKG or n.startswith(PKG + ".")]:
        del sys.modules[name]
    pkg = _module(PKG, __path__=[str(impl_dir)])
    pkg.DENGJEN_VOICES_DIR = VOICES_DIR
    pkg.DengjenGrpcBackend = FakeBackend

    class FakeTTS:
        @staticmethod
        def load_all_voices_from_nvda_config_dir(backend):
            STATE.load_calls.append(backend)
            return iter(list(STATE.installed_voices))

    pkg.DengjenTextToSpeechSystem = FakeTTS
    pkg.aio = _module(f"{PKG}.aio", call_threaded=_call_threaded)
    pkg.download_infra = _module(
        f"{PKG}.download_infra",
        THREAD_POOL_EXECUTOR="POOL",
        get_with_cert_fallback=_http_get,
    )
    pkg.helpers = _module(
        f"{PKG}.helpers", import_bundled_library=contextlib.nullcontext
    )
    pkg.japanese_dictionary_download = _module(
        f"{PKG}.japanese_dictionary_download",
        EXPECTED_SIZE=31_000_000,
        JapaneseDictionaryCatalog=lambda: STATE.dictionary,
    )
    pkg.model_catalog = _module(
        f"{PKG}.model_catalog", AVAILABLE_CATALOGS=STATE.catalogs
    )
    pkg.voice_download = _module(
        f"{PKG}.voice_download",
        ReplaceDeclinedError=ReplaceDeclinedError,
        install_voice_from_tar_archive=_install_archive,
        get_available_voices=_get_available_voices,
        PiperVoiceDownloader=lambda voice, success_callback: FakeDownloader(
            "std", voice, success_callback
        ),
        PiperRTVoiceDownloader=lambda voice, success_callback: FakeDownloader(
            "rt", voice, success_callback
        ),
    )
    pkg.voice_migration = _module(
        f"{PKG}.voice_migration",
        importable_voice_keys=lambda: list(STATE.importable),
        copy_voices_from_old_dir=_copy_voices,
    )
    _module(
        f"{PKG}.components",
        AsyncSnakDialog=AsyncSnakDialog,
        ColumnDefn=ColumnDefn,
        ImmutableObjectListView=ImmutableObjectListView,
        SimpleDialog=SimpleDialog,
        make_sized_static_box=lambda parent, title: Widget(parent, title),
    )
    _module(f"{PKG}.sized_controls", SizedPanel=SizedPanel)
    return pkg


class FakeBackend:
    pass


def _call_threaded(fn):
    def wrapper(*args):
        STATE.threaded.append((fn, args))
        return STATE.thread_future

    return wrapper


def _http_get(url):
    STATE.http_calls.append(url)
    return STATE.http_response


def _install_archive(filepath, voices_dir, **kwargs):
    STATE.install_calls.append((filepath, voices_dir, kwargs))
    return STATE.install_behavior(filepath, voices_dir, **kwargs)


def _get_available_voices(force_online=False):
    STATE.available_calls.append(force_online)
    return ["VOICES"]


def _copy_voices():
    STATE.copy_calls += 1
    if isinstance(STATE.copy_result, BaseException):
        raise STATE.copy_result
    return list(STATE.copy_result)


class Impl:
    """Module-like view: public names of voice_manager plus `logic` (voice_manager_logic)."""

    def __init__(self, name, voice_manager, logic):
        self.name, self.voice_manager, self.logic = name, voice_manager, logic

    def __getattr__(self, attr):
        return getattr(self.voice_manager, attr)


def _load(name, impl_dir):
    if not (Path(impl_dir) / "voice_manager.py").is_file():
        raise FileNotFoundError(f"no voice_manager.py in {impl_dir}")
    _build_package(impl_dir)
    vm = importlib.import_module(f"{PKG}.voice_manager")
    return Impl(name, vm, importlib.import_module(f"{PKG}.voice_manager_logic"))


def load_legacy():
    return _load("legacy", LEGACY_GP)


def load_new():
    return _load("new", NEW_DIR)


def reset():
    STATE.reset()
    LOG.records.clear()


class Event:
    def __init__(self, selection=0):
        self.selection = selection

    def GetSelection(self):
        return self.selection


def find_bind(owner, event, label=None, source=None):
    for ev, handler, src in owner.fx_binds:
        if ev != event:
            continue
        if source is not None and src is source:
            return handler
        if label is not None and getattr(src, "fx_label", None) == label:
            return handler
    raise AssertionError(f"no {event} binding for {label or source}")


def click(owner, label):
    find_bind(owner, "EVT_BUTTON", label=label)(Event())


def installed_voice(
    key,
    location="/fake/voices/x",
    name="amy",
    variant="medium",
    language="en_US",
    quality="medium",
):
    return types.SimpleNamespace(
        key=key,
        name=name,
        variant=variant,
        location=str(location),
        language=language,
        properties={"quality": quality},
    )


def online_voice(
    key,
    language,
    name="amy",
    quality="medium",
    num_speakers=1,
    speakers=None,
    std_installed=False,
    has_rt=False,
    fast_installed=False,
):
    voice = types.SimpleNamespace(
        key=key,
        name=name,
        quality=quality,
        language=language,
        num_speakers=num_speakers,
        speaker_id_map=speakers or {},
        standard_variant_installed=std_installed,
        has_rt_variant=has_rt,
        fast_variant_installed=fast_installed,
        preview_requests=[],
    )

    def preview_url(speaker_idx=0):
        voice.preview_requests.append(speaker_idx)
        return f"https://example.invalid/{key}_{speaker_idx}.mp3"

    voice.get_preview_url = preview_url
    return voice
