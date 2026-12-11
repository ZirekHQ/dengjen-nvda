"""Fake wx, NVDA objects and add-on siblings that record what the plugin does."""

import types
import weakref
from concurrent.futures import Future


def tr(text):
    """What the add-on's own translation catalog returns in these tests."""
    return f"tr:{text}"


class MenuItem:
    def __init__(self, ident, label, help_text, submenu=None):
        self.ident = ident
        self.label = label
        self.help = help_text
        self.submenu = submenu


class Menu:
    def __init__(self):
        self.items = []
        self.bindings = []
        self.destroyed = []
        self.failing = []

    def Append(self, ident, label="", helpString=""):
        item = MenuItem(ident, label, helpString)
        self.items.append(item)
        return item

    def AppendSubMenu(self, submenu, label, help=""):
        item = MenuItem(-1, label, help, submenu)
        self.items.append(item)
        return item

    def Bind(self, event, handler, source=None):
        self.bindings.append((event, handler, source))

    def DestroyItem(self, item):
        if item in self.failing:
            raise RuntimeError("menu item already gone")
        self.items.remove(item)
        self.destroyed.append(item)

    def choose(self, item):
        assert item not in self.destroyed, "menu item was removed"
        [handler] = [h for _, h, source in self.bindings if source is item]
        handler(object())


class MessageDialog:
    def __init__(self, parent, message, caption="", style=0):
        self.parent = parent
        self.message = message
        self.caption = caption
        self.style = style
        self.labels = None

    def SetYesNoCancelLabels(self, yes, no, cancel):
        self.labels = (yes, no, cancel)
        return True


class Timer:
    def __init__(self, milliseconds, function, *args):
        self.milliseconds = milliseconds
        self.stop_calls = 0
        self._call = lambda: function(*args)
        self._running = True

    def IsRunning(self):
        return self._running

    def Stop(self):
        self.stop_calls += 1
        self._running = False

    def fire(self):
        assert self._running, "timer is not running"
        self._running = False
        self._call()


class Action:
    """NVDA extension points keep only weak references to their handlers."""

    def __init__(self):
        self._refs = []
        self.failing = False

    def register(self, handler):
        if handler in self.handlers():
            return
        ref = weakref.WeakMethod if hasattr(handler, "__self__") else weakref.ref
        self._refs.append(ref(handler))

    def unregister(self, handler):
        if self.failing:
            raise RuntimeError("cannot unregister")
        self._refs = [r for r in self._refs if r() != handler]

    def handlers(self):
        return [handler for r in self._refs if (handler := r()) is not None]

    def notify(self):
        for handler in self.handlers():
            handler()


class Executor:
    def __init__(self):
        self.queued = []

    def submit(self, function, *args, **kwargs):
        future = Future()
        self.queued.append((future, lambda: function(*args, **kwargs)))
        return future

    def run(self):
        queued, self.queued = self.queued, []
        for future, call in queued:
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(call())
            except Exception as error:
                future.set_exception(error)


class Log:
    def __init__(self):
        self.records = []

    def __getattr__(self, level):
        if level.startswith("__"):
            raise AttributeError(level)
        return lambda message, *args, **kwargs: self.records.append((level, message))

    def messages(self, level):
        return [message for kind, message in self.records if kind == level]


class Synth:
    """Records every setting written to it. `__init__` doubles as NVDA's reload."""

    def __init__(self):
        self.__dict__.setdefault("events", []).append("init")

    def __setattr__(self, key, value):
        self.events.append((key, value))
        super().__setattr__(key, value)

    def terminate(self):
        self.events.append("terminate")


def make_synth(synth_name="dengjen_neural_voices", cls=Synth, **settings):
    synth = cls()
    defaults = {
        "voice": "amy",
        "variant": "standard",
        "rate": 50,
        "volume": 90,
        "pitch": 40,
    }
    synth.__dict__.update({"name": synth_name, **defaults, **settings})
    synth.events.clear()
    return synth


def installed_voice(language):
    return types.SimpleNamespace(language=language)


def catalog_voice(family):
    return types.SimpleNamespace(language=types.SimpleNamespace(family=family))


def make_wx(env):
    wx = types.ModuleType("wx")
    wx.__dict__.update(
        ID_ANY=-1,
        ID_OK=5100,
        ID_CANCEL=5101,
        ID_YES=5103,
        ID_NO=5104,
        YES_NO=0x0A,
        CANCEL=0x10,
        OK=0x04,
        ICON_WARNING=0x100,
        ICON_ERROR=0x200,
        ICON_QUESTION=0x400,
        EVT_MENU=object(),
        Menu=Menu,
        MenuItem=MenuItem,
        MessageDialog=MessageDialog,
        Event=object,
        CommandEvent=object,
    )

    def call_later(milliseconds, function, *args):
        env.timers.append(Timer(milliseconds, function, *args))
        return env.timers[-1]

    wx.CallLater = call_later
    wx.CallAfter = lambda function, *args: env.pending.append((function, args))
    return wx
