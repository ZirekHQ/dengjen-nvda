# Copyright (c) 2023 Musharraf Omer
# This file is covered by the GNU General Public License.

"""The add-on's entries in the NVDA tray menus."""

import addonHandler
import gui
import wx
from logHandler import log

addonHandler.initTranslation()


def _append(menu, label, help_text, handler):
    item = menu.Append(wx.ID_ANY, label, help_text)
    gui.mainFrame.sysTrayIcon.menu.Bind(wx.EVT_MENU, handler, item)
    return item


def _add_manager_item(on_manager):
    return _append(
        gui.mainFrame.sysTrayIcon.menu,
        _("Dengjen &voice manager..."),
        _("Open the voice manager to preview, install or download dengjen voices"),
        on_manager,
    )


def _add_profiles_item(on_app_profiles):
    """Return None when NVDA has no preferences menu."""
    tray = gui.mainFrame.sysTrayIcon
    if not hasattr(tray, "preferencesMenu"):
        return None
    item = tray.preferencesMenu.Append(
        wx.ID_ANY,
        _("Dengjen app &profiles..."),
        _("Configure per-application Dengjen voice profiles"),
    )
    tray.preferencesMenu.Bind(wx.EVT_MENU, on_app_profiles, item)
    return item


def _add_feedback_submenu(on_report_bug, on_request_feature):
    feedback_menu = wx.Menu()
    _append(
        feedback_menu,
        _("Report a &bug..."),
        _("Open a pre-filled bug report for this add-on in your browser"),
        on_report_bug,
    )
    _append(
        feedback_menu,
        _("Request a &feature..."),
        _("Open a pre-filled feature request for this add-on in your browser"),
        on_request_feature,
    )
    return gui.mainFrame.sysTrayIcon.menu.AppendSubMenu(
        feedback_menu,
        _("Send &feedback"),
        _("Report a bug or request a feature for this add-on"),
    )


def _destroy(menu_name, item, failure_message):
    try:
        getattr(gui.mainFrame.sysTrayIcon, menu_name).DestroyItem(item)
    except Exception:
        log.debug(failure_message, exc_info=True)


class TrayMenu:
    """Adds the menu entries on construction; ``remove`` takes them away."""

    def __init__(self, on_manager, on_app_profiles, on_report_bug, on_request_feature):
        self._manager_item = _add_manager_item(on_manager)
        self._profiles_item = _add_profiles_item(on_app_profiles)
        self._feedback_item = _add_feedback_submenu(on_report_bug, on_request_feature)

    def remove(self) -> None:
        """A failure to remove one entry is logged and does not stop the others."""
        _destroy("menu", self._manager_item, "Failed to remove the Dengjen menu item")
        if self._profiles_item is not None and hasattr(
            gui.mainFrame.sysTrayIcon, "preferencesMenu"
        ):
            _destroy(
                "preferencesMenu",
                self._profiles_item,
                "Failed to remove the Dengjen profile menu item",
            )
        _destroy(
            "menu", self._feedback_item, "Failed to remove the Dengjen feedback menu"
        )
