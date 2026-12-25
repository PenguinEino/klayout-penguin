# SPDX-License-Identifier: GPL-3.0-or-later
"""A rejected Path, Polygon or Box stays on the canvas until it is legal or cancelled."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import pya
from penguin import editor, stock_click, stock_draw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_move_veto import MoveVeto, gui, hooks, panel, window

qt = gui.qt
# Everything before the last point, a last point on net B and a legal one.
DRAWINGS = {
    "path": ([(-12, 0), (0, 0)], (12, 0), (0, 6)),
    "polygon": ([(-12, -1), (-12, 1), (0, 1)], (12, 1), (0, -1)),
    "box": ([(-12, -1)], (12, 1), (0, 1)),
}


class KeepDrawing(unittest.TestCase):
    fixture, stop_observing, state = MoveVeto.fixture, MoveVeto.stop_observing, MoveVeto.state
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        MoveVeto.setUpClass.__func__(cls)

    def setUp(self):
        self.fixture()
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS["M1"]:
            node.next()
        self.view.current_layer = node
        for key, value in (("edit-path-width", "2"), ("edit-path-ext-type", "flush"), ("combine-mode", "add"),
                           ("edit-connect-angle-mode", "any")):
            self.view.set_config(key, value)
        self.addCleanup(self.view.set_config, "combine-mode", "add")
        gui.settle()
        panel.tick()
        self.shapes = self.top.shapes(self.top.layout().layer(*editor.LAYERS["M1"]))

    def content(self):
        return sorted(str(s) for s in self.shapes.each())

    def finish(self, tool, point, how):
        if how == "enter":
            self.mouse(*point, click=False)
            self.key(qt.Key_Return)
        else:
            self.mouse(*point, double=tool != "box")

    def begin(self, tool, points):
        self.mode(tool)
        for point in points:
            self.mouse(*point)

    def rejected(self, tool, point, how, before):
        self.finish(tool, point, how)
        self.assertEqual(self.state()[:3] + self.state()[4:6], before[:3] + before[4:6], panel.status.text)
        self.assertFalse(self.view.is_transacting())
        self.assertIsNone(hooks.ed)
        self.assertFalse(hooks.markers)

    def undo(self):
        window.call_menu("cm_undo")
        gui.settle()
        panel.tick()

    def reference(self, tool, points, how, combine):
        """The same drawing without the rejected attempt."""
        self.view.set_config("combine-mode", combine)
        original = self.content()
        self.begin(tool, points[:-1])
        self.finish(tool, points[-1], how)
        result = self.content()
        self.assertNotEqual(result, original)
        self.undo()
        self.assertEqual(self.content(), original)
        return result

    def attempt(self, tool, how="double", combine="add", early=True):
        points, bad, good = DRAWINGS[tool]
        expected = self.reference(tool, [*points, good], how, combine)
        self.begin(tool, points)
        before = self.state()
        if early:
            self.rejected(tool, bad, how, before)
            self.assertEqual(self.state(), before)
            self.assertIn("Rejected", panel.status.text)
            self.assertTrue(panel.focus)
        else:
            # The earlier checks give up. The transaction guard has to reject.
            with patch.object(stock_draw, "assess", side_effect=ValueError("injected")) as check, \
                    patch.object(stock_click, "assess", return_value=None):
                self.rejected(tool, bad, how, before)
            check.assert_called_once()
            panel.tick()
            self.assertIn("Rejected", panel.status.text)
        # The next motion previews the kept points.
        self.mouse(*bad, click=False)
        self.assertIs(hooks.ed, self.ed)
        # Merging both pads into one polygon loses the net of one of them.
        self.assertIn(hooks.faults[0].rule, ("SHORT",) if combine == "add" else ("SHORT", "UNKNOWN"),
                      panel.status.text)
        self.mouse(*good, click=False)
        self.assertFalse(hooks.faults, panel.status.text)
        self.finish(tool, good, how)
        self.assertEqual(self.content(), expected, panel.status.text)
        self.assertIsNone(hooks.ed)
        # Finished: motion does not draw any more, and one step undoes it.
        self.mouse(*bad, click=False)
        self.assertIsNone(hooks.ed)
        self.undo()
        self.assertEqual(self.state()[0], before[0])

    def test_continue_after_early_veto(self):
        for tool in DRAWINGS:
            for how in ("double", "enter"):
                with self.subTest(tool=tool, how=how):
                    self.attempt(tool, how)

    def test_continue_after_transaction_guard(self):
        for tool in DRAWINGS:
            for how in ("double", "enter"):
                with self.subTest(tool=tool, how=how):
                    self.attempt(tool, how, early=False)

    def test_continue_boolean(self):
        for tool in DRAWINGS:
            for early in (True, False):
                with self.subTest(tool=tool, early=early):
                    self.attempt(tool, combine="merge", early=early)

    def test_angle_modes(self):
        for mode in ("ortho", "diagonal"):
            self.view.set_config("edit-connect-angle-mode", mode)
            for tool in ("path", "polygon"):
                for how in ("double", "enter"):
                    with self.subTest(mode=mode, tool=tool, how=how):
                        self.attempt(tool, how)

    def keeps_previous_point(self, tool, points, bad, good, modifier=None):
        """The rejected click must not have moved the point before it."""
        expected = self.reference(tool, [*points, good], "double", "add")
        for how in ("double", "enter"):
            with self.subTest(tool=tool, how=how):
                self.begin(tool, points)
                before = self.state()
                self.mouse(*bad, click=how == "double", double=how == "double",
                           mods=modifier or qt.NoModifier)
                if how == "enter":
                    self.key(qt.Key_Return)
                self.assertEqual(self.state()[:3], before[:3])
                self.assertIn("Rejected", panel.status.text)
                self.finish(tool, good, "double")
                self.assertEqual(self.content(), expected, panel.status.text)
                self.undo()

    def test_orthogonal_rejection(self):
        """An orthogonal segment brings its own corner along."""
        editor.put(self.top, "B", {"M1": pya.Region(pya.Box(-13000, -9000, -11000, -6000))})
        gui.settle()
        panel.tick()
        self.view.set_config("edit-connect-angle-mode", "ortho")
        self.keeps_previous_point("path", [(-12, 0), (0, 0)], (-12, -8), (0, 6))

    def test_shift_rejection(self):
        """Shift for the rejected click only."""
        self.keeps_previous_point("path", [(-12, 0), (0, 0)], (12, 1), (0, 6), qt.ShiftModifier)
        self.keeps_previous_point("polygon", [(-12, -1), (-12, 1), (0, 1)], (12, -1.5), (0, -1), qt.ShiftModifier)

    def test_released_snap(self):
        """Holding Ctrl goes on for the kept drawing. Letting go ends it."""
        points, bad, good = DRAWINGS["path"]
        tracking = panel.tracking
        self.addCleanup(setattr, panel.snap, "checked", panel.snap.checked)
        self.begin("path", points)
        panel.snap.checked = True
        self.mouse(*bad, click=False)
        self.addCleanup(gui.ctrl, self.canvas, False)
        gui.ctrl(self.canvas, True)
        self.assertTrue(tracking.released)
        self.mouse(*bad, double=True)
        self.assertIn("Rejected", panel.status.text)
        self.assertTrue(tracking.released)
        self.mouse(*good, click=False)
        self.assertTrue(tracking.released)
        self.finish("path", bad, "double")
        self.assertTrue(tracking.released)
        gui.ctrl(self.canvas, False)
        self.assertFalse(tracking.released)
        self.key(qt.Key_Escape)

    def test_repeated_rejection(self):
        for tool, (points, bad, good) in DRAWINGS.items():
            with self.subTest(tool=tool):
                expected = self.reference(tool, [*points, good], "double", "add")
                self.begin(tool, points)
                before = self.state()
                for how in ("double", "enter", "double"):
                    self.rejected(tool, bad, how, before)
                self.finish(tool, good, "double")
                self.assertEqual(self.content(), expected)
                self.undo()

    def test_backspace_and_escape(self):
        points, bad, _ = DRAWINGS["path"]
        expected = self.reference("path", [(-12, 0), (-12, 8)], "double", "add")
        self.begin("path", points)
        before = self.state()
        self.rejected("path", bad, "double", before)
        self.key(qt.Key_Backspace)
        self.finish("path", (-12, 8), "double")
        self.assertEqual(self.content(), expected)
        self.undo()
        for tool, (points, bad, _) in DRAWINGS.items():
            with self.subTest(tool=tool):
                self.begin(tool, points)
                before = self.state()
                self.rejected(tool, bad, "double", before)
                window.call_menu("cm_cancel")
                gui.settle()
                self.mouse(*bad, click=False)
                self.assertIsNone(hooks.ed)
                self.assertEqual(self.state(), before)

    def test_double_click_after_backspace(self):
        """Backspace between the two halves of a double click also takes back the first one."""
        for tool, points, rest in (("path", [(-12, 0), (12, 0), (12, 5)], [(-12, 8)]),
                                   ("polygon", [(-12, -1), (-12, 1), (12, 1), (12, 5)], [(0, 1), (0, -1)])):
            with self.subTest(tool=tool):
                expected = self.reference(tool, [*points[:-2], *rest], "double", "add")
                # The click check gives up. Finishing has to reject.
                with patch.object(stock_click, "assess", return_value=None):
                    self.begin(tool, points)
                    self.key(qt.Key_Backspace)
                    pixel = self.view.viewport_trans() * pya.DPoint(*points[-1])
                    scale = self.view.viewport_width() / self.canvas.width
                    at = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
                    gui.app.sendEvent(self.canvas, pya.QMouseEvent(pya.QEvent.MouseButtonDblClick, at, qt.LeftButton,
                                                                   qt.LeftButton, qt.NoModifier))
                    gui.settle()
                self.assertIn("Rejected", panel.status.text)
                for point in rest[:-1]:
                    self.mouse(*point)
                self.finish(tool, rest[-1], "double")
                self.assertEqual(self.content(), expected, panel.status.text)
                self.undo()

    def test_undo_drops_the_drawing(self):
        """Undo takes the drawing back point by point, and only then what was there before."""
        expected = self.content()
        self.reference("box", [(-12, -1), (0, 1)], "double", "add")
        self.begin("box", [(-12, -1)])
        self.finish("box", (0, 1), "double")
        points, bad, _ = DRAWINGS["path"]
        before = self.content()
        self.begin("path", points)
        self.rejected("path", bad, "double", self.state())
        for _ in points:
            self.mouse(0, 6, click=False)
            self.assertIsNotNone(hooks.ed)  # Still drawing.
            self.undo()
            self.assertEqual(self.content(), before)
        self.mouse(0, 6, click=False)
        self.assertIsNone(hooks.ed)
        self.undo()
        self.assertEqual(self.content(), expected)
        self.mouse(0, 6, click=False)
        self.assertIsNone(hooks.ed)

    def test_empty_boolean_finishes(self):
        """An operation that changes nothing is not a rejection."""
        self.view.set_config("combine-mode", "erase")
        before = self.content()
        self.begin("box", [(-2, 5)])
        self.finish("box", (2, 9), "double")
        self.assertEqual(self.content(), before)
        self.mouse(4, 9, click=False)
        self.assertIsNone(hooks.ed)

    def test_unprotected(self):
        """Without protection the same clicks add the shape at once."""
        panel.protected.checked = False
        self.addCleanup(setattr, panel.protected, "checked", True)
        for tool, (points, bad, _) in DRAWINGS.items():
            with self.subTest(tool=tool):
                before = self.shapes.size()
                self.begin(tool, points)
                self.finish(tool, bad, "double")
                self.assertEqual(self.shapes.size(), before + 1)
                self.mouse(0, 6, click=False)
                self.assertEqual(self.shapes.size(), before + 1)
                self.undo()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(KeepDrawing)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Continuing a rejected drawing failed")
