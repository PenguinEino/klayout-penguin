# SPDX-License-Identifier: GPL-3.0-or-later
"""Every way to change a WN is judged by its result, whatever shape it came from."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, stock_draw, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui

if os.environ.get("PENGUIN_RESULTS"):
    gui.results = Path(tempfile.mkdtemp(prefix="well-identity-", dir=os.environ["PENGUIN_RESULTS"]))

B, P = pya.Box, pya.Point
UPPER = B(-6000, 8000, 6000, 24000)
STRIP = B(-6000, 0, 6000, 8000)
TARGET = B(-6000, 0, 6000, 24000)
LOWER = B(-6000, -24000, 6000, -12000)
panel, window = ui.panel, gui.window


class WellIdentity(unittest.TestCase):
    mouse, mode = gui.StockGui.mouse, gui.StockGui.mode

    @classmethod
    def setUpClass(cls):
        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
        gui.StockGui.setUpClass()

    def start(self, shape=UPPER, *, extra=None, child=False):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        self.top = ly.create_cell("WELL")
        cv.cell = self.top
        self.index = ly.layer(*editor.LAYERS["WN"])
        self.local = self.top.shapes(self.index)
        self.local.insert(LOWER)
        self.subject = self.local
        if child:
            cell = ly.create_cell("CHILD")
            self.top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans.M90))
            self.subject = cell.shapes(self.index)
        self.subject.insert(shape).set_property(70, "well")
        if extra is not None:
            self.local.insert(extra)
        self.ed = panel.add_editor(self.view, self.top)
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        self.view.zoom_box(pya.DBox(-26, -26, 26, 26))
        panel.snap.checked = True
        panel.mode.currentText = "Enforce"
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()

    def upper(self):
        return next(s for s in self.subject.each() if s.property(70) == "well")

    def state(self):
        return [sorted((str(s), sorted(s.properties().items())) for s in shapes.each())
                for shapes in (self.local, self.subject)]

    def edit(self, change, rule=None):
        before = self.state()
        self.view.transaction("Direct mask edit")
        change()
        self.view.commit()
        self.assertEqual(self.ed.guard.vetoed, rule is not None, self.ed.rejected)
        if rule:
            self.assertIn(rule, self.ed.rejected)
        else:
            window.cm_undo()
            panel.tick()
        self.assertEqual(self.state(), before)

    def history(self, before):
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertEqual(self.upper().bbox(), TARGET)
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), before)
        window.cm_redo()
        self.assertEqual(self.state(), after)

    def test_add_and_replace(self):
        self.start()
        scratch = pya.Shapes()
        strip = scratch.insert(STRIP)

        def substitute():
            self.local.insert(TARGET).set_property(70, "well")
            self.upper_original().delete()

        for mode in editor.MODES:
            panel.mode.currentText = mode
            fault, _ = stock_draw.assess_paste(self.ed, [self.index], [strip])
            self.assertIsNone(fault)
            close = STRIP.moved(0, -50)
            fault, _ = stock_draw.assess_paste(self.ed, [self.index], [scratch.insert(close)])
            limit = "WN.S7" if mode == "Enforce" else None
            self.assertEqual(fault and fault.rule, limit)
            self.edit(lambda: self.local.insert(STRIP))
            self.edit(lambda: self.local.insert(close), limit)
            self.edit(lambda: self.local.insert(UPPER))
            self.edit(substitute)
            self.edit(lambda: setattr(self.upper(), "polygon", pya.Polygon(TARGET)))
        before = self.state()
        self.view.transaction("Resize without hover")
        self.upper().box = TARGET
        self.view.commit()
        self.history(before)

    def upper_original(self):
        return next(s for s in self.local.each() if s.bbox() == UPPER)

    def test_delete_strip(self):
        self.start(extra=STRIP)
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.edit(lambda: next(s for s in self.local.each() if s.bbox() == STRIP).delete())

    def test_child(self):
        self.start(child=True)
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.edit(lambda: setattr(self.upper(), "box", TARGET))

    def test_covered_source(self):
        self.start(extra=B(-4000, 10000, 4000, 18000))
        self.edit(lambda: setattr(self.upper(), "box", TARGET))

    def partial(self, shape, y=8):
        self.start(shape)
        before = self.state()
        self.mode("partial")
        self.mouse(0, y)
        self.mouse(0, y - 8.1, click=False)
        self.assertIn("WN.S7 12 µm", panel.status.text)
        self.assertIn("snapped", panel.status.text)
        self.assertFalse(stock_preview.hooks.faults)
        self.assertEqual(self.state(), before)
        self.mouse(0, y - 8.1)
        self.history(before)

    def test_polygon(self):
        self.partial(pya.Polygon(UPPER))

    def test_simple_polygon(self):
        self.partial(pya.SimplePolygon(UPPER))
        self.assertFalse(self.upper().is_simple_polygon())

    def test_path(self):
        self.partial(pya.Path([P(0, 9000), P(0, 23000)], 12000, 1000, 1000), 9)
        self.assertEqual(self.upper().path, pya.Path([P(0, 1000), P(0, 23000)], 12000, 1000, 1000))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WellIdentity)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Well edge identity failed")
