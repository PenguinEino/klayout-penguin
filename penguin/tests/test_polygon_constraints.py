# SPDX-License-Identifier: GPL-3.0-or-later
"""Angle constraints on KLayout Polygon's first edge and subsequent snaps."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, native_snap

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_native_snap as native

P = pya.Point


class Preview(pya.EditorHooks):
    def create_shape(self, shape, trans):
        self.points = list(shape.polygon.each_point_hull())


spy = Preview()
spy.register("penguin.test.polygon.angles")


class PolygonConstraints(unittest.TestCase):
    setUpClass = classmethod(native.NativeSnap.setUpClass.__func__)
    setUp = native.NativeSnap.setUp
    state, mouse, mode = native.NativeSnap.state, native.NativeSnap.mouse, native.NativeSnap.mode

    def start(self, mode, a, b, ruler=None):
        if ruler is not None:
            annotation = pya.Annotation()
            annotation.points = [pya.DPoint(*ruler), pya.DPoint(ruler[0], ruler[1] + 20)]
            self.view.insert_annotation(annotation)
        self.view.set_config("edit-connect-angle-mode", mode)
        self.mode("polygon")
        self.mouse(*a)
        spy.points = []
        self.mouse(*b, click=False)
        self.assertEqual(len(spy.points), 2)
        self.assertEqual(self.state(), self.original)
        self.assertNotIn("unavailable", native.panel.status.text)

    def diagonal(self, ruler, expected):
        self.start("diagonal", (-10, -4), (-4, 2), ruler)
        self.assertCountEqual(spy.points, [P(-10000, -4000), expected])
        self.mouse(-4, 2)
        self.mouse(expected.x * self.ed.dbu, 5)
        self.mouse(-10, 5, double=True)
        poly, = [s.polygon for s in self.shapes.each() if not editor.tag(s, editor.NET)]
        self.assertCountEqual(list(poly.each_point_hull()),
                              [P(-10000, -4000), expected, P(expected.x, 5000), P(-10000, 5000)])
        self.assertFalse(self.ed.guard.vetoed)
        after = self.state()
        native.window.cm_undo()
        self.assertEqual(self.state(), self.original)
        native.window.cm_redo()
        self.assertEqual(self.state(), after)

    def test_diagonal_rejects_off_axis_ruler(self):
        self.diagonal((-3.8, 2.1), P(-4000, 2000))

    def test_diagonal_accepts_aligned_ruler(self):
        self.diagonal((-3.8, 2.2), P(-3800, 2200))

    def test_diagonal_near_metal_corner(self):
        # Lower right corner of A is (-9,-7). It is 0.1 µm off the diagonal.
        # The ray itself meets A's lower edge line y=-7 at (-9.1,-7).
        self.start("diagonal", (-13, -3.1), (-9.2, -6.9))
        self.assertCountEqual(spy.points, [P(-13000, -3100), P(-9100, -7000)])

    def test_free_mode_keeps_diagonal(self):
        self.start("any", (-10, -4), (-4, 2), (-3.8, 2.1))
        self.assertCountEqual(spy.points, [P(-10000, -4000), P(-4000, 2000)])

    def test_free_mode_accepts_collinear_ruler(self):
        self.start("any", (-10, -4), (-4, 2), (-3.8, 2.2))
        self.assertIn(P(-3800, 2200), spy.points)

    def test_free_edge(self):
        self.start("any", (-10, -3), (-4, 2), (-3.8, 2.1))
        self.assertIn(P(-3800, 2100), spy.points)

    def test_ortho_near_ruler(self):
        self.start("ortho", (-10, -4), (-10, -1), (-9.8, -.9))
        self.assertCountEqual(spy.points, [P(-10000, -4000), P(-10000, -1000)])

    def later(self, b, c, ruler, expected, mode="any", mods=pya.Qt.NoModifier, reverse=False):
        # Draw inside A so both the raw and tilted polygons pass Enforce.
        # A rejected angle on exposed metal would mask the snap regression.
        a = (-14, -2)
        second = (-14, 2)
        if reverse:
            a, second = second, a
        self.start(mode, a, second, ruler)
        fixed = [a, second] + ([b] if b else [])
        for vertex in fixed[1:]:
            self.mouse(*vertex)
        self.mouse(*c, click=False, mods=mods)
        points = [P(round(x * 1000), round(y * 1000)) for x, y in fixed + [expected]]
        self.assertCountEqual(spy.points, points, native.panel.status.text)
        self.assertFalse(self.view.object_selection)
        self.assertEqual(self.state(), self.original)
        native.NativeSnap.key(self, pya.Qt.Key_Escape)
        self.assertEqual(self.state(), self.original)
        self.assertIsNone(native.hooks.ed)
        self.assertFalse(self.view.object_selection)
        self.mode("polygon")
        for vertex in fixed:
            self.mouse(*vertex)
        self.mouse(*c, double=True, mods=mods)
        poly, = [s.polygon for s in self.shapes.each() if not editor.tag(s, editor.NET)]
        self.assertCountEqual(list(poly.each_point_hull()), points)
        after = self.state()
        native.window.cm_undo()
        self.assertEqual(self.state(), self.original)
        native.window.cm_redo()
        self.assertEqual(self.state(), after)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "polygon.oas")
            self.top.layout().write(path)
            layout = pya.Layout()
            layout.read(path)
            shapes = layout.top_cell().shapes(layout.layer(*editor.LAYERS["M1"]))
            self.assertEqual(sorted(str(s).removeprefix("simple_") for s in shapes.each()), after)

    def test_third_horizontal(self):
        self.later(None, (-11, 2), (-11, 2.2), (-11, 2))

    def test_collinear_target_across_anchor(self):
        # The moving point is 0.1 µm right of the second click. Both rulers
        # are collinear, but only a target on that same ray is eligible.
        self.later(None, (-13.9, 2), (-14.1, 2), (-13.9, 2))

    def test_collinear_target_beyond_endpoint(self):
        self.later(None, (-13.9, 2), (-13.7, 2), (-13.7, 2))

    def test_later_metal_midpoint(self):
        # A's midpoint (-9,0) would turn the leg. Its center line y=0 only
        # makes the 45° leg longer.
        self.later((-11.1, 2), (-9.2, .1), None, (-9.1, 0))

    def test_temporary_ortho(self):
        self.later((-11, 2), (-11, -2), (-10.8, -2), (-11, -2), mods=pya.Qt.ShiftModifier)

    def test_temporary_free(self):
        # Ctrl also switches the snap to the ruler off (#393).
        self.later((-13, 2), (-10, -2), (-9.8, -2), (-10, -2), "ortho",
                   pya.Qt.ControlModifier | pya.Qt.ShiftModifier)

    def test_reverse_aligned(self):
        # A valid vertical snap tilts only the provisional closing edge.
        self.later((-11, -2), (-11, 2), (-11, 2.2), (-11, 2.2), reverse=True)

    def test_reverse_off_ray(self):
        self.later((-11, -2), (-11, 2), (-10.8, 2), (-11, 2), reverse=True)

    def test_later_vertical(self):
        self.later((-11, 2), (-11, -2), (-10.8, -2), (-11, -2))

    def test_later_diagonal(self):
        self.later((-13, 2), (-10, -1), (-9.8, -1), (-10, -1))

    def test_later_aligned(self):
        self.later((-13, 2), (-10, -1), (-9.8, -1.2), (-9.8, -1.2))

    def test_later_free(self):
        self.later((-13, 2), (-10, -2), (-9.8, -2), (-9.8, -2))

    def incomplete_previews(self, smart):
        native.panel.snap.checked = smart
        self.view.set_config("edit-connect-angle-mode", "any")
        self.mode("polygon")
        for dx, dy in ((0, 0), (4, 0), (-4, 0), (0, 4), (0, -4),
                       (4, 4), (4, -4), (-4, 4), (-4, -4)):
            self.mouse(-10, 0)
            self.mouse(-10 + dx, dy, click=False)
            self.assertIn("incomplete shape", native.panel.status.text)
            self.assertIsNone(native.hooks.clean_add)
            native.NativeSnap.key(self, pya.Qt.Key_Escape)
            self.assertEqual(self.state(), self.original)
            self.assertIsNone(native.hooks.ed)
            self.mode("polygon")
        # A repeated point, then an uncompressed horizontal three-point
        # hull. Neither is a filled region, even when it touches metal.
        self.mouse(-10, 0)
        self.mouse(-8, 0)
        for x in (-8, -6):
            self.mouse(x, 0, click=False)
            self.assertGreaterEqual(len(spy.points), 3)
            self.assertIn("incomplete shape", native.panel.status.text)
        native.NativeSnap.key(self, pya.Qt.Key_Escape)
        self.assertEqual(self.state(), self.original)

        self.view.set_config("edit-connect-angle-mode", "ortho")
        self.mode("polygon")
        self.mouse(-10, 2)
        self.mouse(-4, 2)
        self.mouse(-4, -2, double=True)
        native.NativeSnap.committed(self, pya.Box(-10000, -2000, -4000, 2000))

    def test_incomplete_with_smart_snap(self):
        self.incomplete_previews(True)

    def test_incomplete_without_smart_snap(self):
        self.incomplete_previews(False)

    def test_polygon_endpoint_and_clearance(self):
        # Moving only the top right vertex to meet M1.S1 would tilt the
        # vertical edge. This applies both to a landmark and a DRC proposal.
        storage = pya.Shapes()
        shape = storage.insert(pya.Polygon(pya.Box(-10000, -1000, 7700, 1000)))
        p, q = P(7700, 1000), P(7600, 1000)
        self.assertIsNotNone(native_snap.endpoint("polygon", shape, p, q, "polygon-forward"))
        for mode in ("any", "ortho", "diagonal"):
            self.assertIsNone(native_snap.endpoint("polygon", shape, p, q, mode))
            build, = [fn for axis, _, fn in native_snap._proposals("polygon", shape, p, mode)
                      if axis == 0]
            self.assertIsNone(build(q))
            close, = [fn for axis, _, fn in native_snap._proposals("polygon-close-x", shape, p, mode)
                      if axis == 0]
            self.assertEqual(close(q), pya.Polygon(pya.Box(-10000, -1000, 7600, 1000)))


if __name__ == "__main__":
    if os.environ.get("QT_QPA_PLATFORM") != "offscreen" or not __debug__:
        raise RuntimeError("Run offscreen with assertions enabled")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PolygonConstraints)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native polygon constraint checks failed")
