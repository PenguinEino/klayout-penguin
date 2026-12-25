# SPDX-License-Identifier: GPL-3.0-or-later
"""Native Partial on one edge of a concave or holed rectilinear polygon.

The GUI cases drive synthetic Qt gestures offscreen and compare whole
contours at preview, commit, Undo/Redo and save/reload. EDGE_DRC=1 also
runs the official TR-1um deck on the reopened layout. The geometry cases
call the edge recovery directly on synthetic polygons.
"""
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import pya
from penguin import editor, partial_snap, shared_snap, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from test_gate_trim import official

gui.results = Path(tempfile.mkdtemp(prefix="polygon-", dir=os.getenv("PENGUIN_RESULTS")))
window, panel, hooks = gui.window, ui.panel, stock_preview.hooks
B, P, R = pya.Box, pya.Point, pya.Region


def contour(kind, y):
    """The dragged edge starts at local y=4000. y moves it, toward the peer if negative."""
    if kind == "hole":
        poly = pya.Polygon(B(-9000, -12000, 9000, 8000))
        poly.insert_hole(B(-5000, -9000, 5000, y))
        return poly
    if kind == "outer":
        return next((R(B(-5000, y, 5000, 8000)) - R(B(1000, 6000, 5000, 8000))).each())
    if kind == "wide":
        # A 20 x 12 µm block survives the 10 µm M1 width erosion.
        return next((R(B(-15000, -8000, 5000, 16000)) - R(B(-5000, -8000, 5000, y))).each())
    return next((R(B(-9000, -8000, 5000, 8000)) - R(B(-5000, -8000, 5000, y))).each())


