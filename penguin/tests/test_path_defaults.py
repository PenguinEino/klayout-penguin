# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the first stock Path in a fresh Demo without changing edit settings."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, stock_preview, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui

# These checks read the aids that are off by default.
ui.panel.details.checked = True

if os.environ.get("PENGUIN_RESULTS"):
    gui.results = Path(tempfile.mkdtemp(prefix="path-defaults-", dir=os.environ["PENGUIN_RESULTS"]))


class PathDefaults(unittest.TestCase):
    mouse = gui.StockGui.mouse

    def test_demo_m1(self):
        gui.StockGui.setUpClass()
        panel, hooks = ui.panel, stock_preview.hooks
        panel.buttons["Demo"].click()
        gui.settle()
        ed = panel.require()
        self.view = ed.view
        self.addCleanup(gui.window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.assertEqual(ed.top.name, "INV_X1")
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS["M1"]:
                self.view.current_layer = layer
                break
            layer.next()
        self.assertFalse(layer.at_end())
        self.view.switch_mode("path")
        gui.settle()
        self.canvas.setFocus()
        self.view.zoom_box(pya.DBox(-13, 0, 8, 12))
        gui.settle()
        # The saved grid of 1 nm stays. The view of the design uses the one of the PDK.
        self.assertEqual(gui.window.get_config("edit-grid"), "")
        self.assertEqual(float(gui.window.get_config("grid-micron")), 0.001)
        self.assertEqual(float(self.view.get_config("grid-micron")), 0.05)
        self.assertEqual(ed.base.grid, 50)
        before = verify.revision(ed.top)

        # Just moving over the terminal must show the width before any edit
        # begins. The setting of KLayout, 0.1 µm, is raised to that width.
        self.mouse(-7.03, 5.7, click=False)
        self.assertTrue(hooks.guides, panel.status.text)
        self.assertIn("Path · M1 · Width 1.8 µm", panel.status.text)
        self.assertIn("Center M1 · (-7, 5.7) µm", panel.status.text)
        self.assertIsNone(hooks.ed)
        self.assertFalse(self.view.is_transacting())
        self.assertEqual(verify.revision(ed.top), before)

        self.draw(ed, before)
        gui.window.cm_undo()
        self.view.set_config("edit-grid", "0.002")  # In this view alone, like a script.
        self.draw(ed, before)

    def draw(self, ed, before):
        panel, hooks = ui.panel, stock_preview.hooks
        self.view.switch_mode("path")
        gui.settle()
        self.mouse(-7.03, 5.7)
        self.mouse(4.103, 5.704, click=False)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertFalse(hooks.ghosts)  # The wire is legal at once, so there is nothing to compare (#294).
        self.assertEqual(verify.revision(ed.top), before)
        self.mouse(4.103, 5.704, double=True)
        self.assertFalse(ed.guard.vetoed, ed.rejected)
        li = ed.top.layout().find_layer(*editor.LAYERS["M1"])
        drawn = [s for s in ed.top.shapes(li).each() if s.is_path()]
        self.assertEqual(len(drawn), 1)
        path = drawn[0].path
        self.assertEqual(path.width, 1800)
        self.assertEqual(list(path.each_point()), [pya.Point(-7000, 5700), pya.Point(4100, 5700)])
        corners = list(drawn[0].polygon.each_point_hull())
        self.assertEqual(len(corners), 4)
        for point in corners:
            self.assertEqual((point.x % ed.base.grid, point.y % ed.base.grid), (0, 0), point)
        self.assertEqual(float(self.view.get_config("edit-path-width")), 1.8)
        after = verify.revision(ed.top)
        self.assertNotEqual(after, before)
        gui.window.cm_undo()
        self.assertEqual(verify.revision(ed.top), before)
        gui.window.cm_redo()
        self.assertEqual(verify.revision(ed.top), after)

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PathDefaults)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Default Path regression")
