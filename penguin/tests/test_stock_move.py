# SPDX-License-Identifier: GPL-3.0-or-later
"""Offscreen Qt tests for live native Move and Partial feedback."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

import pya
from penguin import editor, stock_preview as sp, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui
from test_stock_gui import StockGui, settle, window, qt, app, B, P, R


class StockMove(unittest.TestCase):
    mouse, mode, key, command = StockGui.mouse, StockGui.mode, StockGui.key, StockGui.command
    state, select_left = StockGui.state, StockGui.select_left

    @classmethod
    def setUpClass(cls):
        if os.environ.get("PENGUIN_RESULTS"):
            root = Path(os.environ["PENGUIN_RESULTS"])
            root.mkdir(parents=True, exist_ok=True)
            test_stock_gui.results = Path(tempfile.mkdtemp(prefix="stock-move-", dir=root))
        StockGui.setUpClass()

    def setUp(self):
        self.cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = self.cv.layout()
        self.top = ly.create_cell("MOVE")
        self.cv.cell = self.top
        self.shapes = self.top.shapes(ly.layer(*editor.LAYERS["M1"]))
        left = B(-15000, -2000, -9000, 2000)
        if self._testMethodName == "test_partial_vertex":
            left = pya.Polygon([P(-15000, -2000), P(-15000, 2000), P(-12000, 5000),
                                P(-9000, 2000), P(-9000, -2000)])
        if self._testMethodName == "test_snap_box_vertex":
            box = self.shapes.insert(left)
            box.set_property(editor.NET, editor.PREFIX + "A")
        else:
            editor.put(self.top, "A", {"M1": R(left)})
        if self._testMethodName == "test_snap_existing_error":
            editor.put(self.top, "C", {"M1": R(B(-1000, 6000, 0, 9000))})
        if self._testMethodName == "test_snap_batch":
            editor.put(self.top, "C", {"M1": R(B(-15000, 6000, -9000, 10000))})
        editor.put(self.top, "B", {"M1": R(B(9000, -2000, 15000, 2000))})
        if self._testMethodName.startswith("test_untagged"):
            self.shapes.insert(B(-9000, -1000, -3000, 1000))
        if self._testMethodName == "test_untagged_coincident":
            self.shapes.insert(B(-9000, -1000, -3000, 1000))
        if self._testMethodName == "test_untagged_swap":
            self.shapes.insert(B(3000, -1000, 9000, 1000))
        self.ed = ui.panel.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        ui.panel.snap.checked = True
        self.view.set_config("edit-grid", "0.1" if self._testMethodName.startswith("test_snap") else "0.5")
        self.view.set_config("edit-snap-to-objects", "false")
        settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        settle()
        self.original = self.state()
        test_stock_gui.record(case=self._testMethodName, initial=self.original)

    def hover(self, point, rule=None):
        self.mouse(*point, click=False)
        status = ui.panel.status.text
        test_stock_gui.record(status=status, markers=len(sp.hooks.markers), objects=self.state())
        self.assertIs(sp.hooks.ed, self.ed, status)
        self.assertEqual(self.state(), self.original)
        self.assertNotIn("unavailable", status)
        if rule:
            self.assertTrue(sp.hooks.faults, status)
            self.assertEqual(sp.hooks.faults[0].rule, rule, status)
            self.assertIn(rule, status)
            if rule == "SHORT":
                fault = sp.hooks.faults[0]
                self.assertEqual(fault.nets, ("A", "B"))
                self.assertEqual(fault.layer, "M1")
                self.assertTrue(fault.box.touches(B(8999, -2001, 15001, 2001)), str(fault.box))
        else:
            self.assertFalse(sp.hooks.faults, status)
            self.assertFalse(sp.hooks.markers, status)

    def exercise(self, mode, start, bad, good):
        if mode == "move":
            self.select_left()
        self.mode(mode)
        self.mouse(*start)
        self.hover(bad, "SHORT")
        self.hover(good)
        self.hover(bad, "SHORT")
        self.mouse(*bad)
        self.rejected()
        self.assertIsNone(sp.hooks.ed)
        self.assertFalse(sp.hooks.markers)
        self.key(qt.Key_Escape)
        if mode == "move":
            self.select_left()
        self.mode(mode)
        self.mouse(*start)
        self.hover(good)
        self.mouse(*good)
        after = self.state()
        self.assertNotEqual(after, self.original)
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)
        self.command("cm_redo")
        self.assertEqual(self.state(), after)

    def rejected(self):
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.view.is_transacting())
        test_stock_gui.record(vetoed=True, objects=self.state())
        ui.panel.tick()

    def grab_stub(self):
        self.mode("select")
        self.mouse(-6, 0)
        self.assertEqual(self.view.selection_size(), 1)
        self.mode("move")
        self.mouse(-6, 0)

    def test_untagged_empty(self):
        self.grab_stub()
        self.hover((0, 7), "UNKNOWN")
        self.mouse(0, 7)
        self.rejected()

    def test_untagged_partial_past_own_spur(self):
        spur = (R(B(-15000, 1000, -13000, 6000)) + R(B(-15000, 4000, 2500, 6000))
                + R(B(500, -1000, 2500, 6000)))
        editor.put(self.top, "A", {"M1": spur})
        self.ed.refresh()
        self.original = self.state()
        ui.panel.snap.checked = False
        self.mode("partial")
        self.mouse(-3, 0)
        for end, rule in ((8, "M1.S1"), (10, "SHORT")):
            self.hover((end, 0), rule)
            preview = sp.hooks.faults
            self.assertEqual(len(preview), 1)
            self.assertEqual(sp.hooks.move.assess_final(), (preview, ""))
        self.assertEqual(preview[0].box, B(9000, -1000, 10000, 1000))
        self.mouse(10, 0)
        self.rejected()
        self.assertIn("(9.5, 0)", ui.panel.status.text)

    def test_untagged_other(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                self.ed.mode = mode
                self.grab_stub()
                self.hover((10, 0), "SHORT")
                self.mouse(10, 0)
                self.rejected()
                self.key(qt.Key_Escape)

    def test_untagged_no_preview(self):
        self.grab_stub()
        self.hover((-7, 0))
        sp.hooks.clear()
        self.mouse(12, 0)
        self.rejected()

    def test_untagged_same(self):
        self.grab_stub()
        self.hover((-7, 0))
        self.mouse(-7, 0)
        self.assertFalse(self.ed.guard.vetoed)
        self.assertNotEqual(self.state(), self.original)
        self.assertEqual(self.ed.base.probe("M1", P(-5000, 0)), {"A"})
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)

    def test_untagged_delete(self):
        self.mode("select")
        self.mouse(-6, 0)
        self.command("cm_delete")
        self.assertFalse(self.ed.guard.vetoed)
        self.assertEqual(self.shapes.size(), 2)

    def select_pair(self, x):
        self.mode("select")
        self.mouse(-x, 0)
        first, = self.view.object_selection
        self.mouse(x, 0)
        second, = self.view.object_selection
        self.view.object_selection = [first, second]
        self.assertEqual(self.view.selection_size(), 2)

    def test_untagged_coincident(self):
        self.mode("select")
        paths = []
        for shape in self.shapes.each():
            if not editor.tag(shape, editor.NET):
                path = pya.ObjectInstPath()
                path.cv_index = self.view.active_cellview_index
                path.top = self.top.cell_index()
                path.layer = self.cv.layout().find_layer(*editor.LAYERS["M1"])
                path.shape = shape
                paths.append(path)
        self.view.object_selection = paths
        self.assertEqual(self.view.selection_size(), 2)
        self.mode("move")
        self.mouse(-6, 0)
        self.hover((10, 0), "SHORT")
        self.hover((-7, 0))
        self.mouse(-7, 0)
        self.assertFalse(self.ed.guard.vetoed)
        self.assertEqual(sum(s.bbox() == B(-10000, -1000, -4000, 1000)
                             for s in self.shapes.each()), 2)
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)

    def test_untagged_swap(self):
        self.select_pair(6)
        self.command("cm_sel_flip_x")
        self.rejected()

    def test_simultaneous_move(self):
        # A moves exactly onto B's old footprint while B moves away.
        self.select_pair(12)
        self.mode("move")
        self.mouse(-12, 0)
        self.hover((12, 0))
        self.mouse(12, 0)
        self.assertEqual(self.ed.base.probe("M1", P(12000, 0)), {"A"})
        self.assertEqual(self.ed.base.probe("M1", P(36000, 0)), {"B"})
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)

    def test_notify_and_post_edit(self):
        self.select_left()
        self.mode("move")
        self.mouse(-12, 0)
        self.ed.mode = "Notify"
        self.hover((5, 0), "M1.S1")
        self.ed.mode = "Post Edit"
        self.hover((5.5, 0))
        self.hover((10, 0), "SHORT")

    def test_move(self):
        self.exercise("move", (-12, 0), (10, 0), (-12, 7))

    def test_partial_edge(self):
        self.exercise("partial", (-9, 0), (10, 0), (0, 0))

    def test_partial_vertex(self):
        self.exercise("partial", (-12, 5), (12, 0), (-12, 2))

    def snapped(self, mode, start, target, expected, rule="M1.S1"):
        if mode == "move":
            self.select_left()
        self.mode(mode)
        self.mouse(*start)
        self.hover(target)
        self.assertIn("snapped", ui.panel.status.text)
        self.assertIn(rule, ui.panel.status.text)
        self.mouse(*target)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        placed = next(s.bbox() for s in self.shapes.each() if editor.tag(s, editor.NET) == "A")
        self.assertEqual(placed, expected)
        after = self.state()
        test_stock_gui.record(committed=after)
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)
        self.command("cm_redo")
        self.assertEqual(self.state(), after)

    def test_repeat_batch_invalidated(self):
        self.select_left()
        self.mode("move")
        self.mouse(-12, 0)
        self.hover((10, 0), "SHORT")
        session = sp.hooks.move
        self.assertFalse(self.ed.dirty)
        checks = []
        evaluate = session._evaluate

        def counted(changes):
            checks.append(changes)
            return evaluate(changes)

        session._evaluate = counted
        self.addCleanup(delattr, session, "_evaluate")
        self.hover((10.1, 0), "SHORT")
        self.assertEqual(len(checks), 0)
        sp.hooks._invalidated()
        self.hover((10, 0), "SHORT")
        self.assertEqual(len(checks), 1)
        self.ed.mode = "Post Edit"
        self.hover((10.1, 0), "SHORT")
        self.assertEqual(len(checks), 2)

    def test_snap_move(self):
        self.snapped("move", (-12, 0), (4.7, 0), B(1600, -2000, 7600, 2000))

    def test_snap_batch(self):
        self.select_left()
        first, = self.view.object_selection
        self.mouse(-12, 8)
        second, = self.view.object_selection
        self.view.object_selection = [first, second]
        self.mode("move")
        self.mouse(-12, 0)
        self.hover((4.7, 0))
        self.assertIn("snapped", ui.panel.status.text)
        self.mouse(4.7, 0)
        boxes = {editor.tag(s, editor.NET): s.bbox() for s in self.shapes.each()}
        self.assertEqual(boxes["A"], B(1600, -2000, 7600, 2000))
        self.assertEqual(boxes["C"], B(1600, 6000, 7600, 10000))
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)

    def test_snap_existing_error(self):
        self.assertIn("M1.W1", [v.rule for v in self.ed.base.report(True)])
        self.snapped("move", (-12, 0), (4.8, 0), B(1600, -2000, 7600, 2000))

    def test_snap_partial_edge(self):
        self.snapped("partial", (-9, 0), (7.7, 0), B(-15000, -2000, 7600, 2000))

    def test_snap_box_vertex(self):
        self.snapped("partial", (-9, 2), (7.7, 2), B(-15000, -2000, 7600, 2000))

    def test_snap_width(self):
        self.snapped("partial", (-12, 2), (-12, -0.3), B(-15000, -2000, -9000, -200), "M1.W1")

    def test_snap_modes_and_rejection(self):
        self.select_left()
        self.mode("move")
        self.mouse(-12, 0)
        self.ed.mode = "Notify"
        self.hover((4.7, 0), "M1.S1")
        self.ed.mode = "Post Edit"
        self.hover((4.8, 0))
        self.assertNotIn("snapped", ui.panel.status.text)
        self.ed.mode = "Enforce"
        self.hover((4.7, 0))
        self.assertIn("snapped", ui.panel.status.text)
        self.hover((5.9, 0), "M1.S1")
        self.hover((10, 0), "SHORT")
        self.mouse(10, 0)
        self.rejected()

    def test_snap_disabled(self):
        ui.panel.snap.checked = False
        self.select_left()
        self.mode("move")
        self.mouse(-12, 0)
        self.hover((4.7, 0), "M1.S1")
        self.mouse(4.7, 0)
        self.rejected()

    def test_spacing_then_cancel(self):
        ui.panel.snap.checked = False
        self.select_left()
        self.mode("move")
        self.mouse(-12, 0)
        self.hover((5, 0), "M1.S1")
        self.hover((4.5, 0))
        self.key(qt.Key_Escape)
        self.assertIsNone(sp.hooks.ed)
        self.assertFalse(sp.hooks.markers)
        self.assertEqual(self.state(), self.original)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(StockMove)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native move previews failed")
