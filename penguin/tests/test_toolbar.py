# SPDX-License-Identifier: GPL-3.0-or-later
"""The buttons of Penguin in the toolbar and its place in the bottom line (#536).

Synthetic Qt input, offscreen.
"""
import base64
import sys
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_via as via
from penguin import bottom_line, editor, toolbar, tour, ui, verify, wording

panel, window, gui = ui.panel, via.window, via.gui
qt = pya.Qt
ROW = ["Schematic", "Place", "DRC", "LVS", "Assist"]
LONG = "とても長い理由の文です。A long word and more of them. " * 12


def child(widget, name):
    return next(w for w in widget.children() if w is not None and w.objectName == name)


def report(drc, lvs, **more):
    return dict(dict(drc_count=drc, lvs_match=lvs, port_error="", source_sha256="0" if lvs is not None else None), **more)


class Bar(unittest.TestCase):
    def setUp(self):
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        panel.timer.stop()  # Its tick would change the texts below.
        self.addCleanup(panel.timer.start, ui.BEAT)
        self.addCleanup(setattr, panel.details, "checked", panel.details.checked)
        panel.details.checked = False
        window.resize(1400, 960)
        window.show()
        if window.current_view() is None:
            window.create_layout(editor.PROCESS.name, 1)
            self.addCleanup(window.close_current_view)
        gui.settle()

    def buttons(self):
        """The tool buttons on display, from left to right."""
        found = [w for w in child(window, "toolbar").children()
                 if w is not None and w.inherits("QToolButton") and w.isVisible() and w.text]
        return sorted(found, key=lambda w: w.x)

    def titles(self, path):
        menu = window.menu()
        return [menu.action(item).title for item in menu.items(path) if not menu.is_separator(item)]

    def groups(self, path):
        """The titles between the separators."""
        menu, found = window.menu(), [[]]
        for item in menu.items(path):
            if menu.is_separator(item):
                found.append([])
            else:
                found[-1].append(menu.action(item).title)
        return found

    def test_row(self):
        """Right of the technology, after a separator, and drawn like the stock buttons."""
        menu = window.menu()
        items = menu.items("@toolbar")
        self.assertTrue(menu.is_separator(items[-6]) and items[-7].endswith("technology_selector"), items)
        self.assertEqual([menu.action(i).title for i in items[-5:]], ROW)
        shown = self.buttons()
        self.assertEqual([w.text for w in shown[-5:]], ROW)
        move = next(w for w in shown if w.text == "Move")
        for button in shown[-5:]:
            self.assertEqual((button.height, button.y, button.toolButtonStyle, button.autoRaise),
                             (move.height, move.y, move.toolButtonStyle, move.autoRaise), button.text)
            self.assertEqual((button.iconSize.width, button.iconSize.height), (move.iconSize.width, move.iconSize.height))
            self.assertFalse(button.icon.isNull())
            self.assertLessEqual(button.x + button.width, button.parentWidget().width, button.text)
            self.assertTrue(button.toolTip)

    def test_icons(self):
        """24 px, twice as fine for a Retina display, and not the picture of another button."""
        seen = set()
        for title in ROW:
            for suffix, size in (("", 24), ("@2x", 48)):
                image = pya.QImage(str(toolbar.ICONS / f"{title.lower()}_24px{suffix}.png"))
                self.assertEqual((image.width(), image.height()), (size, size), title)
                self.assertTrue(image.hasAlphaChannel())
                self.assertEqual(image.pixelColor(0, 0).alpha, 0, title)  # The bar shows behind it.
                seen.add(tuple(image.pixel(x, y) for y in range(size) for x in range(size)))
        self.assertEqual(len(seen), 2 * len(ROW))

    def test_menus(self):
        self.assertEqual(self.groups("@toolbar.penguin_schematic"),
                         [["Open .sch…", "Attach…", "Update", "Open in Xschem"], ["Edit cell…", "Export…", "Submission check"]])
        *aids, guide = self.groups("@toolbar.penguin_assist")
        self.assertEqual(aids, [list(editor.CHOICES), ["Smart snap", "Flight lines", "Details"]])
        self.assertIn(guide, [[text] for text in tour.TEXTS["menu"]])  # In the language of the start.
        self.assertEqual(self.titles("tools_menu.penguin"),
                         ["Protect edits", panel.on_save.box.text, "Open saved results…", "Demo"])

    def test_no_dock(self):
        """No window beside the canvas, and no button elsewhere."""
        self.assertFalse([w for w in pya.QApplication.allWidgets() if w.objectName == "PenguinTR1um"])
        self.assertFalse(panel.widget.isVisible())
        menu = window.menu()
        for path in ("edit_menu.mode_menu.penguin", "@toolbar.penguin", "penguin_dock"):
            self.assertIsNone(menu.action(path))
        docks = {w.objectName for w in window.children() if w is not None and w.inherits("QDockWidget") and w.isVisible()}
        self.assertFalse([name for name in docks if "enguin" in name], docks)

    def test_press_opens_the_list(self):
        """Schematic and Assist open below the button, wherever it is pressed."""
        for title, first in (("Schematic", "Open .sch…"), ("Assist", editor.CHOICES[0])):
            seen = []

            def look():
                popup = pya.QApplication.activePopupWidget()
                if popup:
                    seen.append([a.text for a in popup.actions()][0])
                    popup.close()

            timer = pya.QTimer(window)
            timer.singleShot = True
            timer.timeout += look
            timer.start(100)
            panel.toolbar.button(title).click()
            self.assertEqual(seen, [first], title)

    def test_mode(self):
        """One of the four, as before in the list of the dock."""
        self.addCleanup(panel.set_mode, panel.mode.currentText)
        for mode in reversed(editor.CHOICES):
            panel.buttons[mode].click()
            self.assertEqual(panel.mode.currentText, mode)
            self.assertEqual([m for m in editor.CHOICES if panel.buttons[m].checked], [mode])
            panel.buttons[mode].click()  # Again: it stays.
            self.assertEqual([m for m in editor.CHOICES if panel.buttons[m].checked], [mode])

    def test_marks(self):
        """The check mark and the choice are the same thing."""
        for name, box in (("Smart snap", panel.snap), ("Flight lines", panel.lines_on), ("Details", panel.details),
                          ("Protect edits", panel.protected), (panel.on_save.box.text, panel.on_save.box)):
            self.addCleanup(setattr, box, "checked", box.checked)
            for _ in range(2):
                before = box.checked
                panel.buttons[name].click()
                self.assertEqual((box.checked, panel.buttons[name].checked), (not before,) * 2, name)
            box.checked = not before  # Also from elsewhere, e.g. the key A.
            self.assertEqual(panel.buttons[name].checked, not before, name)

    def test_kept_choices(self):
        """What is ticked is ticked again after the next start."""
        app = pya.Application.instance()
        for name, box, key, first in (("Smart snap", panel.snap, "penguin-smart-snap", True),
                                      ("Flight lines", panel.lines_on, "penguin-flight-lines", True),
                                      ("Details", panel.details, "penguin-details", False)):
            self.assertEqual(ui.check("First start", first, key + "-new").checked, first)
            self.addCleanup(setattr, box, "checked", box.checked)
            box.checked = first
            panel.buttons[name].click()
            self.assertEqual(ui.check("Next start", first, key).checked, not first)
            panel.buttons[name].click()
            self.assertEqual(ui.check("Next start", not first, key).checked, first)
        self.assertTrue(app.get_config("penguin-smart-snap"))

    def test_grey(self):
        """Without a layout only what opens one. Without a schematic nothing that needs it."""
        names = ("Attach", "Edit cell…", "Export", "Update", "Xschem", "Place", "DRC", "LVS", "Submission check")
        with patch.object(panel, "window", wraps=window) as api:
            api.current_view.side_effect = lambda: None
            panel.toolbar.show()
            self.assertEqual([n for n in names if panel.buttons[n].enabled], [])
            self.assertTrue(panel.buttons["Open .sch"].enabled and panel.buttons["Demo"].enabled)
        cv = window.create_layout(editor.PROCESS.name, 1)
        self.addCleanup(window.close_current_view)
        cv.cell = cv.layout().create_cell("PLAIN")
        panel.tick()
        self.assertEqual([n for n in names if not panel.buttons[n].enabled], [])  # A press says what is missing.
        panel.attach()
        panel.tick()
        self.assertEqual([n for n in names if not panel.buttons[n].enabled], ["Update", "Xschem", "Place", "LVS"])
        self.assertIn("no schematic", panel.buttons["LVS"].action.tool_tip)
        panel.buttons["LVS"].click()
        self.assertFalse(panel.job)

    def test_verdict(self):
        """A dash for what did not run. Only both together can look like a pass."""
        for text, value in (("DRC — · LVS —", None), ("DRC 0 · LVS —", report(0, None)), ("DRC 3 · LVS —", report(3, None)),
                            ("DRC — · LVS match", report(None, True)), ("DRC — · LVS mismatch", report(None, False)),
                            ("DRC 0 · LVS match", report(0, True)), ("DRC 2 · LVS mismatch", report(2, False)),
                            ("DRC 0 · LVS blocked", report(0, False, port_error="Label")),
                            ("DRC 0 · LVS match · Mask 4", report(0, True, submission=dict(mask_count=4, checks=[]))),
                            ("Name 1 · DRC 0 · LVS — · Mask 0",
                             report(0, None, submission=dict(mask_count=0, checks=[dict(ok=False), dict(ok=True)])))):
            self.assertEqual(verify.short(value), text)
            with patch.object(panel, "report", value):
                panel.bottom.show()
                self.assertEqual(panel.bottom.verdict.text, text)  # Not cut.
        panel.bottom.show()
        self.assertEqual(panel.bottom.verdict.text, "DRC — · LVS —")

    def test_verdict_in_view(self):
        """The result needs no scrolling, not even on a low or narrow window (#274)."""
        panel.say("A × B", True)
        self.addCleanup(panel.say, "")
        for size in ((1500, 1000), (1500, 700), (1100, 700)):
            window.resize(*size)
            gui.settle()
            for widget in (panel.bottom.message, panel.bottom.verdict):
                self.assertTrue(widget.isVisible())
                seen = widget.visibleRegion().boundingRect()
                self.assertEqual((seen.width, seen.height), (widget.width, widget.height), size)
                self.assertGreater(widget.height, 12)
            right = panel.bottom.verdict.mapTo(window, pya.QPoint(panel.bottom.verdict.width, 0)).x
            self.assertGreater(right, window.width - 40)

    def test_nothing_moves_the_canvas(self):
        """Not a long text, a verdict, a held or grey button, nor a check mark."""
        view = window.current_view()
        self.addCleanup(panel.say, "")
        self.addCleanup(panel.toolbar.show)
        seen = {}

        def look(name):
            panel.bottom.show()
            gui.settle()
            seen[name] = (view.widget().width, view.widget().height, window.statusBar.height, child(window, "toolbar").height,
                          panel.bottom.verdict.width, *(w.x for w in self.buttons()))

        panel.say("")
        look("nothing")
        for text in ("INV", LONG):
            panel.say(text)
            look(text[:9])
            panel.say(text, True)
            look(text[:9] + " refused")
        with patch.object(panel, "report", report(999, False, submission=dict(mask_count=999, checks=[dict(ok=False)]))):
            look("widest verdict")
        for name in ("DRC", "LVS", "Place"):
            panel.buttons[name].show(enabled=False)
            look(name + " grey")
            panel.buttons[name].show(enabled=True, checked=True, tip=LONG)
            look(name + " held")
        self.assertEqual(len(set(seen.values())), 1, seen)

    def test_canvas_of_the_other_suites(self):
        """They point at pixels, so the canvas has one size, on macOS and with penguin/linux/mac_layout.py."""
        window.resize(1500, 900)
        gui.settle()
        canvas = window.current_view().widget()
        others = {w.objectName: (w.width, w.height) for w in pya.QApplication.allWidgets() if w.isVisible() and w.objectName
                  and any(map(w.inherits, ("QDockWidget", "QMenuBar", "QStatusBar", "QTabBar")))
                  or w.objectName in ("toolbar", "main_frame")}
        self.assertEqual((canvas.width, canvas.height), (1154, 764), others)

    def test_width_of_the_old_dock(self):
        """Qt gives the room of the dock of earlier versions to the list of layers. The canvas gets it, once."""
        app = pya.Application.instance()
        for key in ("window-state", "penguin-dock-gone"):
            self.addCleanup(app.set_config, key, app.get_config(key))
        self.addCleanup(window.restoreState, window.saveState())
        canvas = window.current_view().widget()
        width = canvas.width
        old, wide = pya.QDockWidget("Penguin", window), pya.QLabel("Dock")
        old.objectName = "PenguinTR1um"
        wide.setMinimumWidth(290)
        old.setWidget(wide)
        window.addDockWidget(qt.RightDockWidgetArea, old)
        old.show()
        gui.settle()
        state = window.saveState()
        old._destroy()
        for gone, expected in (("", True), ("true", False)):
            window.restoreState(state)
            gui.settle()
            self.assertLess(canvas.width, width - 100)
            app.set_config("window-state", base64.b64encode(state).decode())
            app.set_config("penguin-dock-gone", gone)
            time.sleep(.3)  # As Panel does, see ``starting``.
            gui.settle()
            ui.close_gap(window)
            gui.settle()
            self.assertEqual(canvas.width == width, expected, (canvas.width, width))
            self.assertEqual(app.get_config("penguin-dock-gone"), "true")

    def test_long_text(self):
        """The line ends in …, and the tool tip has all of it."""
        self.addCleanup(panel.say, "")
        line = panel.bottom.message
        panel.say(LONG, True)
        gui.settle()
        self.assertTrue(line.text.endswith("…") and LONG.startswith(line.text[:20]), line.text)
        self.assertEqual(line.toolTip, LONG)
        self.assertLess(line.fontMetrics().horizontalAdvance(line.text), line.width)
        narrow = len(line.text)
        window.resize(1700, 960)
        gui.settle()
        self.assertGreater(len(line.text), narrow)  # It follows the window.
        panel.say("Short")
        self.assertEqual((line.text, line.toolTip, line.styleSheet), ("Short", "Short", ""))

    def test_messages(self):
        """A refusal stays. The outcome of a command makes room for KLayout's messages after a while."""
        self.addCleanup(panel.say, "")
        line, stock = panel.bottom.message, panel.bottom.stock
        for bad in (False, True):
            panel.say("Saved" if not bad else "A × B", bad)
            self.assertTrue(line.isVisible() and stock.isHidden())
            self.assertEqual("8b271e" in line.styleSheet, bad)
            with patch.object(bottom_line.time, "monotonic", return_value=time.monotonic() + bottom_line.READ + 1):
                panel.bottom.show()
            self.assertEqual(line.isVisible(), bad, line.full)
        for details in (False, True):  # A refusal of KLayout itself does not wait.
            panel.details.checked = details
            for bad in (False, True):
                panel.say(f"Saved {details}" if not bad else "A × B", bad)
                window.message("selected: 2 objects", 10000)
                panel.bottom.show()
                self.assertTrue(line.isVisible(), line.full)
                window.message("Open the cell first", 10000, 1)
                panel.bottom.show()
                self.assertEqual((line.isVisible(), stock.isVisible()), (bad, not bad))
                self.assertIn("Open the cell first", stock.text)
        panel.details.checked = False
        panel.say("Free text of a tool", short="")
        self.assertTrue(line.isHidden() and stock.isVisible())
        panel.details.checked = True
        panel.say(panel.idle_text(), short="")
        self.assertTrue(line.isHidden() and stock.isVisible())
        panel.say("Free text of a tool", short="")
        self.assertEqual(line.text, "Free text of a tool")

    def test_place_dialog(self):
        """Only the list, Pick up and Swap."""
        place = panel.placement
        self.addCleanup(place.dialog.hide)
        place.dialog.show()
        gui.settle()
        controls = [w for w in pya.QApplication.allWidgets() if w.isVisible() and w.window() == place.dialog
                    and (w.inherits("QAbstractButton") or w.inherits("QComboBox") or w.inherits("QAbstractSpinBox"))]
        self.assertEqual({w.text for w in controls}, {place.pick.text, place.together.text, place.swap.text})
        for hidden in (panel.keep, panel.net, panel.protected, panel.detour, panel.scope):
            self.assertFalse(hidden.isVisible())


