# SPDX-License-Identifier: GPL-3.0-or-later
"""Default keys of Penguin, below whatever the user chose in the setup.

The PDK ships a klayoutrc with its own keys, for example L for Text. KLayout
runs neither action when two of them share a key, so none may be used twice.
"""
import pya

CONFIG = "key-bindings"
MOVED = "penguin-via-key"  # Set once the former default has been replaced
VIA = "@secrets.via"
_ROOTS = ("file_menu", "edit_menu", "view_menu", "bookmark_menu", "display_menu", "zoom_menu", "tools_menu",
          "macros_menu", "help_menu", "@secrets", "@toolbar")


def _stored():
    return pya.AbstractMenu.unpack_key_binding(pya.Application.instance().get_config(CONFIG) or "")


def shortcuts():
    """Every key in use, with the menu items it belongs to."""
    menu, used = pya.MainWindow.instance().menu(), {}

    def walk(root):
        for item in menu.items(root):
            if menu.is_menu(item):
                walk(item)
            elif key := menu.action(item).effective_shortcut():
                used.setdefault(key, []).append(item)

    for root in _ROOTS:
        walk(root)
    return used


def insert(position, name, action, key):
    """Add a menu item. KLayout applied the stored keys before this item existed."""
    menu = pya.MainWindow.instance().menu()
    action.default_shortcut = key
    menu.insert_item(position, name, action)
    path = position.rpartition(".")[0] + "." + name
    if chosen := _stored().get(path):
        action.shortcut = chosen


def via():
    """V places a via, as in the dock and in KiCad, instead of O.

    The setup dialog stores the default O like a choice of the user. Replace it
    once. An O that is set after that is a choice. So is any other key.
    """
    app = pya.Application.instance()
    action = pya.MainWindow.instance().menu().action(VIA)
    stored = _stored()
    taken = [item for item in shortcuts().get("V", []) if item != VIA]
    if taken or action is None:
        return  # The user has given V to something else.
    action.default_shortcut = "V"
    if app.get_config(MOVED) == "true":
        return
    if stored.get(VIA) == "O":
        stored[VIA] = ""
        app.set_config(CONFIG, pya.AbstractMenu.pack_key_binding(stored))
    app.set_config(MOVED, "true")


def install():
    # A shortcut the user chose in the setup still wins over these defaults.
    pya.MainWindow.instance().menu().action("edit_menu.redo").default_shortcut = "Ctrl+Shift+Z"
    via()