class PolygonEdge(unittest.TestCase):
    mouse, mode, state = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.state

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        gui.StockGui.setUpClass()

    def gesture(self, kind, layer, trans, y, mode="Enforce", snap=True, view=7):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        top = ly.create_cell("EDGE")
        cv.cell = top
        self.shapes = top.shapes(ly.layer(*editor.LAYERS[layer]))
        source = self.shapes.insert(trans * contour(kind, 4000))
        source.set_property(editor.NET, editor.PREFIX + "A")
        source.set_property(91, "source")
        if layer == "GC":
            # A detached or floating gate contact is a pending completion
            # fault and an Enforce commit veto. Land it on CO and M1.
            top.shapes(ly.layer(*editor.LAYERS["CO"])).insert(trans * B(-3500, 5500, -2500, 6500))
            land = top.shapes(ly.layer(*editor.LAYERS["M1"])).insert(trans * B(-4300, 4700, -1700, 7300))
            land.set_property(editor.NET, editor.PREFIX + "A")
            # A top-level M1 pin discharges the gate (GC.ANT, outside a die).
            text = top.shapes(ly.layer(*editor.PROCESS.labels["M1"]))
            text.insert(pya.Text("A", pya.Trans(trans * P(-3000, 6000) - P())))
        base = editor.snapshot(top, None)
        wide = kind == "wide"
        gap = base.clearance(layer, wide)
        peer = self.shapes.insert(trans * B(-2000, -gap-3000, 2000, -gap))
        peer.set_property(editor.NET, editor.PREFIX + "B")
        ed = panel.add_editor(self.view, top)
        pending = base.process.completion_rules
        self.assertFalse([f for f in ed.issues if f.rule not in pending], ed.issues)
        self.view.zoom_box(pya.DBox(-view, -view, view, view))
        self.view.set_config("edit-grid", "0.05")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.snap.checked = snap
        panel.mode.currentText = mode
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        before = self.state()
        self.mode("partial")
        start = trans * P(0, 4000)
        end = trans * P(400, y)
        self.mouse(start.x / 1000, start.y / 1000)
        self.mouse(end.x / 1000, end.y / 1000, click=False)
        # Hover and preview never write the database.
        self.assertEqual(self.state(), before)
        status = panel.status.text
        gui.record(layer=layer, kind=kind, y=y, mode=mode, snap=snap, status=status)
        # The landmark is within 10 px of a 1-grid miss. 1 µm is outside it.
        forced = mode == "Enforce" and snap and abs(y) <= 50
        expected = trans * contour(kind, 0 if forced else y)
        self.assertEqual(bool(hooks.guides), forced, status)
        self.assertEqual(list(hooks.move.final[2].values()), [expected], status)
        if forced:
            self.assertIn("snapped" if y else layer, status)
            if wide:
                self.assertIn("M1.SW 2 µm", status)
                self.assertNotIn("1.4", status)
        if not wide:
            self.assertNotIn(".SW", status)
        self.mouse(end.x / 1000, end.y / 1000)
        violation = not forced and y < 0
        if mode == "Enforce" and violation:
            self.assertTrue(ed.guard.vetoed)
            self.assertEqual(self.state(), before)
            return
        self.assertFalse(ed.guard.vetoed, (ed.rejected, panel.status.text))
        shape, = [s for s in self.shapes.each() if s.property(91) == "source"]
        self.assertEqual(shape.polygon, expected)
        # The edge keeps the source record, its net and its fixed vertices.
        self.assertEqual(shape.property(editor.NET), editor.PREFIX + "A")
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), before)
        window.cm_redo()
        self.assertEqual(self.state(), after)
        folder = Path(tempfile.mkdtemp(dir=gui.results))
        path = str(folder / "edge.oas")
        ly.write(path)
        reopened = pya.Layout()
        reopened.read(path)
        shapes = reopened.top_cell().shapes(reopened.layer(*editor.LAYERS[layer]))
        self.assertTrue((R(shapes) ^ R(self.shapes)).is_empty())
        if os.getenv("EDGE_DRC"):
            codes = official(reopened.top_cell(), folder)
            gui.record(case=self._testMethodName, codes=codes)
            rule = layer + (".SW" if wide else ".S1")
            self.assertEqual(bool(codes[rule]), violation, codes)

    # One grid below, at and above the clearance on each routing layer.
    def test_notch(self):
        self.gesture("notch", "M1", pya.Trans(), -50)

    def test_notch_exact(self):
        self.gesture("notch", "M1", pya.Trans(), 0)

    def test_notch_above(self):
        self.gesture("notch", "M1", pya.Trans(), 50)

    def test_hole(self):
        self.gesture("hole", "M2", pya.Trans(1, True, 0, 0), 50)

    def test_hole_below(self):
        self.gesture("hole", "M2", pya.Trans(3, False, 0, 0), -50)

    def test_outer(self):
        self.gesture("outer", "GC", pya.Trans(2, False, 0, 0), 0)

    def test_outer_below(self):
        self.gesture("outer", "GC", pya.Trans(0, True, 0, 0), -50)

    def test_wide(self):
        # M1.SW (2 µm) applies to this edge, not M1.S1 (1.4 µm).
        self.gesture("wide", "M1", pya.Trans(), -50)

    def test_wide_exact(self):
        self.gesture("wide", "M1", pya.Trans(), 0)

    def test_wide_above(self):
        self.gesture("wide", "M1", pya.Trans(1, True, 0, 0), 50)

    def test_wide_overview(self):
        # The 10 px radius now reaches M1.S1, 0.6 µm inside the wide limit.
        # That rejected trial must not mark the legal position as a fault.
        self.gesture("wide", "M1", pya.Trans(), 0, view=25)

    def test_narrow_at_wide_space(self):
        # Control: 2 µm is no limit for a narrow edge and a narrow peer.
        self.gesture("notch", "M1", pya.Trans(), 600)

    def test_wide_notify(self):
        # Negative control: the official deck applies M1.SW to this edge.
        self.gesture("wide", "M1", pya.Trans(), -50, mode="Notify")

    # Controls: no forced motion without Enforce and Smart snap.
    def test_notify(self):
        self.gesture("notch", "M1", pya.Trans(), -50, mode="Notify")

    def test_snap_off(self):
        self.gesture("notch", "M1", pya.Trans(), -50, snap=False)

    def test_far(self):
        self.gesture("notch", "M1", pya.Trans(), 1000)


