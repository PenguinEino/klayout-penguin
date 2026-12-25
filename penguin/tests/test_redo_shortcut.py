# SPDX-License-Identifier: GPL-3.0-or-later
"""Redo answers Ctrl+Shift+Z (Cmd+Shift+Z on a Mac), and a user binding still wins."""
import unittest

import pya

from penguin import ui  # noqa: F401  The dock sets the default when it is installed.

app, qt = pya.QApplication, pya.Qt
window = pya.MainWindow.instance()
REDO, KEY = "edit_menu.redo", "Ctrl+Shift+Z"


def settle():
    for _ in range(4):
        app.processEvents()


def shortcuts():
    menu, used = window.menu(), {}

    def walk(root):
        for item in menu.items(root):
            if menu.is_menu(item):
                walk(item)
            elif key := menu.action(item).effective_shortcut():
                used.setdefault(key, []).append(item)

    for root in ("file_menu", "edit_menu", "view_menu", "bookmark_menu", "display_menu", "tools_menu",
                 "macros_menu", "help_menu", "@secrets", "@toolbar"):
        walk(root)
    return used


class RedoShortcut(unittest.TestCase):
    def test_key_is_only_redo(self):
        used = shortcuts()
        self.assertEqual(used[KEY], [REDO])
        self.assertNotIn(REDO, used.get("Ctrl+Y", []))
        self.assertIn("edit_menu.undo", used["Ctrl+Z"])

    def test_user_binding_wins(self):
        action = window.menu().action(REDO)
        self.addCleanup(setattr, action, "shortcut", "")
        action.shortcut = "Ctrl+Y"
        self.assertEqual(action.effective_shortcut(), "Ctrl+Y")

    def test_menu_shows_and_runs_it(self):
        window.show()
        cv = window.create_layout(1)
        self.addCleanup(window.close_current_view)
        view, ly = window.current_view(), cv.layout()
        top = ly.create_cell("TOP")
        cv.cell = top
        shapes = top.shapes(ly.layer(1, 0))
        view.transaction("box")
        shapes.insert(pya.Box(0, 0, 1000, 1000))
        view.commit()
        window.menu().action("edit_menu.undo").trigger()
        settle()
        self.assertEqual(shapes.size(), 0)
        redo = next(a for a in window.findChildren()
                    if isinstance(a, pya.QAction_Native) and a.shortcut.toString() == KEY)
        redo.trigger()
        settle()
        self.assertEqual(shapes.size(), 1)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RedoShortcut)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Redo shortcut failed")
