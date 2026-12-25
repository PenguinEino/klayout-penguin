# SPDX-License-Identifier: GPL-3.0-or-later
"""Live view, hierarchy, ruler and rendered snap glyphs in an offscreen TR-1um layout."""
import os
from types import SimpleNamespace
import unittest

import pya
from penguin import editor, landmarks, native_snap, tracking, ui, snap_marks

P, B, DP = pya.Point, pya.Box, pya.DPoint
win = ui.panel.window


def settle():
    for _ in range(4):
        pya.QApplication.instance().processEvents()


def panel_live(ed, candidate):
    return tracking.Tracking.live(None, ed, "M1", candidate)


class Landmarks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui.panel.timer.stop()
        win.synchronous = True
        win.resize(1350, 900)
        win.show()

    def setUp(self):
        cv = win.create_layout("TR-1um", 1)
        self.addCleanup(win.close_current_view)
        self.view = win.current_view()
        self.ly = cv.layout()
        self.top = self.ly.create_cell("TARGET")
        cv.cell = self.top
        self.ed = SimpleNamespace(view=self.view, top=self.top, dbu=self.ly.dbu, base=editor.snapshot(self.top, None))
        self.m1 = self.ly.layer(*editor.LAYERS["M1"])
        self.m2 = self.ly.layer(*editor.LAYERS["M2"])
        self.shapes = self.top.shapes(self.m1)
        self.view.add_missing_layers()
        self.view.max_hier()
        settle()

    def query(self, x, y, tol=100, layer="M1"):
        return landmarks.candidates(self.ed, layer, P(x, y), tol)

    def first(self, x, y, kind, target, tol=100):
        items = self.query(x, y, tol)
        self.assertTrue(items, (x, y, kind))
        self.assertEqual((items[0].kind, items[0].point), (kind, target))
        return items[0]

    def layer(self, index):
        return next(l for l in self.view.each_layer() if l.layer_index() == index)

    def test_crowded_coincident_layers(self):
        for x in range(0, 100, 10):
            self.shapes.insert(B(x, 0, x + 2000, 2000))
        self.top.shapes(self.m2).insert(B(0, 0, 2000, 2000))
        choices = self.query(0, 0)
        self.assertEqual(len(choices), 8)
        self.assertEqual([(c.point, c.source) for c in choices[:2]], [(P(0, 0), "M1"), (P(0, 0), "M2")])
        eligible = landmarks.candidates(self.ed, "M1", P(0, 0), 100, allowed=lambda q: q.x == 90)
        self.assertEqual(eligible[0].point, P(90, 0))

    def test_box_order_and_freshness(self):
        shape = self.shapes.insert(B(0, 0, 2000, 4000))
        items = self.query(40, 20)
        self.assertEqual([(c.kind, c.point) for c in items],
                         [("Corner", P(0, 0)), ("Edge", P(40, 0)), ("Edge", P(0, 20))])
        self.first(990, 1, "Midpoint", P(1000, 0))
        self.first(1000, 2000, "Center", P(1000, 2000))
        edge = self.first(2010, 350, "Edge", P(2000, 350))
        self.assertEqual(edge.edge.bbox(), B(2000, 0, 2000, 4000))
        self.assertFalse(self.query(-80, -80))  # In the search box but outside the circle.
        self.view.transaction("Delete target")
        self.shapes.erase(shape)
        self.view.commit()
        self.assertFalse(self.query(0, 0))
        win.cm_undo()
        self.first(0, 0, "Corner", P(0, 0), 0)
        win.cm_redo()
        self.assertFalse(self.query(0, 0))

    def test_oblique_and_holes(self):
        self.shapes.insert(pya.Polygon([P(0, 0), P(3000, 3000), P(3000, 0)]))
        self.first(700, 800, "Edge", P(750, 750))
        self.first(1503, 1507, "Midpoint", P(1500, 1500))
        self.assertFalse(self.query(-200, -200))  # No projection beyond either endpoint.
        polygon = pya.Polygon(B(-16000, 0, -10000, 9000))
        polygon.insert_hole(B(-14000, 3000, -11500, 6000))
        self.shapes.insert(polygon)
        self.first(-14000, 3000, "Corner", P(-14000, 3000))
        self.assertFalse(self.query(-13000, 4500))  # Empty hole, not a box center.
        self.shapes.insert(pya.Path([P(10000, 0), P(16000, 0)], 1000))
        self.first(13010, 550, "Midpoint", P(13000, 500))

    def test_visible_layers_and_display_transform(self):
        self.shapes.insert(B(0, 0, 2000, 2000))
        self.top.shapes(self.m2).insert(B(80, 0, 4080, 4000))
        self.first(80, 0, "Corner", P(0, 0))
        self.assertEqual(self.query(80, 0, layer="M2")[0].point, P(80, 0))
        self.layer(self.m1).visible = False
        self.first(80, 0, "Corner", P(80, 0))
        self.layer(self.m2).visible = False
        self.assertFalse(self.query(80, 0))
        node = self.layer(self.m1)
        node.visible = True
        node.trans = [pya.DCplxTrans(1, 90, True, 4, 6)]
        self.assertFalse(self.query(0, 0))
        self.first(4000, 6000, "Corner", P(4000, 6000))

    def test_recursive_array_search_and_hidden_ancestor(self):
        sub = self.ly.create_cell("LEAF")
        sub.shapes(self.m1).insert(B(0, 0, 2000, 4000))
        row = self.ly.create_cell("ROW")
        row.insert(pya.CellInstArray(sub.cell_index(), pya.Trans(1, True, 0, 0)))
        self.top.insert(pya.CellInstArray(row.cell_index(), pya.Trans(),
                                         pya.Vector(10000, 0), pya.Vector(0, 10000), 1000, 1000))
        self.view.max_hier()
        p = P(9994000, 9992000)
        self.first(p.x, p.y, "Corner", p)
        self.view.hide_cell(row.cell_index(), 0)
        self.assertFalse(self.query(p.x, p.y))
        self.view.show_cell(row.cell_index(), 0)
        self.view.max_hier_levels = 2
        self.assertFalse(self.query(p.x, p.y))
        self.view.max_hier()
        self.first(p.x, p.y, "Corner", p)
        self.layer(self.m1).set_upper_hier_level(1, False)
        self.assertFalse(self.query(p.x, p.y))

    def test_ruler(self):
        ruler = pya.Annotation()
        ruler.points = [DP(-10, 2), DP(-6, 2), DP(-6, 6)]
        self.view.insert_annotation(ruler)
        self.first(-9990, 2020, "Ruler end", P(-10000, 2000))
        self.first(-6000, 2000, "Ruler end", P(-6000, 2000))
        self.first(-6000, 4000, "Ruler midpoint", P(-6000, 4000))
        self.view.clear_annotations()
        self.assertFalse(self.query(-6000, 4000))
        ruler = pya.Annotation()
        ruler.points = [DP(-6, 3), DP(0, 5)]
        ruler.outline = pya.Annotation.OutlineXY
        self.view.insert_annotation(ruler)
        self.first(-3000, 3000, "Ruler midpoint", P(-3000, 3000))
        self.assertFalse(self.query(-3000, 4000))

    # #157 Intersections of displayed finite rulers and shape edges.

    def ruler(self, a, b, outline=pya.Annotation.OutlineDiag):
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = DP(*a), DP(*b)
        ruler.outline = outline
        self.view.insert_annotation(ruler)
        return ruler

    def crossings(self, x, y, tol=100):
        return [c for c in self.query(x, y, tol) if c.kind.startswith("Intersection")]

    def test_ruler_intersection(self):
        self.ruler((0, 0), (3, 3))
        self.ruler((0, 2), (4, -2))
        # Neither ruler has an end or a midpoint at (1, 1).
        hit = self.first(1020, 990, "Intersection", P(1000, 1000))
        self.assertEqual((hit.source, hit.edge), ("Ruler", None))
        self.assertEqual(hit.description, "Intersection")
        # Rank the same crossing identically from either side.
        again = self.first(980, 1010, "Intersection", P(1000, 1000))
        self.assertEqual(tracking.identity(hit), tracking.identity(again))
        # Snap cycling and tracking revalidate the exact identity at tol 0.
        live = landmarks.candidates(self.ed, "M1", hit.point, 0, limit=None)
        self.assertIn(tracking.identity(hit), [tracking.identity(c) for c in live])
        self.assertTrue(panel_live(self.ed, hit))
        self.view.clear_annotations()
        self.assertFalse(self.crossings(1000, 1000))

    def test_ruler_extension_overlap_and_self(self):
        self.ruler((0, 0), (3, 3))
        # Its line meets y=x at (2.5, 2.5), beyond this segment's end.
        self.ruler((0, 5), (1, 4))
        self.assertFalse(self.crossings(2500, 2500))
        # Collinear overlap is not a unique point.
        self.ruler((-2, -2), (1, 1))
        self.assertFalse(self.crossings(500, 500))
        self.view.clear_annotations()
        # The legs of one XY or Box ruler meet only at its own corners.
        self.ruler((0, 0), (2, 1), pya.Annotation.OutlineXY)
        self.ruler((5, 0), (7, 2), pya.Annotation.OutlineBox)
        self.assertFalse(self.crossings(2000, 0))
        self.assertFalse(self.crossings(7000, 0))
        self.first(2000, 20, "Ruler end", P(2000, 0))
        # A Box ruler's sides cross another ruler.
        self.ruler((6, -1), (6, 3))
        self.first(6010, 2010, "Intersection", P(6000, 2000))
        self.first(5990, -10, "Intersection", P(6000, 0))

    def test_ruler_angle_and_degenerate(self):
        angle = pya.Annotation()
        angle.points = [DP(0, 2), DP(0, 0), DP(2, 0)]
        angle.outline = pya.Annotation.OutlineAngle
        self.view.insert_annotation(angle)
        self.ruler((1, -1), (1, 2))
        self.first(1010, 10, "Intersection", P(1000, 0))
        # A point ruler or a zero-length segment has ends, never a crossing.
        self.ruler((1, 0.5), (1, 0.5))
        dot = pya.Annotation()
        dot.points = [DP(-1, 0)]
        self.view.insert_annotation(dot)
        self.ruler((-2, 0), (-0.5, 0))
        self.assertEqual([c.kind for c in self.crossings(1000, 500)], [])
        self.assertFalse(self.crossings(-1000, 0))

    def test_rational_and_off_grid_crossing(self):
        # y = x/3 meets y = 1 - x exactly at (0.75, 0.25), on the 50 nm grid.
        self.ruler((0, 0), (3, 1))
        self.ruler((0, 1), (1, 0))
        self.first(760, 240, "Intersection", P(750, 250))
        self.view.clear_annotations()
        # (0.1, 0.0333...) is no DBU point. It is never rounded onto metal.
        self.ruler((0, 0), (3, 1))
        self.ruler((0.1, -1), (0.1, 1))
        self.assertFalse(self.crossings(100, 33))
        self.view.clear_annotations()
        # (0.125, 0.125) is a DBU point but off the manufacturing grid.
        self.ruler((0, 0), (3, 3))
        self.ruler((-1, 0.125), (1, 0.125))
        self.assertFalse(self.crossings(125, 125))
        self.view.clear_annotations()
        # Sub-DBU decimal endpoints still meet exactly on the grid.
        self.ruler((0.0004, 0), (0.0004, 2))
        self.ruler((-1, 1.0006), (1, 0.9994))
        self.assertFalse(self.crossings(0, 1000))
        self.ruler((0.0005, -0.5), (-0.0005, 1.5))
        self.ruler((-1, 0.5), (1, 0.5))
        self.first(10, 510, "Intersection", P(0, 500))

    def test_ruler_shape_edge_does_not_take_ownership(self):
        self.shapes.insert(B(0, 0, 2000, 2000)).set_property(editor.NET, editor.PREFIX + "A")
        self.ed.base = editor.snapshot(self.top, None)
        self.ruler((0.5, -1), (0.5, 3))
        hit = self.first(520, -10, "Intersection M1", P(500, 0))
        self.assertEqual(hit.source, "Ruler")
        self.assertEqual(hit.edge.bbox(), B(0, 0, 2000, 0))
        self.assertEqual(hit.description, "Intersection M1")
        self.assertEqual([c.point for c in self.crossings(500, 2000)], [P(500, 2000)])
        # The ruler is not a conductor. From outside the island it cannot
        # acquire A's net, while a direct M1 corner can.
        work = self.ed.base
        outside = P(520, -60)
        self.assertIsNone(work._cluster("M1", outside))
        self.assertNotEqual(native_snap.start_point(work, "M1", outside, (50, 50), [hit])[0], hit.point)
        corner = landmarks.Candidate(P(0, 0), "Corner", None, "M1")
        self.assertEqual(native_snap.start_point(work, "M1", outside, (50, 50), [corner])[0], P(0, 0))
        # Inside the island the same position is legal, by its own cluster.
        self.assertEqual(native_snap.start_point(work, "M1", P(520, 40), (50, 50), [hit])[0], P(500, 0))
        # A hidden layer has no edge to cross. The extension of an edge neither.
        self.layer(self.m1).visible = False
        settle()
        self.assertFalse(self.crossings(500, 0))
        self.layer(self.m1).visible = True
        self.ruler((-1, 3), (-0.5, 3))
        self.ruler((2.5, -1), (2.5, 1))
        self.assertFalse(self.crossings(2500, 0))

    def test_dense_view_pair_cap(self):
        for k in range(50):
            y = round(-2.5 + 0.1 * k, 3)
            self.ruler((-3, y), (4, y))
        self.ruler((0, -4), (0, 5))
        for i in range(10):
            for j in range(10):
                self.shapes.insert(B(-2000 + 400 * i, -2000 + 400 * j, -1800 + 400 * i, -1800 + 400 * j))
        calls = []
        original = landmarks._intersection

        def counted(*args):
            calls.append(args)
            return original(*args)

        landmarks._intersection = counted
        self.addCleanup(setattr, landmarks, "_intersection", original)
        hits = self.crossings(20, 10, tol=5000)
        self.assertLessEqual(len(calls), 32 * 64 + 32 * 31 // 2)
        self.assertGreater(len(calls), 32 * 31 // 2)
        # The nearest rulers survive the shortlist.
        self.assertIn(P(0, 0), [c.point for c in hits])
        self.assertEqual(landmarks.candidates(self.ed, "M1", P(20, 10), 100)[0].point, P(0, 0))

    def test_intersection_glyph(self):
        self.ruler((0, 0), (3, 3))
        self.ruler((0, 2), (4, -2))
        hit = self.first(1000, 1000, "Intersection", P(1000, 1000))
        markers = []
        self.addCleanup(ui.panel.clear, markers)
        landmarks.paint(self.ed, markers, [hit], hit.point)
        # The marks of a snap: the ring on the point and the edge it comes from, if any.
        self.assertEqual([type(m) for m in markers if not isinstance(m, snap_marks.Through)], [snap_marks.Node])

    def test_glyphs_have_fixed_size(self):
        self.shapes.insert(B(-1000, -2000, 1000, 2000))
        markers = []
        self.addCleanup(ui.panel.clear, markers)
        canvas, = [w for w in pya.QApplication.instance().allWidgets()
                   if w.isVisible() and w.objectName == "canvas"]
        dpr = self.view.viewport_width() / canvas.width
        for scale, rotation in ((10, "r0"), (60, "m45")):
            self.view.set_config("global-trans", rotation + " *1 0,0")
            self.view.zoom_box(pya.DBox(-scale, -scale, scale, scale))
            settle()
            self.assertAlmostEqual(landmarks.pixel_size(self.ed) * self.view.viewport_trans().mag, dpr)
            hits = self.query(0, 0)
            landmarks.paint(self.ed, markers, hits, P(0, 0))
            self.assertEqual([type(m) for m in markers], [snap_marks.Node])
            settle()
            image = canvas.grab().toImage()
            ui.panel.clear(markers)
            settle()
            plain = canvas.grab().toImage()
            cx, cy = image.width() // 2, image.height() // 2
            ring = [x for x in range(cx - 24, cx + 25) for y in range(cy - 24, cy + 25)
                    if image.pixel(x, y) != plain.pixel(x, y)]
            self.assertTrue(ring)
            self.assertAlmostEqual((max(ring) - min(ring)) / dpr, 2 * snap_marks.LOOK.radius + 2, delta=3)
        choices = self.query(1000, 1000, 1200)
        landmarks.paint(self.ed, markers, choices, None)
        self.assertTrue(markers)
        self.assertTrue(all(m.color & 0xffffff == 0x79959B for m in markers))
        ui.panel.clear(markers)
        landmarks.paint(self.ed, markers, choices, P(1000, 1000))
        colors = [m.color & 0xffffff for m in markers]
        self.assertIn(0x79959B, colors)
        self.assertEqual(len([m for m in markers if isinstance(m, snap_marks.Node)]), 1)


if __name__ == "__main__":
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen" or not __debug__:
        raise RuntimeError("Run offscreen with assertions enabled")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Landmarks)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Landmark candidate checks failed")