class EdgeRepairs(unittest.TestCase):
    """Edges the replay of one contour edge cannot describe, or a width.

    The measured deficit repairs these within one grid. The same shape stays
    free on legal input and is refused at commit without Smart snap.
    """
    mouse, mode, state = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.state
    setUpClass = PolygonEdge.setUpClass

    def drag(self, source, peer, start, end, expected, snap=True, net="B"):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.addCleanup(setattr, panel.snap, "checked", True)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        top = ly.create_cell("REPAIR")
        cv.cell = top
        self.shapes = top.shapes(ly.layer(*editor.LAYERS["M1"]))
        self.shapes.insert(source).set_property(editor.NET, editor.PREFIX + "A")
        self.shapes.insert(peer).set_property(editor.NET, editor.PREFIX + net)
        ed = panel.add_editor(self.view, top)
        # Two shapes of one net start apart.
        self.assertFalse([f for f in ed.issues if f.rule != "OPEN"])
        self.view.zoom_box(pya.DBox(-10, -10, 10, 10))
        self.view.set_config("edit-grid", "0.05")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.snap.checked = snap
        panel.mode.currentText = "Enforce"
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        before = self.state()
        self.mode("partial")
        self.mouse(start.x / 1000, start.y / 1000)
        self.mouse(end.x / 1000, end.y / 1000, click=False)
        self.assertEqual(self.state(), before)
        status = panel.status.text
        gui.record(case=self._testMethodName, snap=snap, status=status)
        self.assertNotIn("unavailable", status)
        self.mouse(end.x / 1000, end.y / 1000)
        if expected is None:
            self.assertTrue(ed.guard.vetoed, status)
            self.assertEqual(self.state(), before)
            return status
        self.assertFalse(ed.guard.vetoed, (ed.rejected, status))
        shape = next(s for s in self.shapes.each() if s.property(editor.NET) == editor.PREFIX + "A")
        self.assertEqual(shape.polygon, expected, status)
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), before)
        window.cm_redo()
        self.assertEqual(self.state(), after)
        for suffix in ("gds", "oas"):
            path = str(Path(tempfile.mkdtemp(dir=gui.results)) / ("edge." + suffix))
            ly.write(path)
            reopened = pya.Layout()
            reopened.read(path)
            shapes = reopened.top_cell().shapes(reopened.layer(*editor.LAYERS["M1"]))
            self.assertTrue((R(shapes) ^ R(self.shapes)).is_empty())
            self.assertFalse(editor.snapshot(reopened.top_cell(), None).report(True))
        return status

    def check(self, shape, peer, start, bad, good, legal):
        """shape(v) moves the edge to v. bad misses good by one grid."""
        x, y = start
        source, begin = shape(y), P(x, y)
        status = self.drag(source, peer, begin, P(x + 300, bad), shape(good))
        self.assertIn("snapped", status)
        status = self.drag(source, peer, begin, P(x + 300, legal), shape(legal))
        self.assertNotIn("snapped", status)
        self.drag(source, peer, begin, P(x + 300, bad), None, snap=False)

    def test_reopened_hole(self):
        # GDS and OASIS join a hole to the hull with a cut line. The moved
        # edge then overlaps the fixed part of that line.
        def hole(y):
            return pya.Polygon([P(-9000, -10000), P(-9000, y), P(-5000, y), P(-5000, -8000), P(5000, -8000),
                                P(5000, y), P(-9000, y), P(-9000, 8000), P(9000, 8000), P(9000, -10000)])

        for suffix in ("gds", "oas"):
            ly = pya.Layout()
            ly.dbu = 0.001
            true_hole = pya.Polygon(B(-9000, -10000, 9000, 8000))
            true_hole.insert_hole(B(-5000, -8000, 5000, 4000))
            layer = ly.layer(*editor.LAYERS["M1"])
            ly.create_cell("HOLE").shapes(layer).insert(true_hole)
            path = str(Path(tempfile.mkdtemp(dir=gui.results)) / ("hole." + suffix))
            ly.write(path)
            reopened = pya.Layout()
            reopened.read(path)
            shapes = reopened.top_cell().shapes(reopened.layer(*editor.LAYERS["M1"]))
            shape, = shapes.each()
            self.assertEqual(shape.polygon, hole(4000))

        def moved(y):
            # Partial moves only the vertices of the selected edge.
            points = list(hole(4000).each_point_hull())
            i = next(i for i, p in enumerate(points) if p == P(5000, 4000))
            points[i], points[i+1] = P(5000, y), P(-9000, y)
            return pya.Polygon(points)

        self.check(moved, B(-2000, -4400, 2000, -1400), (1000, 4000), -50, 0, 1000)

    def test_staircase_past_neighbor(self):
        def stair(y):
            return pya.Polygon([P(-6000, 6000), P(6000, 6000), P(6000, 0), P(0, 0), P(0, y), P(-6000, y)])

        self.check(stair, B(-5000, -8000, -2000, -2400), (-3000, 2000), -1050, -1000, -500)

    def test_chamfered(self):
        def chamfer(y):
            return pya.Polygon([P(-5000, y), P(-5000, 7000), P(-4000, 8000), P(5000, 8000), P(5000, y)])

        self.check(chamfer, B(-2000, -5000, 2000, -1400), (0, 4000), -50, 0, 1000)

    def test_arm_width(self):
        # The upper arm of the L keeps M1.W1, 1.8 µm.
        self.check(lambda y: contour("notch", y), B(-2000, -5000, 2000, -1400), (0, 4000), 6250, 6200, 5500)

    def test_legal_joint(self):
        # Joining a pad of the same net is legal. A nearby landmark that
        # would change the contact is only skipped, not reported.
        source, pad = contour("notch", 4000), B(-2000, -3000, 2000, 0)
        status = self.drag(source, pad, P(0, 4000), P(300, -200), contour("notch", -200), net="A")
        self.assertNotIn("contact", status)

    def test_wide_metal_once_per_height(self):
        comb = R(B(-3000, -5600, 6000, -3800))
        for x in (-3000, 600, 4200):
            comb += R(B(x, -4000, x + 1800, -2000))
        comb = next(comb.merged().each())
        with (mock.patch.object(partial_snap, "_wide_metal", wraps=partial_snap._wide_metal) as wide,
              mock.patch.object(partial_snap, "proposals", wraps=partial_snap.proposals) as searches):
            status = self.drag(contour("wide", 4000), comb, P(0, 4000), P(300, 50), contour("wide", 0))
        self.assertIn("M1.SW 2 µm", status)
        trials = [str(call.args[2]) for call in wide.call_args_list]
        self.assertTrue(trials)
        self.assertLessEqual(max(map(trials.count, set(trials))), searches.call_count)