class ViaChoice(via.PathVia):
    def shown(self):
        """A timer shows the choices."""
        limit = time.monotonic() + 5
        while time.monotonic() < limit:
            gui.settle()
            row = getattr(panel, "via_row", None)
            if row and not row._destroyed() and not row.isHidden():
                return
        self.fail("No choice of a via")

    def test_only_while_drawing(self):
        self.mouse(-12, 0)
        self.mouse(0, 0, click=False)
        self.shown()
        self.assertGreater(panel.route_via.count, 0)
        # It is among the options of Path, below the width that decides what fits.
        page = panel.via_row.parentWidget()
        self.assertEqual(page.objectName, "scrollAreaWidgetContents")
        self.assertGreater(panel.via_row.y, child(page, "frame_2").y)
        self.assertEqual(len([w for w in page.children() if w is not None and w.objectName == "penguin_via"]), 1)
        self.key(qt.Key_Escape)
        self.mode("select")
        panel.tick()
        gui.settle()
        self.assertTrue(panel.via_row.isHidden())
        self.mode("path")  # The row comes back once.
        self.shown()
        self.assertEqual(len([w for w in panel.via_row.parentWidget().children()
                              if w is not None and w.objectName == "penguin_via"]), 1)

    def test_other_tab(self):
        """Each tab has its own Tool Options. Closing one does not lose the choices."""
        window.create_layout(editor.PROCESS.name, 1)
        other = window.current_view()
        cell = other.active_cellview().layout().create_cell("OTHER")
        other.active_cellview().cell = cell
        panel.attach()
        self.mode("path")
        for _ in range(2):
            self.shown()
            if window.current_view() == other:
                window.close_current_view()
                self.mode("path")


for name in dir(via.PathVia):
    if name.startswith("test_") and name not in ("test_other_tab",):
        setattr(ViaChoice, name, None)

if __name__ == "__main__":
    load = unittest.defaultTestLoader.loadTestsFromTestCase
    suite = unittest.TestSuite([load(Bar), load(ViaChoice)])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Toolbar failed")
