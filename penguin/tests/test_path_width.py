# SPDX-License-Identifier: GPL-3.0-or-later
"""The width field of the stock Path is the width of the wire, in every mode."""
from pathlib import Path
import sys
import unittest

import pya
from penguin import editor, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from test_keep_drawing import KeepDrawing

panel, hooks, window, qt = ui.panel, stock_preview.hooks, gui.window, gui.qt
main = pya.Dispatcher.instance()
CONFIG = "edit-path-width"


class PathWidth(KeepDrawing):
    """Uses the fixture only: pads of net A at x = -12 and of net B at x = 12."""

    def setUp(self):
        old = main.get_config(CONFIG)
        super().setUp()
        self.addCleanup(self.set, old)
        # The fixture sets its view only. An equal value for the application would then not reach the view.
        self.set("1")
        self.set("2")
        self.addCleanup(setattr, panel.snap, "checked", panel.snap.checked)
        self.addCleanup(setattr, panel.mode, "currentText", panel.mode.currentText)

    def set(self, value):
        """Like Tool Options: for the whole application."""
        main.set_config(CONFIG, value)
        main.commit_config()

    def initial(self):
        """As the PDK sets it, and nobody has entered a width yet."""
        gui.no_width_yet()
        self.set("0.23")

    def layer(self, name):
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[name]:
            node.next()
        self.view.current_layer = node
        gui.settle()

    def shown(self):
        """The number in Tool Options, and the setting that the wire uses."""
        gui.settle()
        fields = {f.text for f in self.fields()}
        self.assertEqual(fields, {self.view.get_config(CONFIG)})
        self.assertEqual(main.get_config(CONFIG), self.view.get_config(CONFIG))
        return float(self.view.get_config(CONFIG))

    def fields(self):
        found, rest = [], [window]
        while rest:
            for child in rest.pop().children():
                rest.append(child)
                if isinstance(child, pya.QLineEdit_Native) and child.objectName == "width_le" and child.isVisible():
                    found.append(child)
        self.assertTrue(found)
        return found

    def drawn(self, layer="M1"):
        shapes = self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer]))
        return [s.path_dwidth for s in shapes.each() if s.is_path()]

    def draw(self, y, layer="M1"):
        self.mouse(-6, y)
        self.mouse(6, y, double=True)
        gui.settle()
        width, = self.drawn(layer)
        window.cm_undo()
        gui.settle()
        panel.tick()
        return width

    def test_field_and_wire_agree(self):
        for mode in [panel.mode.itemText(i) for i in range(panel.mode.count)]:
            for snap in (True, False):
                with self.subTest(mode=mode, snap=snap):
                    panel.mode.currentText = mode
                    panel.snap.checked = snap
                    self.mode("select")
                    self.layer("M1")
                    self.initial()
                    self.mode("path")
                    self.mouse(-6, 8, click=False)
                    self.assertEqual(self.shown(), 1.8)
                    self.assertEqual(self.draw(8), 1.8)
                    # The recalled or kept width of M1 is too thin for M2.
                    self.layer("M2")
                    self.mouse(-6, 8, click=False)
                    self.assertEqual(self.shown(), 3)
                    self.assertEqual(self.draw(8, "M2"), 3)

    def test_own_width_stays(self):
        self.layer("M1")
        self.mode("path")
        self.set("5")
        self.mouse(-6, 8, click=False)
        self.assertEqual((self.shown(), self.draw(8)), (5, 5))
        # A thinner one stays too (#409). The click is refused.
        self.set("1")
        panel.tick()
        hooks.width._watch()
        self.assertEqual(self.shown(), 1)
        self.mouse(-6, 8)
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertIsNone(hooks.ed)
        self.assertEqual((self.shown(), self.drawn()), (1, []))
        # Where rules do not stop a click, the wire is as thin as entered.
        self.ed.guard.vetoed = False
        old, panel.mode.currentText = panel.mode.currentText, "Notify"
        self.assertEqual((self.draw(8), self.shown()), (1, 1))
        panel.mode.currentText = old
        self.set("1.8")
        self.assertEqual((self.shown(), self.draw(8)), (1.8, 1.8))

    def test_via(self):
        for snap, start, upper in ((s, *case) for s in (True, False) for case in ((("0.23", 1.8), 3), (("5", 5), 5))):
            with self.subTest(snap=snap, start=start):
                panel.snap.checked = snap
                self.view.cancel()
                self.mode("path")
                self.layer("M1")
                self.initial() if start[0] == "0.23" else self.set(start[0])
                self.mouse(-12, 0)
                self.mouse(0, 0, click=False)
                self.assertEqual(self.shown(), start[1])
                window.menu().action("@secrets.via").trigger()
                gui.settle()
                self.mouse(0, 0)
                self.assertEqual((hooks.layer, self.shown()), ("M2", upper))
                self.mouse(0, 9, double=True)
                self.assertEqual((self.drawn("M1"), self.drawn("M2")), ([start[1]], [upper]), panel.status.text)
                window.cm_undo()
                window.cm_undo()
                gui.settle()
                panel.tick()

    def test_back_to_the_lower_layer(self):
        """What M2 has added goes away on M1. What the user has entered stays."""
        for snap in (True, False):
            for own, low, high in (("0.23", 1.8, 3), ("2", 2, 3), ("5", 5, 5)):
                with self.subTest(snap=snap, own=own):
                    panel.snap.checked = snap
                    self.view.cancel()
                    self.mode("path")
                    self.layer("M1")
                    self.initial() if own == "0.23" else self.set(own)
                    self.mouse(-12, 0)
                    self.mouse(-12, 9, click=False)
                    self.assertEqual(self.shown(), low)
                    window.menu().action("@secrets.via_up").trigger()
                    self.mouse(-12, 9)
                    self.assertEqual((self.shown(), hooks.layer), (high, "M2"))
                    self.mouse(-3, 9, click=False)
                    window.menu().action("@secrets.via_down").trigger()
                    self.mouse(-3, 9)
                    self.assertEqual((self.shown(), hooks.layer), (low, "M1"))
                    self.mouse(4, 9, double=True)
                    self.assertEqual((sorted(self.drawn("M1")), self.drawn("M2")), ([low, low], [high]),
                                     panel.status.text)
                    while self.drawn("M1"):
                        window.cm_undo()
                        gui.settle()
                    panel.tick()

    def test_new_width_on_the_upper_layer(self):
        """The width entered last is the wish. Its own layer uses it as it is, another one at least its minimum."""
        self.mode("path")
        self.layer("M2")
        self.set("5")
        self.assertEqual(self.draw(8, "M2"), 5)  # KLayout would recall it with the layer.
        for entered, upper, lower in (("4", 4, 4), ("2", 2, 2), ("0.5", .5, 1.8)):
            with self.subTest(entered=entered):
                self.layer("M1")
                self.initial()
                self.mouse(-6, 8, click=False)
                self.assertEqual(self.shown(), 1.8)
                self.layer("M2")
                self.mouse(-6, 8, click=False)
                self.assertEqual(self.shown(), 3)
                self.set(entered)
                self.mouse(-5, 8, click=False)
                self.assertEqual(self.shown(), upper)
                self.layer("M1")
                self.mouse(-6, 8, click=False)
                self.assertEqual(self.shown(), lower)

    def test_before_the_first_tick(self):
        """The width does not wait for a timer after a layout is opened, also on a busy computer."""
        self.mode("path")
        self.layer("M1")
        self.set("4")
        self.assertEqual(self.draw(8), 4)  # KLayout remembers this width for M1.
        old = main.get_config(CONFIG)
        self.doCleanups()  # Close this layout before the next one.
        self.addCleanup(self.set, old)
        self.set(old)
        panel.timer.stop()
        self.addCleanup(panel.timer.start, 160)
        self.fixture()
        self.mode("path")
        self.layer("M2")
        field = self.fields()[0]
        field.setFocus()
        field.selectAll()
        field.insert("5")
        for event in (pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
            gui.app.sendEvent(field, pya.QKeyEvent(event, int(qt.Key_Return), qt.NoModifier))
        self.assertEqual(self.shown(), 5)
        self.layer("M1")
        self.assertEqual(self.shown(), 5)
        self.initial()
        self.layer("M2")
        self.assertEqual(self.shown(), 3)  # Without a motion of the mouse.
        self.layer("M1")
        self.assertEqual(self.shown(), 1.8)
        # The first click itself asks for the minimum.
        self.shapes = self.top.shapes(self.top.layout().layer(*editor.LAYERS["M1"]))
        self.initial()
        self.assertEqual(self.draw(8), 1.8)

    def test_native_without_protection(self):
        """Without protection KLayout stays as it is."""
        panel.protected.checked = False
        self.addCleanup(setattr, panel.protected, "checked", True)
        self.layer("M1")
        self.mode("path")
        self.set("0.5")
        self.mouse(-6, 8, click=False)
        panel.tick()
        hooks.width._watch()
        self.assertEqual((self.shown(), self.draw(8)), (.5, .5))
        # KLayout also recalls the last width of the layer.
        self.layer("M2")
        self.set("5")
        self.assertEqual(self.draw(8, "M2"), 5)
        self.layer("M1")
        self.assertEqual(self.shown(), .5)
        self.layer("M2")
        self.assertEqual(self.shown(), 5)


if __name__ == "__main__":
    names = [n for n in PathWidth.__dict__ if n.startswith("test_")]
    if not unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(map(PathWidth, names))).wasSuccessful():
        raise RuntimeError("Path width failed")