class EdgeGeometry(unittest.TestCase):
    """Synthetic DBU polygons, no view. Recover or reject one native edge."""

    notch = contour("notch", 4000)

    def test_each_orientation(self):
        for rot in range(4):
            for mirror in (False, True):
                t = pya.Trans(rot, mirror, 0, 0)
                old, new = t * self.notch, t * contour("notch", 3000)
                found = partial_snap.polygon_edge(old, new, t * pya.Vector(0, -1000))
                self.assertIsNotNone(found, t)
                frame, source, box, replace = found
                # Positive local y adds material: the top bar grows down.
                self.assertGreater(box.top, source.top, t)
                self.assertEqual(replace(box.top), new, t)
                self.assertEqual(replace((source.top + box.top) // 2), t * contour("notch", 3500), t)

    def test_hole_edge(self):
        old, new = contour("hole", 4000), contour("hole", 3000)
        frame, source, box, replace = partial_snap.polygon_edge(old, new, pya.Vector(0, -1000))
        # Shrinking a hole adds material, so its outward local y grows.
        self.assertGreater(box.top, source.top)
        self.assertEqual(replace(box.top), new)
        self.assertEqual(replace(box.top).holes(), 1)

    def test_topology_change(self):
        # Moving the notch edge onto the bottom removes two vertices.
        old = self.notch
        merged = pya.Polygon(B(-9000, -8000, 5000, 8000))
        self.assertIsNone(partial_snap.polygon_edge(old, merged, pya.Vector(0, -12000)))
        # A hole that closes is a different topology.
        hole = contour("hole", 4000)
        self.assertIsNone(partial_snap.polygon_edge(hole, pya.Polygon(hole.bbox()), pya.Vector(0, -13000)))

    def test_two_edges(self):
        old = self.notch
        new = next((R(B(-9000, -8000, 5000, 8000)) - R(B(-4000, -8000, 5000, 3000))).each())
        self.assertIsNone(partial_snap.polygon_edge(old, new, pya.Vector(0, -1000)))

    def test_passes_fixed_edge(self):
        # A valid native result may sweep over another edge. It is no replay.
        old = pya.Polygon([P(0, 0), P(0, 9000), P(4000, 9000), P(4000, 5000), P(8000, 5000), P(8000, 0)])
        new = pya.Polygon([P(0, 0), P(0, 3000), P(4000, 3000), P(4000, 5000), P(8000, 5000), P(8000, 0)])
        self.assertIsNone(partial_snap.polygon_edge(old, new, pya.Vector(0, -6000)))

    def test_non_rectilinear(self):
        old = pya.Polygon([P(0, 0), P(0, 4000), P(2000, 6000), P(4000, 4000), P(4000, 0)])
        new = pya.Polygon([P(0, 0), P(0, 4000), P(2000, 7000), P(4000, 4000), P(4000, 0)])
        self.assertIsNone(partial_snap.polygon_edge(old, new, pya.Vector(0, 1000)))

    def test_crossing_rejected(self):
        # The proposal may never sweep through another edge of the shape.
        frame, source, box, replace = partial_snap.polygon_edge(
            self.notch, contour("notch", 3000), pya.Vector(0, -1000))
        local_bottom = (frame * P(0, -8000)).y
        sign = 1 if local_bottom > source.top else -1
        self.assertIsNotNone(replace(local_bottom - sign))
        self.assertIsNone(replace(local_bottom))
        self.assertIsNone(replace(local_bottom + sign * 1000))
        # Collapsing an incident edge (onto the top contour) is rejected too.
        local_top = (frame * P(0, 8000)).y
        self.assertIsNone(replace(local_top))
        self.assertIsNotNone(replace(local_top - 1 if local_top > source.top else local_top + 1))


class ConcaveAnchor(unittest.TestCase):
    """An L-shaped wire keeps its bbox while one arm leaves a pin."""

    def test_anchor_inside_bbox(self):
        ly = pya.Layout()
        ly.dbu = 0.001
        top = ly.create_cell("PIN")
        real = editor.snapshot(top, None)
        pin = SimpleNamespace(layer="M1", label="IN", net="IN", point=P(3000, 4500))
        base = SimpleNamespace(tech=real.tech, process=real.process, anchors=[pin], _neighbors={"M1": ["M1"]})
        ed = SimpleNamespace(parent=None, top=top, base=base)
        old = contour("notch", 4000)
        key = ("M1", old, 0, 1)
        native, trial = contour("notch", 4400), contour("notch", 4600)
        self.assertEqual(native.bbox(), trial.bbox())
        paths = [("Partial", pya.ICplxTrans())]
        reason = shared_snap._contact_change(ed, {key: native}, {key: trial}, paths, preserve=True)
        self.assertEqual(reason, "Partial · M1 breaks requested contact with IN")
        # Legal control: the trial still covers the pin.
        keep = contour("notch", 4450)
        self.assertIsNone(shared_snap._contact_change(ed, {key: native}, {key: keep}, paths, preserve=True))


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in (EdgeGeometry, ConcaveAnchor, PolygonEdge, EdgeRepairs))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Polygon edge snap failed")
