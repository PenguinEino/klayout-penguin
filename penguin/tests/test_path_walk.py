# SPDX-License-Identifier: GPL-3.0-or-later
"""Walk around in the stock Path: stop, pass, Backspace, vias and sign-off.

Synthetic Qt input, offscreen. The DRC deck is the official one. The cases of
the router test are repeated with the stock tool.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, landmarks, router, stock_preview, ui, verify, wording
from penguin.physical import Anchor

sys.path.insert(0, str(Path(__file__).resolve().parent))
from busy_clock import busy
import test_native_snap as native
import test_path_via as via
import test_router
import test_stock_gui as gui
from test_gate_trim import official

window, panel, hooks, qt = gui.window, ui.panel, stock_preview.hooks, gui.qt
B, P, R = pya.Box, pya.Point, pya.Region
LIMIT = "No way around found"


class Spy(pya.EditorHooks):
    """What the canvas shows, for comparison with the finished shape."""
    def create_shape(self, shape, view_trans):
        self.path = shape.path.dup() if shape.is_path() else None
        self.polygon = shape.polygon


class Walking(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key
    state = gui.StockGui.state
    width, wire = via.PathVia.width, via.PathVia.wire

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        cls.spy = Spy()
        cls.spy.register("penguin.test-path-walk")

    def prepare(self):
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        self.addCleanup(setattr, panel.detour, "checked", False)
        self.addCleanup(setattr, hooks.walk, "vertical", False)
        panel.detour.checked = True
        hooks.walk.vertical = False
        self.mode("path")
        self.width("2")
        self.before = verify.revision(self.top)

    def signoff(self, layers=("M1", "M2", "V1")):
        self.assertFalse(self.ed.guard.vetoed, panel.status.text)
        self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"])
        folder = Path(tempfile.mkdtemp(dir=os.environ.get("PENGUIN_RESULTS")))
        codes = official(self.top, folder)
        gui.record(case=self._testMethodName, codes=dict(codes))
        self.assertFalse({c for c in codes if c.startswith(layers)}, codes)

    def hover(self, x, y):
        self.mouse(x, y, click=False)
        self.assertFalse([f for f in hooks.faults if f.rule != "GC.ANT"], panel.status.text)
        return self.spy.path and [p for p in self.spy.path.each_point()]

    def finish(self, x, y, layer="M1", signoff=True):
        """Click what is on display, finish it, and check one step of history."""
        self.hover(x, y)
        shown = R(self.spy.polygon)
        before = verify.revision(self.top)
        old = R(self.top.begin_shapes_rec(self.top.layout().layer(*editor.LAYERS[layer]))).merged()
        self.mouse(x, y, double=True)
        after = verify.revision(self.top)
        self.assertNotEqual(before, after, panel.status.text)
        now = R(self.top.begin_shapes_rec(self.top.layout().layer(*editor.LAYERS[layer]))).merged()
        self.assertTrue((now ^ (old + shown).merged()).is_empty(), (now, shown))
        # A drawing with vias is one step, too.
        window.cm_undo()
        gui.settle()
        self.assertEqual(verify.revision(self.top), self.before if layer == "M2" else before)
        window.cm_redo()
        gui.settle()
        self.assertEqual(verify.revision(self.top), after)
        if signoff:
            self.signoff()
        return shown


class PathWalk(Walking):
    def setUp(self):
        native.NativeSnap.setUp(self)
        self.prepare()

    add = via.PathVia.add
    position, press_here = native.NativeSnap.position, native.NativeSnap.press_here

    def refused(self, x, y, reason=LIMIT):
        """The click names the reason and leaves the line as it was."""
        with patch.object(editor.Guard, "validate", autospec=True) as guard:
            self.mouse(x, y)
            guard.assert_not_called()
        self.assertIn("Rejected", panel.status.text)
        self.assertIn(reason, panel.status.text)
        self.assertEqual(verify.revision(self.top), self.before)

    def test_off(self):
        """Without the option nothing leads around. The wire ends in front of the obstacle (#294)."""
        panel.detour.checked = False
        self.mouse(-12, 0)
        with patch.object(router, "route") as search:
            self.mouse(20, 0, click=False)
            self.mouse(20, 0)
            search.assert_not_called()
        self.assertFalse(hooks.faults, panel.status.text)
        # The other net begins at x = 9. The spacing is 1.4.
        self.assertAlmostEqual(hooks.steer.end().x, 7.6)
        self.assertNotIn(LIMIT, panel.status.text)
        # The click added that one point, and nothing around the obstacle.
        self.mouse(7.6, 0, click=False)
        self.assertEqual({(p.x, p.y) for p in self.spy.path.each_point()}, {(-12000, 0), (7600, 0)})

    def test_straight_is_native(self):
        self.mouse(-12, 0)
        with patch.object(router, "route") as search:
            self.assertEqual(self.hover(0, 0), [P(-12000, 0), P(0, 0)])
            search.assert_not_called()
        self.finish(0, 0)

    def test_around(self):
        self.mouse(-12, 0)
        points = self.hover(20, 0)
        self.assertEqual((points[0], points[-1]), (P(-12000, 0), P(20000, 0)))
        self.assertGreaterEqual(len(points), 4)
        # 1.4 µm of clearance and half of the width beside the pad.
        self.assertEqual(max(abs(p.y) for p in points), 9400)
        self.assertIn("Walk around", panel.status.text)
        self.finish(20, 0)
        self.assertEqual(editor.snapshot(self.top, None).probe("M1", P(19900, 0)), {"A"})

    def test_enter(self):
        self.mouse(-12, 0)
        points = self.hover(20, 0)
        self.key(qt.Key_Return)
        self.assertEqual([list(p.each_point()) for p in self.wire("M1")], [points])
        self.signoff()

    def test_backspace(self):
        """One click with several bends is one step back."""
        self.mouse(-12, 0)
        self.mouse(0, 0)
        first = self.hover(20, 0)
        self.mouse(20, 0)
        self.assertEqual(self.hover(20, 8)[:-1], first)
        self.mouse(20, 8)
        self.key(qt.Key_Backspace)
        self.assertEqual(self.hover(20, 8)[:-1], first)
        self.key(qt.Key_Backspace)
        self.assertEqual(self.hover(0, 5), [P(-12000, 0), P(0, 0), P(0, 5000)])
        self.assertEqual(self.hover(20, 0), first)
        self.finish(20, 0)

    def test_consecutive(self):
        """A second detour starts from the first and goes back alone."""
        self.add("C", "M1", 19800, -14000, 21800, 4000)
        self.view.zoom_box(pya.DBox(-30, -18, 30, 18))
        self.mouse(-12, 0)
        first = self.hover(17.4, 11)
        self.mouse(17.4, 11)
        second = self.hover(25, -3)
        self.assertEqual(second[:len(first)], first)
        self.assertGreaterEqual(len(second), len(first) + 1)
        self.mouse(25, -3)
        self.key(qt.Key_Backspace)
        self.assertEqual(self.hover(25, -3), second)
        self.finish(25, -3)

    def test_posture(self):
        """Slash turns the first corner. The other one is used when it is blocked."""
        self.mouse(-12, 0)
        self.assertEqual(self.hover(0, 10)[1], P(0, 0))
        self.key(qt.Key_Slash)
        self.assertEqual(self.hover(0, 10)[1], P(-12000, 10000))
        self.key(qt.Key_Slash)
        self.assertEqual(self.hover(0, 10)[1], P(0, 0))
        self.finish(0, 10)

    def test_orthogonal(self):
        """The bend also reaches the pointer when KLayout allows no slope."""
        self.view.set_config("edit-connect-angle-mode", "ortho")
        self.mouse(-12, 0)
        self.assertEqual(self.hover(0, 10), [P(-12000, 0), P(0, 0), P(0, 10000)])
        self.assertEqual(self.hover(20, 3)[-1], P(20000, 3000))
        self.finish(20, 3)

    def test_diagonal(self):
        """A legal 45° segment stays. A blocked one goes around."""
        self.mouse(-12, 0)
        self.mouse(-4, 0)
        self.hover(4, 8)
        # The grid correction supplies a polygon along the slope.
        self.assertFalse(self.spy.polygon.inside(P(4000, 0)) or self.spy.polygon.inside(P(-4000, 8000)))
        self.assertTrue(self.spy.polygon.inside(P(0, 4000)))
        self.finish(4, 8)

    def test_diagonal_then_around(self):
        self.mouse(-12, 0)
        self.mouse(-4, 0)
        self.mouse(0, 4)
        self.hover(20, 4)
        self.assertGreater(abs(self.spy.polygon.bbox().top), 9000)
        self.finish(20, 4)

    def test_wide(self):
        self.width("6")
        self.mouse(-12, 0)
        points = self.hover(21, 0)
        self.assertGreaterEqual(max(abs(p.y) for p in points), 7000 + 3000 + 1400)
        self.finish(21, 0)

    def test_odd_width(self):
        """Every edge stays on the grid with an odd number of grid steps."""
        self.width("1.85")
        self.mouse(-12, 0)
        self.hover(4, 0)
        self.assertTrue(R(self.spy.polygon).grid_check(50, 50).is_empty())
        self.mouse(4, 0)
        self.hover(20, 0)
        self.assertGreater(max(abs(p.y) for p in self.spy.path.each_point()), 7000)
        self.assertTrue(R(self.spy.polygon).grid_check(50, 50).is_empty())
        self.finish(20, 0)

    def channel(self, gap):
        """A ring with one gap beside the line."""
        ring = R(B(-5000, -8000, 7000, 8000)) - R(B(-3000, -6000, 5000, 6000)) - R(B(-5000, 0, -3000, gap))
        editor.put(self.top, "C", {"M1": ring})
        gui.settle()
        panel.tick()
        self.before = verify.revision(self.top)

    def test_exact_channel(self):
        self.channel(4800)
        self.mouse(-12, 0)
        self.assertIn(2400, {p.y for p in self.hover(2, -2)})
        self.finish(2, -2)

    def test_narrow_channel(self):
        """0.1 µm less would violate the clearance."""
        self.channel(4700)
        self.mouse(-12, 0)
        self.refused(2, -2)
        # The line goes on from its first point.
        self.assertEqual(self.hover(-8, 0), [P(-12000, 0), P(-8000, 0)])

    def test_enclosed(self):
        ring = R(B(-4000, -4000, 6000, 6000)) - R(B(-2000, -2000, 4000, 4000))
        editor.put(self.top, "C", {"M1": ring})
        gui.settle()
        panel.tick()
        self.before = verify.revision(self.top)
        self.mouse(-12, 0)
        self.mouse(-8, 0)
        self.refused(1, 1, "Short: A, C")
        self.assertIn(LIMIT, panel.status.text)
        self.key(qt.Key_Return)
        self.assertIn(LIMIT, panel.status.text)
        self.assertEqual(verify.revision(self.top), self.before)
        wording.language = "ja"
        self.refused(1, 2, "よけて通れる経路が見つかりません")
        self.assertEqual(self.hover(-8, 10), [P(-12000, 0), P(-8000, 0), P(-8000, 10000)])

    def test_busy_computer(self):
        """The only snap target with a way to it is found, whatever else the computer does (#426)."""
        editor.put(self.top, "C", {"M1": R(B(-4000, -4000, 6000, 6000)) - R(B(-2000, -2000, 4000, 4000))})
        gui.settle()
        panel.tick()
        self.mouse(-12, 0)
        targets = [(landmarks.Candidate(P(*at), "center"), P(*at), False)
                   for at in ((0, 0), (1000, 0), (0, 1000), (1000, 1000), (-8000, 5000))]
        with patch.object(hooks.walk, "_targets", return_value=targets), busy(wall=.02):
            self.assertEqual(self.hover(1, 1)[-1], P(-8000, 5000))

    def test_foreign_target(self):
        self.mouse(-12, 0)
        self.refused(12, 0, "Short: A, B")

    def test_no_net(self):
        """An open start stays away from two nets."""
        self.add("C", "M1", -1000, -3000, 1000, 3000)
        self.mouse(-5, 0)
        self.assertNotIn("Short", panel.status.text)
        self.mouse(20, 0, click=False)
        self.assertGreater(self.spy.path.num_points(), 3)
        self.assertNotIn("Short", panel.status.text)

    def test_after_via(self):
        """Around an M2 obstacle after a change of the layer, and back again."""
        self.add("C", "M2", 4000, -6000, 8000, 6000)
        self.mouse(-12, 0)
        via.PathVia.via(self, 0, 0)
        self.assertEqual(hooks.layer, "M2", panel.status.text)
        points = self.hover(14, 0)
        self.assertGreaterEqual(len(points), 4)
        self.mouse(14, 0)
        self.key(qt.Key_Backspace)
        self.assertEqual(self.hover(14, 0), points)
        self.finish(14, 0, "M2")

    def test_into_via(self):
        """The bends and the via of one key press go back together."""
        self.mouse(-12, 0)
        points = self.hover(20, 0)
        via.PathVia.via(self, 20, 0)
        self.assertEqual(hooks.layer, "M2", panel.status.text)
        self.assertEqual([list(p.each_point()) for p in self.wire("M1")], [points])
        self.key(qt.Key_Backspace)
        self.assertEqual((verify.revision(self.top), hooks.layer), (self.before, "M1"))
        self.assertEqual(self.hover(20, 0), points)
        self.mouse(20, 0)  # The step back leaves the via at the pointer.
        self.finish(20, 10, "M2")

    def test_no_stale_route(self):
        """A click after a change of the layout searches again."""
        self.mouse(-12, 0)
        self.hover(20, 0)
        with patch.object(router, "route", wraps=router.route) as search:
            self.press_here(20, 0)
            search.assert_not_called()  # The click takes what is on display.
        self.key(qt.Key_Backspace)
        points = self.hover(20, 0)
        side = 1 if max(p.y for p in points) > 9000 else -1
        ys = sorted((side * 8500, side * 12000))
        editor.put(self.top, "C", {"M1": R(B(11000, ys[0], 13000, ys[1]))})
        self.press_here(20, 0)
        self.key(qt.Key_Return)
        self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"])

    def test_failure_falls_back(self):
        """An error of the search leaves the ordinary Path."""
        self.mouse(-12, 0)
        with patch.object(router, "route", side_effect=RuntimeError("broken")):
            self.mouse(0, 6, click=False)
        self.assertEqual(self.spy.path.num_points(), 2)


class Router(Walking, test_router.TestRouter):
    """The cases of the router test, clicked with the stock Path."""
    test_inverter_with_ground_obstacle = test_enclosed_and_bad_requests = None  # See PathWalk and Signoff.
    test_target_component = test_wide_metal_and_dbu = None  # Not about the tool, or about another DBU.
    test_anchor_without_metal = None  # Needs a schematic.

    def setUp(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        self.layout, self.anchors = cv.layout(), []
        self.top = self.layout.create_cell("TOP")
        cv.cell = self.top
        for key, value in (("edit-grid", "0.1"), ("edit-snap-to-objects", "false"), ("combine-mode", "add"),
                           ("edit-path-ext-type", "flush"), ("edit-connect-angle-mode", "any")):
            self.view.set_config(key, value)
        panel.snap.checked = True
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")

    def add(self, box, net=None, layer="M1"):
        if layer in ("M1", "M2", "GC") and net != "Y" or net == "Y" and layer == "M1":
            editor.put(self.top, net or "OTHER", {layer: R(box)})
            if net:
                self.anchors.append(Anchor(net, layer, box.center()))
        else:
            super().add(box, None, layer)

    def checked(self, start, end, width=1800, layer="M1"):
        if layer == "GC":
            pad = B(start, start).enlarged(1300)
            editor.put(self.top, "Y", {"M1": R(pad), "GC": R(pad)})
            super().add(B(start, start).enlarged(500), layer="CO")
            self.top.shapes(self.layout.layer(*editor.LABELS["M1"])).insert(pya.Text("Y", pya.Trans(start)))
        elif not [s for s in self.top.shapes(self.layout.layer(*editor.LAYERS[layer])).each()
                  if s.polygon.inside(start)]:
            editor.put(self.top, "Y", {layer: R(B(start, start).enlarged(width // 2))})
        self.ed = panel.add_editor(self.view, self.top)
        self.addCleanup(panel.tick)
        known = editor.snapshot(self.top, None).report(True)
        self.prepare()
        via.native_layer(self.view, layer)
        self.width(f"{width / 1000:g}")
        area = B(start, end)
        self.view.zoom_box(area.enlarged(4000 + max(area.width(), area.height()) // 8).to_dtype(0.001))
        gui.settle()
        a, b = start.to_dtype(0.001), end.to_dtype(0.001)
        self.mouse(a.x, a.y)
        path = self.hover(b.x, b.y)
        self.assertLessEqual(max(path[0].distance(start), path[-1].distance(end)), 1000, (path, start, end))
        for p, q in zip(path, path[1:]):
            self.assertTrue((p.x == q.x) ^ (p.y == q.y), path)
        self.finish(b.x, b.y, layer, signoff=False)
        self.assertFalse(set(editor.snapshot(self.top, None).report(True)) - set(known))
        self.view.cancel()
        window.cm_undo()
        gui.settle()
        return path


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    loader.testNamePatterns = os.environ["CASES"].split(",") if os.environ.get("CASES") else None
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in (PathWalk, Router))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Path walk around failed")
