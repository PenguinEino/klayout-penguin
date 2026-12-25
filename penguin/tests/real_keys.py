# SPDX-License-Identifier: GPL-3.0-or-later
"""Press keys through Qt's own input path, as the keyboard does.

QApplication.sendEvent() skips the shortcuts of the menus. qt_handleKeyEvent()
first offers ShortcutOverride, then runs the shortcut, then sends KeyPress.
"""
import ctypes
import os
from pathlib import Path
import sys

import pya

app, qt, window = pya.QApplication, pya.Qt, pya.MainWindow.instance()


def _library():
    """The QtGui that KLayout has loaded already. PyDLL: the events come back into Python."""
    if sys.platform != "darwin":
        names = (line.split()[-1] for line in Path("/proc/self/maps").read_text().splitlines())
        return ctypes.PyDLL(next(n for n in names if Path(n).name.startswith("libQt6Gui.so")))
    dyld = ctypes.CDLL(None)
    dyld._dyld_get_image_name.restype = ctypes.c_char_p
    names = (dyld._dyld_get_image_name(i).decode() for i in range(dyld._dyld_image_count()))
    return ctypes.PyDLL(next(n for n in names if n.endswith("/QtGui")))


class _String(ctypes.Structure):
    """QString of Qt 6 on borrowed text."""
    _fields_ = [("data", ctypes.c_void_p), ("text", ctypes.c_void_p), ("size", ctypes.c_ssize_t)]


_gui = _library()
_focus = _gui._ZN15QGuiApplication11focusWindowEv
_focus.restype = ctypes.c_void_p
_send = _gui._Z17qt_handleKeyEventP7QWindowN6QEvent4TypeEi6QFlagsIN2Qt16KeyboardModifierEERK7QStringbt
_send.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(_String),
                  ctypes.c_bool, ctypes.c_ushort]
_send.restype = None
SHIFT, CONTROL = 0x02000000, 0x04000000


def settle():
    for _ in range(4):
        app.processEvents()


def press(key, mods=0, text=""):
    """Key down and up, each in the window that has the focus by then. "text" is what a line edit inserts.

    The key may close its window. Offscreen no window manager gives the focus to the next one.
    """
    code = ord(key) if isinstance(key, str) else int(key)
    # Menu shortcuts and widgets of KLayout look at the code, not at the text.
    units = ctypes.create_string_buffer(text.encode("utf-16-le") + b"\0")
    string = _String(None, ctypes.cast(units, ctypes.c_void_p) if text else None, len(text))
    for kind in (6, 7):  # QEvent::KeyPress, KeyRelease
        if not _focus():
            window.activateWindow()
            settle()
        target = _focus()
        assert target, "No window has the focus"
        _send(target, kind, code, mods, ctypes.byref(string), False, 1)
        settle()


class Fired:
    """The menu actions that ran."""
    def __init__(self):
        self.names = []
        self.actions, rest = [], [window]
        while rest:
            for child in rest.pop().children():
                rest.append(child)
                if isinstance(child, pya.QAction_Native):
                    self.actions.append(child)
        for action in self.actions:
            action.triggered += lambda *_, text=action.text: self.names.append(text.replace("&", ""))

    def during(self, run, *args):
        self.names = []
        run(*args)
        return self.names


def pdk_config():
    """The settings that the PDK ships. KLayout reads them on every start."""
    return Path(os.environ["PDK_ROOT"], os.environ["PDK"], "libs.tech/klayout/klayoutrc")
