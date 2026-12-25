# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise native shape proposals, their final geometry and undo using Qt."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui

# These checks read the aids that are off by default.
ui.panel.details.checked = True

if os.environ.get("PENGUIN_RESULTS"):
    gui.results = Path(tempfile.mkdtemp(prefix="native-snap-", dir=os.environ["PENGUIN_RESULTS"]))

app, window = gui.app, gui.window
panel, hooks = ui.panel, stock_preview.hooks
P, B, R = pya.Point, pya.Box, pya.Region


class NativeSnap(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key
    state = gui.StockGui.state

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        # The native corrections also serve GC and rules outside the keepout area of M1 and M2 (#294).
        stock_preview.hooks.steer.on = False

    def setUp(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        self.top = ly.create_cell("SNAP")
        cv.cell = self.top
        self.shapes = self.top.shapes(ly.layer(*editor.LAYERS["M1"]))
        left, right = B(-15000, -7000, -9000, 7000), B(9000, -7000, 15000, 7000)
        if self._testMethodName == "test_preserve_only_contact":
            left, right = B(7650, 4000, 12000, 6500), B(9000, -2000, 15000, 2000)
        if self._testMethodName == "test_decimal_grid":
            right = B(18000, -7000, 22000, 7000)
        pad = R(left)
        if self._testMethodName == "test_notch":
            pad = (pad + R(B(-10000, 3000, 4000, 5000))).merged()
        editor.put(self.top, "A", {"M1": pad})
        editor.put(self.top, "B", {"M1": R(right)})
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(-24, -14, 24, 14))
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS["M1"]:
                self.view.current_layer = layer
                break
            layer.next()
        self.assertFalse(layer.at_end())
        gui.settle()  # KLayout now recalls the wire that an earlier test drew on this layer.
        for key, value in (("edit-grid", "0.1"), ("edit-snap-to-objects", "false"),
                           ("edit-path-width", "2"), ("combine-mode", "add"),
                           ("edit-path-ext-type", "flush"), ("edit-connect-angle-mode", "any")):
            self.view.set_config(key, value)
        panel.snap.checked = True
        gui.settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.original = self.state()

    def corrected(self, x, y):
        self.mouse(x, y, click=False)
        self.assertIn("snapped", panel.status.text,
                      panel.status.text + " · rebuild the Penguin edt library if no correction is offered")
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertEqual(self.state(), self.original)

    def position(self, x, y):
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        return pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))

    def press_here(self, x, y, double=False):
        """Release an edit at the last hover without another MouseMove."""
        pos = self.position(x, y)
        for press in ([pya.QEvent.MouseButtonPress, pya.QEvent.MouseButtonDblClick] if double
                      else [pya.QEvent.MouseButtonPress]):
            for event, held in ((press, gui.qt.LeftButton), (pya.QEvent.MouseButtonRelease, gui.qt.NoButton)):
                app.sendEvent(self.canvas, pya.QMouseEvent(event, pos, gui.qt.LeftButton, held, gui.qt.NoModifier))
                gui.settle()

    def committed(self, expected):
        self.assertEqual(self.shapes.size(), 3, self.ed.rejected)
        actual, = [s for s in self.shapes.each() if not editor.tag(s, editor.NET)]
        self.assertEqual(actual.bbox(), expected)
        self.assertFalse(hooks.markers)
        self.assertFalse(hooks.ghosts)
        self.assertFalse(self.ed.guard.vetoed)
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), self.original)
        window.cm_redo()
        self.assertEqual(self.state(), after)
        self.assertFalse(hooks.ghosts)

    def test_box(self):
        self.mode("box")
        self.mouse(-10, -1)
        self.corrected(7.7, 1)
        self.mouse(7.7, 1)
        self.committed(B(-10000, -1000, 7600, 1000))

    def test_exact_limit_and_legal_position(self):
        self.mode("box")
        self.mouse(-10, -1)
        self.corrected(7.7, 1)
        self.mouse(7.6, 1, click=False)
        self.assertNotIn("snapped", panel.status.text)
        self.assertFalse(hooks.faults, panel.status.text)
        self.mouse(7.5, 1)
        self.committed(B(-10000, -1000, 7500, 1000))

    def test_decimal_grid(self):
        self.mode("box")
        self.mouse(-10, -1)
        self.corrected(16.7, 1)
        self.mouse(16.7, 1)
        self.committed(B(-10000, -1000, 16600, 1000))

    def test_width(self):
        self.mode("box")
        self.mouse(-10, 0)
        self.corrected(3, 1.7)
        self.mouse(3, 1.7)
        self.committed(B(-10000, 0, 3000, 1800))

    def test_notch(self):
        self.mode("box")
        self.mouse(-10, -3)
        self.corrected(4, 1.7)
        self.assertNotIn("M1.S1", panel.status.text)  # The snap avoided the violation.
        self.assertEqual(panel.notice.text, "")
        self.assertTrue(hooks.ghosts)
        self.mouse(4, 1.7)
        self.committed(B(-10000, -3000, 4000, 1600))

    def test_wide_spacing(self):
        self.mode("box")
        self.mouse(-10, -6)
        self.corrected(7.1, 6)
        # #294: the box stops at the exact spacing without marks on the way.
        self.assertIn("snapped (7, 6)", panel.status.text)
        self.assertFalse(hooks.ghosts)
        self.mouse(7.1, 6)
        self.committed(B(-10000, -6000, 7000, 6000))

    def test_other_net(self):
        self.mode("box")
        self.mouse(-10, -1)
        self.corrected(7.7, 1)
        self.mouse(10, 1, click=False)
        self.assertEqual(hooks.faults[0].nets, ("A", "B"))
        self.assertIn("SHORT", panel.status.text)
        self.assertFalse(hooks.ghosts)
        self.assertIn("DRC and LVS", panel.status.text)
        self.mouse(10, 1)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)

    def test_preserve_only_contact(self):
        # Shrinking to x=7.6 would disconnect the candidate from A entirely.
        self.mode("box")
        self.mouse(0, -1)
        self.mouse(7.7, 5, click=False)
        self.assertIn("M1 · A", panel.status.text)
        self.assertNotIn("snapped", panel.status.text)
        self.assertTrue(hooks.faults)
        self.mouse(7.7, 5)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)

    def test_snap_off_after_hover(self):
        self.mode("box")
        self.mouse(-10, -1)
        self.corrected(7.7, 1)
        panel.snap.checked = False
        self.press_here(7.7, 1)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)

    def test_centered_and_square_boxes(self):
        for start, end, modifier in (((-1, 0), (7.7, 1), gui.qt.ShiftModifier),
                                     ((-10, -7), (7.1, 10.1), gui.qt.ControlModifier)):
            self.mode("box")
            self.mouse(*start)
            app.sendEvent(self.canvas, pya.QMouseEvent(pya.QEvent.MouseMove, self.position(*end),
                                                      gui.qt.NoButton, gui.qt.NoButton, modifier))
            gui.settle()
            self.assertIn("free corners", panel.status.text)
            self.assertTrue(hooks.faults)
            self.key(gui.qt.Key_Escape)
            self.assertEqual(self.state(), self.original)

    def test_path_mode_change_after_hover(self):
        self.mode("path")
        self.mouse(-10, 0)
        self.corrected(7.7, 0)
        panel.mode.currentText = "Notify"
        self.press_here(7.7, 0, double=True)
        self.committed(B(-10000, -1000, 7700, 1000))

    def test_new_obstacle_after_hover(self):
        self.mode("box")
        self.mouse(-10, -1)
        self.corrected(7.7, 1)
        editor.put(self.top, "C", {"M1": R(B(0, -1000, 2000, 1000))})
        changed = self.state()
        self.press_here(7.7, 1)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), changed)

    def test_modes(self):
        for mode in ("Notify", "Post Edit"):
            panel.mode.currentText = mode
            self.mode("box")
            self.mouse(-10, -1)
            self.mouse(7.7, 1, click=False)
            self.assertNotIn("snapped", panel.status.text)
            self.assertEqual(bool(hooks.faults), mode == "Notify")
            self.mouse(7.7, 1)
            self.committed(B(-10000, -1000, 7700, 1000))
            window.cm_undo()
            panel.tick()

    def test_unprotected(self):
        panel.protected.checked = False
        self.mode("box")
        self.mouse(-10, -1)
        self.mouse(7.7, 1)
        self.committed(B(-10000, -1000, 7700, 1000))

    def test_path(self):
        self.mode("path")
        self.mouse(-10, 0)
        self.corrected(7.7, 0)
        self.mouse(7.7, 0, double=True)
        self.committed(B(-10000, -1000, 7600, 1000))

    def test_square_cap(self):
        self.view.set_config("edit-path-ext-type", "square")
        self.view.set_config("edit-connect-angle-mode", "ortho")
        self.mode("path")
        self.mouse(-10, 0)
        self.corrected(6.7, 0)
        self.mouse(6.7, 0, double=True)
        self.committed(B(-11000, -1000, 7600, 1000))

    def test_automatic_polygon_closure(self):
        self.view.set_config("edit-connect-angle-mode", "ortho")
        self.mode("polygon")
        self.mouse(-10, -1)
        self.mouse(-10, 1)
        self.corrected(7.7, 1)
        self.mouse(7.7, 1, double=True)
        self.committed(B(-10000, -1000, 7600, 1000))

    def test_polygon_free_corner(self):
        self.mode("polygon")
        self.mouse(-10, -1)
        self.mouse(-10, 1)
        self.mouse(7.6, 1)
        self.corrected(7.7, -1)
        self.mouse(7.7, -1, double=True)
        self.committed(B(-10000, -1000, 7600, 1000))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativeSnap)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native corrections failed")
