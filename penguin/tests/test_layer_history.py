# SPDX-License-Identifier: GPL-3.0-or-later
"""Adding a missing display layer must stay inside the edit that needs it.

KLayout clears the whole Undo history when a layer is inserted outside a
transaction. Each case hides every display layer, records one older step and
runs one Penguin command, which then has to leave both steps in place.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import ui, verify

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package / "tests"), str(package / "xschem")]
import draw
import examples
import test_stock_gui as gui

dock, window = ui.panel, gui.window
if os.environ.get("PENGUIN_RESULTS"):
    gui.results = Path(tempfile.mkdtemp(prefix="layer-history-", dir=os.environ["PENGUIN_RESULTS"]))
P, B = pya.Point, pya.Box


class LayerHistory(unittest.TestCase):
    mouse = gui.StockGui.mouse

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()

    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ.get("PENGUIN_RESULTS"))
        self.addCleanup(folder.cleanup)
        self.addCleanup(dock.cancel)
        self.source = Path(examples.make(folder.name)["inv"])
        dock.snap.checked = dock.detour.checked = False

    def generate(self):
        self.ed = dock.generate(self.source)
        self.addCleanup(window.close_current_view)
        self.view, self.top = self.ed.view, self.ed.top
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")

    def layers(self):
        return sorted(node.source for node in self.view.each_layer())

    def hide(self):
        """Remove the display layers, then record one unrelated step."""
        self.view.clear_layers()
        self.view.clear_transactions()
        self.assertEqual(self.layers(), [])
        self.view.transaction("Older step")
        self.top.set_property("older", "step")
        self.view.commit()
        dock.tick()
        self.assertEqual(self.top.property("older"), "step", dock.status.text)
        return verify.revision(self.top)

    def check(self, before):
        after, layers = verify.revision(self.top), self.layers()
        self.assertNotEqual(after, before, dock.status.text)
        self.assertTrue(layers)
        window.cm_undo()
        dock.tick()
        self.assertEqual(verify.revision(self.top), before)
        self.assertEqual(self.layers(), [])
        self.assertTrue(window.manager().has_undo())
        window.cm_redo()
        dock.tick()
        self.assertEqual(verify.revision(self.top), after)
        self.assertEqual(self.layers(), layers)
        window.cm_undo()
        window.cm_undo()
        self.assertIsNone(self.top.property("older"))
        dock.tick()

    def test_schematic_update(self):
        self.generate()
        before = self.hide()
        self.source.write_text(self.source.read_text().replace(" m=1 ", " m=2 ", 1))
        dock.buttons["Update"].click()
        dock.eco.all.click()
        dock.eco.button.click()
        self.assertFalse(dock.eco.dialog.isVisible(), dock.eco.hint.text)
        self.check(before)

    def test_manual_assignment(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.top = cv.layout().create_cell("WIRING")
        cv.cell = self.top
        self.top.shapes(cv.layout().layer(*ui.editor.LAYERS["M1"])).insert(B(-4000, -2000, 4000, 2000))
        self.ed = dock.add_editor(window.current_view(), self.top)
        self.view = self.ed.view
        before = self.hide()
        draw.bind(self.ed, "M1", P(0, 0), "A")
        self.check(before)

    def test_drawing(self):
        self.generate()
        before = self.hide()
        x = self.top.bbox().right + 20000
        draw.box(self.ed, "GND", "M2", P(x, 0), P(x + 4000, 4000))
        self.check(before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(LayerHistory)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Layer history failed")
