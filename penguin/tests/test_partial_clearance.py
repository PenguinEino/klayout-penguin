# SPDX-License-Identifier: GPL-3.0-or-later
"""Offscreen Qt events on native Partial, including the commit and history."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from test_snap_scenes import marks

# These checks read the aids that are off by default.
ui.panel.details.checked = True

if os.environ.get("PENGUIN_RESULTS"):
    gui.results = Path(tempfile.mkdtemp(prefix="partial-", dir=os.environ["PENGUIN_RESULTS"]))

window, panel, hooks = gui.window, ui.panel, stock_preview.hooks
B = pya.Box


class PartialClearance(unittest.TestCase):
    mouse, mode, state = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.state

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        gui.StockGui.setUpClass()

    def setUp(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        self.top = ly.create_cell("PARTIAL")
        cv.cell = self.top

        def shapes(layer):
            return self.top.shapes(ly.layer(*editor.LAYERS[layer]))

        mixed = self._testMethodName.startswith("test_mixed")
        if mixed:
            self.shapes = shapes("WN")
            well = self.shapes.insert(B(-6000, 4000, 6000, 16000))
            well.set_property(91, "well")
            self.shapes.insert(B(-6000, -24000, 6000, -14000))
            self.metal = shapes("M1")
            wire = self.metal.insert(B(8000, 4000, 12000, 11000))
            wire.set_property(editor.NET, editor.PREFIX + "A")
            wire.set_property(91, "wire")
            # Unselected overlapping metal has its own property and identity.
            fixed = self.metal.insert(B(8500, 6500, 11500, 10000))
            fixed.set_property(editor.NET, editor.PREFIX + "A")
            fixed.set_property(91, "fixed")
            editor.put(self.top, "B", {"M1": pya.Region(B(8000, -12000, 12000, -3300))})
        elif self._testMethodName == "test_metal_edge":
            self.shapes = shapes("M1")
            metal = self.shapes.insert(B(-4000, 4000, 4000, 11000))
            metal.set_property(editor.NET, editor.PREFIX + "A")
            editor.put(self.top, "B", {"M1": pya.Region(B(-4000, -16000, 4000, -6000))})
        elif self._testMethodName == "test_via_enclosure":
            self.shapes = shapes("M1")
            metal = self.shapes.insert(B(-4000, 4000, 4000, 11000))
            metal.set_property(editor.NET, editor.PREFIX + "A")
            shapes("V1").insert(B(-700, 6000, 700, 7400))
            editor.put(self.top, "A", {"M2": pya.Region(B(-2000, 3000, 2000, 8400))})
            shapes("WN").insert(B(7000, 5100, 16000, 15100))
        elif self._testMethodName == "test_ap_enclosure":
            self.shapes = shapes("WN")
            self.shapes.insert(B(-12000, 4000, 12000, 24000))
            shapes("AP").insert(B(-2000, 13000, 2000, 16000))
        else:
            self.shapes = shapes("WN")
            self.shapes.insert(B(-6000, 4000, 6000, 16000))
            self.shapes.insert(B(-6000, -24000, 6000, -14000))
            editor.put(self.top, "A", {"M1": pya.Region(B(10000, -3000, 14500, 0))})
            if self._testMethodName == "test_diffusion_role":
                shapes("AN").insert(B(2500, 1000, 4500, 3000))
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(-20, -26, 20, 18))
        fine = self._testMethodName.startswith("test_fine")
        self.view.set_config("edit-grid", "0.001" if fine else "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.snap.checked = True
        panel.mode.currentText = "Enforce"
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.original = self.state()
        self.mode("partial")
        if mixed:
            self.mouse(0, 4, mods=gui.qt.ShiftModifier)
            self.mouse(10, 4, mods=gui.qt.ShiftModifier)
        self.mouse(0, 4)

    def hover(self, y):
        self.mouse(0.4, y, click=False)
        self.assertEqual(self.state(), self.original)
        self.assertIs(hooks.ed, self.ed, panel.status.text)
        gui.record(status=panel.status.text, guides=len(hooks.guides), faults=len(hooks.faults))
        return panel.status.text

    def placed(self, y, bottom):
        self.mouse(0.4, y)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertFalse(hooks.guides)
        fixed = -16000 if self._testMethodName == "test_metal_edge" else -24000
        self.assertEqual(sorted(s.bbox().bottom for s in self.shapes.each()), [fixed, bottom])
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), self.original)
        window.cm_redo()
        self.assertEqual(self.state(), after)

    def test_mixed(self):
        status = self.hover(-2.1)
        self.assertIn("Shared Δy", status)
        self.assertTrue(hooks.guides)
        self.assertFalse(hooks.faults)
        self.assertEqual({k[0]: p.bbox().bottom for k, p in hooks.move.final[2].items()},
                         {"WN": -1900, "M1": -1900})
        self.mouse(0.4, -2.1)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        for shapes, prop in ((self.shapes, "well"), (self.metal, "wire")):
            shape, = [s for s in shapes.each() if s.property(91) == prop]
            self.assertEqual(shape.bbox().bottom, -1900)
        fixed, = [s for s in self.metal.each() if s.property(91) == "fixed"]
        self.assertEqual(fixed.bbox(), B(8500, 6500, 11500, 10000))
        check = editor.snapshot(self.top, None)
        self.assertFalse(check.report(True))
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), self.original)
        window.cm_redo()
        self.assertEqual(self.state(), after)

    def test_clearance(self):
        for y in (-1.9, -2.1):
            status = self.hover(y)
            self.assertIn("snapped", status)
            self.assertIn("WN.S7 12 µm", status)
            self.assertTrue(hooks.guides)
            self.assertFalse(hooks.faults)
        self.placed(-2.1, -2000)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "well.gds")
            self.top.layout().write(path)
            reopened = pya.Layout()
            reopened.read(path)
            check = editor.snapshot(reopened.top_cell(), None)
            self.assertTrue((check.layers["WN"] ^ pya.Region(self.shapes)).is_empty())
            self.assertFalse([f for f in check.report(True) if f.layer == "WN"])

    def test_metal_edge(self):
        self.assertIn("M1.S1", self.hover(-4.5))
        self.assertTrue(hooks.guides)
        self.assertFalse(hooks.faults)
        self.placed(-4.5, -4600)

    def test_exact(self):
        self.assertIn("WN.S7", self.hover(-2))
        self.assertEqual(marks(), "12")
        self.assertFalse(hooks.faults)
        self.placed(-2, -2000)

    def test_fine_clearance(self):
        self.assertIn("WN.S7", self.hover(-2.083))
        self.assertTrue(hooks.guides)
        self.assertFalse(hooks.faults)
        self.placed(-2.083, -2000)

    def test_fine_grid(self):
        for y in (1.217, 1.262, 1.293):
            status = self.hover(y)
            if "Grid" in status:
                break
        self.assertIn("Grid", status)
        self.assertFalse(hooks.faults)
        self.mouse(0.4, y)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        bottom = max(s.bbox().bottom for s in self.shapes.each())
        self.assertLess(abs(bottom - y * 1000), 75)
        self.assertEqual(bottom % self.ed.base.grid, 0)

    def test_parallel(self):
        status = self.hover(0.1)
        self.assertIn("Parallel edge", status)
        self.assertTrue(hooks.guides)
        self.placed(0.1, 0)

    def test_too_far(self):
        self.assertIn("WN.S7", self.hover(-3.5))
        self.assertTrue(hooks.faults)
        self.assertFalse(hooks.guides)
        self.mouse(0.4, -3.5)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)

    def test_four_micron_gap(self):
        self.assertIn("WN.S7", self.hover(-10))
        self.assertTrue(hooks.faults)
        self.assertFalse(hooks.guides)
        self.mouse(0.4, -10)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)

    def test_ap_enclosure(self):
        self.assertIn("AP.WN", self.hover(7))
        self.assertTrue(hooks.faults)
        for y in (5.9, 6.1):
            self.assertIn("AP.WN 7 µm", self.hover(y))
            self.assertEqual(marks(), "WN–AP 7")
            self.assertFalse(hooks.faults)
        self.mouse(0.4, 6.1)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertEqual(next(self.shapes.each()).bbox().bottom, 6000)

    def test_diffusion_role(self):
        panel.mode.currentText = "Notify"
        self.assertIn("AN.WN", self.hover(-1.9))
        self.assertTrue(hooks.faults)
        self.mouse(0.4, -1.9)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        window.cm_undo()
        self.assertEqual(self.state(), self.original)

    def test_merge(self):
        """Two wells may join when no rule and no net forbids it."""
        self.hover(-14)
        self.assertFalse(hooks.faults, panel.status.text)
        self.mouse(0.4, -14)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        window.cm_undo()
        self.assertEqual(self.state(), self.original)

    def test_guard_without_preview(self):
        self.view.cancel()
        self.view.transaction("Change WN without Partial")
        upper = max(self.shapes.each(), key=lambda s: s.bbox().top)
        upper.box = B(-6000, -2100, 6000, 16000)
        self.view.commit()
        self.assertIn("WN.S7", self.ed.rejected)
        self.assertEqual(self.state(), self.original)
        self.view.transaction("Insert another WN")
        self.shapes.insert(B(17000, 0, 27000, 10000))
        self.view.commit()
        self.assertIn("WN.S7", self.ed.rejected)
        self.assertEqual(self.state(), self.original)
        self.ed.rejected = ""
        self.view.transaction("Insert another WN beyond the limit")
        self.shapes.insert(B(18000, 0, 28000, 10000))
        self.view.commit()
        self.assertEqual(self.ed.rejected, "")

    def test_via_enclosure(self):
        # Aligning the M1 bottom to the WN edge at 5.1 would clip the
        # required landing. The raw 5.0 is legal and must be retained.
        self.assertIn("V1.M1", self.hover(5.6))
        status = self.hover(5.1)
        self.assertNotIn("enclosure 0.9 < 1", status)  # The snap avoided the violation.
        self.assertEqual(panel.notice.text, "")
        self.assertTrue(hooks.ghosts)
        panel.mode.currentText = "Notify"
        self.assertFalse(hooks.ghosts)
        self.assertIn("V1.M1", self.hover(5.2))
        self.assertFalse(hooks.ghosts)
        panel.mode.currentText = "Post Edit"
        self.assertFalse(hooks.markers)
        self.assertNotIn("V1.M1", self.hover(5.3))
        panel.mode.currentText = "Enforce"
        self.assertNotIn("snapped", self.hover(5))
        self.assertFalse(hooks.guides)
        self.assertFalse(hooks.faults)
        self.mouse(0.4, 5)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertEqual(next(self.shapes.each()).bbox().bottom, 5000)

    def test_disabled(self):
        panel.snap.checked = False
        self.assertIn("WN.S7", self.hover(-2.1))
        self.assertTrue(hooks.faults)
        self.assertFalse(hooks.guides)
        self.placed(-1.9, -1900)

    def test_notify(self):
        panel.mode.currentText = "Notify"
        self.assertIn("WN.S7", self.hover(-2.1))
        self.assertTrue(hooks.faults)
        self.assertFalse(hooks.guides)
        self.placed(-2.1, -2100)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PartialClearance)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native Partial corrections failed")
