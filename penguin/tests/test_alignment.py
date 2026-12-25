# SPDX-License-Identifier: GPL-3.0-or-later
"""#189 Alignment with nearby shapes in the stock tools, offscreen Qt events.

Synthetic TR-1um rectangles. A is the metal to draw on, B is a separate
shape whose edges, center and terminal supply the lines.
"""
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

import pya
from penguin import alignment, editor, landmarks, snap_pick, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from test_drawing_boundaries import compare

app, window, qt = gui.app, gui.window, gui.qt
panel, hooks = ui.panel, stock_preview.hooks
P, B, R = pya.Point, pya.Box, pya.Region
A = B(-20000, -10000, -12000, 10000)
SOURCE = B(4000, 3000, 10000, 9000)  # Center (7, 6).


class Witness(pya.EditorHooks):
    def create_shape(self, shape, view_trans):
        self.polygon = shape.polygon.dup()
        self.path = list(shape.path.each_point()) if shape.is_path() else None


spy = Witness()
spy.register("penguin.test-alignment")


class Alignment(unittest.TestCase):
    mouse, mode, key, state = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key, gui.StockGui.state

    @classmethod
    def setUpClass(cls):
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="alignment-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()

    def start(self, extra=(), angle="any"):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        self.top = ly.create_cell("ALIGN")
        cv.cell = self.top
        self.shapes = self.top.shapes(ly.layer(*editor.LAYERS["M1"]))
        for net, shape in (("A", A), ("B", SOURCE), *extra):
            editor.put(self.top, net, {"M1": R(shape)})
        self.ed = panel.add_editor(self.view, self.top)
        # The same pixels per µm whatever the dock leaves for the canvas. Pointer positions round to pixels.
        half = self.view.viewport_width() * 24 / 884
        self.view.zoom_box(pya.DBox(-half, -14, half, 14))
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS["M1"]:
                self.view.current_layer = layer
                break
            layer.next()
        self.assertFalse(layer.at_end())
        for key, value in (("edit-grid", "0.05"), ("edit-snap-to-objects", "false"), ("edit-path-width", "2"),
                           ("combine-mode", "add"), ("edit-path-ext-type", "flush"),
                           ("edit-connect-angle-mode", angle), ("edit-move-angle-mode", "any")):
            self.view.set_config(key, value)
        panel.mode.currentText = "Enforce"
        panel.protected.checked = panel.snap.checked = True
        gui.settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.original = self.state()

    def hover(self, x, y, mods=None):
        self.mouse(x, y, click=False, mods=mods)
        self.assertEqual(self.state(), self.original)
        return panel.status.text

    def lines(self):
        """Dashed guide lines, without the outlines of the reference shapes."""
        choice = (hooks.move.guides or [None])[0] if hooks.move else panel.tracking.selected
        return {g.axis: (g.at, g.kind) for g in choice.guides} if choice and hooks.guides else {}

    def held(self, press):
        gui.ctrl(self.canvas, press)

    def committed(self, polygon):
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertFalse([m for m in hooks.guides if not m._destroyed()])
        self.assertIn(str(polygon), [str(s.polygon) for s in self.shapes.each()])
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), self.original)
        window.cm_redo()
        self.assertEqual(self.state(), after)
        shapes = [("M1", s.polygon) for s in self.shapes.each() if not s.is_text()]
        local, official = compare(Path(tempfile.mkdtemp(prefix="align-", dir=os.environ.get("PENGUIN_RESULTS"))), shapes)
        self.assertEqual((local, official), ([], []))

    # Box

    def test_box_both_axes(self):
        self.start()
        self.mode("box")
        self.mouse(-14, -5)
        status = self.hover(1.0, 2.85)
        self.assertEqual(self.lines(), {"Y": (3000, "Edge")}, status)
        self.assertIn("Align Y M1 Edge", status)
        self.assertEqual(spy.polygon.bbox().top, 3000)
        status = self.hover(6.85, -1.0)
        self.assertEqual(self.lines(), {"X": (7000, "Center")}, status)
        self.mouse(6.85, -1.0)
        self.committed(pya.Polygon(B(-14000, -5000, 7000, -1000)))

    def test_intersection_of_two_lines(self):
        self.start([("C", B(-8000, -12000, -2000, -4000))])  # Center (-5, -8), top -4.
        self.mode("box")
        self.mouse(-14, 9)
        status = self.hover(-4.85, 3.15)
        self.assertEqual(self.lines(), {"X": (-5000, "Center"), "Y": (3000, "Edge")}, status)
        self.assertEqual(spy.polygon.bbox(), B(-14000, 3000, -5000, 9000))
        # Two lines, and a circle only at the center. The side is flush.
        kinds = [type(m).__name__ for m in hooks.guides]
        self.assertEqual((kinds.count("Through"), kinds.count("Node"), len(kinds)), (2, 1, 3))
        self.mouse(-4.85, 3.15)
        self.committed(pya.Polygon(B(-14000, 3000, -5000, 9000)))

    def test_illegal_line_is_not_used(self):
        # x=2.6 leaves exactly M1.S1 to B. C's right edge at x=2.7 does not.
        self.start([("C", B(-4000, -12000, 2700, -6000))])
        self.mode("box")
        self.mouse(-14, 5)
        self.hover(2.6, 8)
        self.assertNotIn("X", self.lines())
        self.assertFalse(hooks.faults)
        self.assertEqual(spy.polygon.bbox().right, 2600)
        self.mouse(2.6, 8)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)

    def test_release_off_and_modes(self):
        self.start()
        self.mode("box")
        self.mouse(-14, -5)
        self.hover(1.0, 2.85)
        self.held(True)
        self.assertEqual(self.lines(), {})
        self.assertLess(spy.polygon.bbox().top, 2950)
        self.held(False)
        self.assertEqual(spy.polygon.bbox().top, 3000)
        panel.snap.checked = False
        self.hover(1.05, 2.85)
        self.assertLess(spy.polygon.bbox().top, 2950)
        panel.snap.checked = True
        panel.mode.currentText = "Notify"
        self.hover(1.0, 2.85)
        self.assertLess(spy.polygon.bbox().top, 2950)

    def test_next_and_track(self):
        self.start()
        self.mode("box")
        self.mouse(-14, -5)
        self.hover(1.0, 2.85)
        self.key(qt.Key_T)  # Hold the shape of the current line.
        self.assertIsNotNone(panel.tracking.reference, panel.status.text)
        self.assertEqual(panel.tracking.reference.point, P(4000, 3000))
        self.assertIn("Tracking", self.hover(-3, 2.85))
        self.assertEqual(spy.polygon.bbox().top, 3000)
        self.key(qt.Key_T)
        self.assertIsNone(panel.tracking.reference)

    def test_next_line(self):
        self.start([("C", B(-6000, -13000, 0, -7000)), ("D", B(-9000, -13000, -7300, -7000))])
        self.mode("box")
        self.mouse(-14, -2)
        self.hover(-7.2, 1.0)
        self.assertEqual(self.lines(), {"X": (-7300, "Edge")}, panel.status.text)
        self.hover(-.1, 2.85)
        both = self.lines()
        self.assertEqual(set(both), {"X", "Y"}, panel.status.text)
        self.key(qt.Key_N)
        self.assertEqual(len(self.lines()), 1, panel.status.text)
        chosen = self.lines()
        self.mouse(-.1, 2.85)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        box, = [s.bbox() for s in self.shapes.each() if s.bbox().left == -14000]
        self.assertEqual(box.right == 0, "X" in chosen)
        self.assertEqual(box.top == 3000, "Y" in chosen)

    # Path

    def test_path_directions(self):
        self.start()
        self.mode("path")
        self.mouse(-14, -5)
        self.hover(6.85, -5)
        self.assertEqual(spy.path, [P(-14000, -5000), P(7000, -5000)], panel.status.text)
        self.key(qt.Key_Escape)
        # 45° inside A: only the length changes.
        self.view.set_config("edit-connect-angle-mode", "diagonal")
        self.mode("path")
        self.mouse(-18, -2)
        self.hover(-13.15, 2.85)
        # The outline is a polygon on the grid. Its 45° ray is exact.
        self.assertIn("45° polygon", panel.status.text)
        q = panel.tracking.selected.point
        self.assertLessEqual(q.distance(P(-13000, 3000)), 50)
        self.assertEqual(self.lines(), {"Y": (3000, "Edge")})
        self.key(qt.Key_Escape)
        # Free angle: the direction follows the pointer to within the grid. On M1 and M2 the wire
        # now bends at 45° instead (#294), so this is about the native tool on the other layers.
        hooks.steer.on = False
        self.addCleanup(setattr, hooks.steer, "on", True)
        self.view.set_config("edit-connect-angle-mode", "any")
        self.mode("path")
        self.mouse(-18, -2)
        self.hover(-15.5, 2.85)
        a, b = spy.path
        self.assertEqual(b.y, 3000, panel.status.text)
        self.held(True)
        _, raw = spy.path
        self.held(False)
        turn = math.atan2(b.y - a.y, b.x - a.x) - math.atan2(raw.y - a.y, raw.x - a.x)
        self.assertLess(abs(turn) * a.distance(b), 36)  # Half a grid step on each axis.

    def test_path_neighbor(self):
        """The end of a wire lines up with the first shape on its right, as wide as the wire. Not with the one behind."""
        self.start([("C", B(14000, 8600, 20000, 13000))], "ortho")  # Center 10.8. SOURCE ends at 9.
        self.mode("path")
        self.mouse(-13, 0)
        for y, want in ((8.5, {}), (10.7, {"Y": (10800, "Center")}), (6.1, {"Y": (6000, "Center")})):
            status = self.hover(0, y)
            self.assertEqual(self.lines(), want, status)

    def test_start_on_an_edge(self):
        """The metal on which a shape starts does not hide its neighbors, also just beside its edge."""
        self.start([("C", B(-3000, -8000, -1000, 12000))])  # Between A and SOURCE.
        self.mode("box")
        for x, want in ((-2.1, 3000), (-3.1, 3000), (-5, None)):
            status = self.hover(x, 2.9)
            self.assertEqual(self.lines().get("Y", (None,))[0], want, (x, status))

    def test_path_start_and_commit(self):
        self.start()
        self.mode("path")
        self.hover(-15, 5.85)
        self.assertEqual(self.lines(), {"Y": (6000, "Center")}, panel.status.text)
        self.mouse(-15, 5.85)
        self.hover(-5, 6)
        self.assertEqual(spy.path, [P(-15000, 6000), P(-5000, 6000)])
        self.mouse(-5, 6, double=True)
        self.committed(pya.Polygon(B(-15000, 5000, -5000, 7000)))

    def test_contact_does_not_change(self):
        # B's lower edge would bring the first corner from empty space to
        # nothing new, but A's right edge line must not connect a wire to C.
        self.start([("C", B(-12000, -13000, -6000, -11400))])
        self.mode("path")
        self.hover(-9, -11.25)
        q = panel.tracking.selected.point if panel.tracking.selected else P(-9000, -11250)
        self.assertTrue(q.y == -11400 or q.y == -11250, panel.status.text)
        self.mouse(-14, -9)
        self.hover(-9, -9.9)
        self.assertTrue(all(f.rule != "SHORT" for f in hooks.faults))

    # Polygon

    def test_polygon_free_and_closed(self):
        self.start()
        self.mode("polygon")
        self.mouse(-14, -5)
        self.mouse(-14, -1)
        self.mouse(-3, -1)
        self.hover(-3, -4.9)
        self.key(qt.Key_Escape)
        self.view.set_config("edit-connect-angle-mode", "ortho")
        self.mode("polygon")
        self.mouse(-14, -5)
        self.mouse(-14, -1)
        self.hover(6.85, -1)
        self.assertEqual(self.lines(), {"X": (7000, "Center")}, panel.status.text)
        self.assertEqual(spy.polygon.bbox(), B(-14000, -5000, 7000, -1000))
        self.mouse(6.85, -1, double=True)
        self.committed(pya.Polygon(B(-14000, -5000, 7000, -1000)))

    # Move and Partial

    def pick(self, tool, x, y):
        if tool == "move":
            self.mode("select")
            self.mouse(x, y)
        self.mode(tool)
        self.mouse(x, y)

    MOVED = ("C", B(-6000, -9000, -2000, -5000))

    def test_move_edge_and_center(self):
        self.start([self.MOVED])
        self.pick("move", -4, -7)
        status = self.hover(6.85, -6)  # Center 7, bottom -8.
        self.assertEqual(self.lines(), {"X": (7000, "Center")}, status)
        status = self.hover(-1.9, 1.15)
        self.assertEqual(self.lines(), {"Y": (3000, "Edge")}, status)
        status = self.hover(-3.9, 5.85)  # Almost straight up: also its own column.
        self.assertEqual(self.lines(), {"X": (-4000, "Start"), "Y": (6000, "Center")}, status)
        self.held(True)
        moved, = hooks.move.final[2].values()
        self.assertEqual(moved.bbox().center().y, 5850)
        self.held(False)
        moved, = hooks.move.final[2].values()
        self.assertEqual(moved.bbox().center().y, 6000)
        self.mouse(-3.9, 5.85)
        self.committed(pya.Polygon(B(-6000, 4000, -2000, 8000)))

    def test_move_keeps_an_axis(self):
        self.start([("C", B(-6000, -9100, -2000, -5100))])
        self.pick("move", -4, -7)
        # A straight move keeps y, although other lines are close to it.
        self.hover(6.85, -7)
        moved, = hooks.move.final[2].values()
        self.assertEqual(moved.bbox(), B(5000, -9100, 9000, -5100))

    def test_move_two_shapes(self):
        self.start([self.MOVED, ("C", B(-500, -9000, 1500, -5000))])
        self.mode("select")
        self.mouse(-4, -7)
        self.mouse(0, -7, mods=qt.ShiftModifier)
        self.mode("move")
        self.mouse(-4, -7)
        status = self.hover(-3, 1.15)
        self.assertEqual(self.lines(), {"Y": (3000, "Edge")}, status)
        self.assertEqual({p.bbox().top for p in hooks.move.final[2].values()}, {3000})
        polygon = next(iter(hooks.move.final[2].values())).dup()
        self.mouse(-3, 1.15)
        self.committed(polygon)

    def test_partial_center_and_corner(self):
        self.start([self.MOVED])
        self.pick("partial", -2, -7)
        status = self.hover(6.85, -7)
        self.assertEqual(self.lines(), {"X": (7000, "Center")}, status)
        self.mouse(6.85, -7)
        self.committed(pya.Polygon(B(-6000, -9000, 7000, -5000)))

    def test_partial_box_corner(self):
        self.start([self.MOVED])
        # Two edges of the box form a corner. A single vertex stays free.
        self.mode("partial")
        self.mouse(-2, -7, mods=qt.ShiftModifier)
        self.mouse(-4, -5, mods=qt.ShiftModifier)
        self.mouse(-2, -5)
        status = self.hover(1, 2.85)
        self.assertEqual(self.lines(), {"Y": (3000, "Edge")}, status)
        self.mouse(1, 2.85)
        self.committed(pya.Polygon(B(-6000, -9000, 1000, 3000)))

    # Crowded places

    def test_calm_in_a_crowd(self):
        crowd = [(f"N{i}", B(-9000 + 3150 * i, -13000 + 150 * i, -7000 + 3150 * i, -11000 + 150 * i)) for i in range(9)]
        self.start(crowd)
        self.mode("box")
        self.mouse(-14, -5)
        tol = snap_pick.LEAVE * landmarks.pixel_size(self.ed)
        seen, slow = [], []
        for i in range(240):
            x = -9 + i * .05
            before = time.perf_counter()
            self.hover(x, 1.0)
            slow.append(time.perf_counter() - before)
            right = spy.polygon.bbox().right / 1000
            self.assertLessEqual(abs(right - x), tol + .05, panel.status.text)
            self.assertLessEqual(len(self.lines()), 2)
            seen.append(right)
        # A steady hand never moves the corner back.
        self.assertEqual(seen, sorted(seen))
        # A trembling hand between two lines stays on one of them.
        for x in (-7.0, -5.85, -3.85, -2.5):
            at = set()
            for k in range(8):
                self.hover(x + .05 * (k % 2), 1.0)
                at.add(spy.polygon.bbox().right)
            if any(v % 50 for v in at) or self.lines():
                self.assertEqual(len(at), 1, (x, at))
        slow.sort()
        plain = []
        with mock.patch.object(alignment, "lines", lambda *_, **__: []):
            for i in range(240):
                before = time.perf_counter()
                self.hover(-9 + i * .05, 1.0)
                plain.append(time.perf_counter() - before)
        plain.sort()
        print(f"without lines p50 {plain[120]*1e3:.1f} ms p95 {plain[228]*1e3:.1f} ms")
        print(f"crowded hover p50 {slow[120]*1e3:.1f} ms p95 {slow[228]*1e3:.1f} ms")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Alignment)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Alignment checks failed")
