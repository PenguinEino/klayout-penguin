# SPDX-License-Identifier: GPL-3.0-or-later
"""A click of the native Path, Polygon or Box that already fixes a violation leaves no trace."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import pya
from penguin import click_window, editor, stock_click, stock_delete, stock_draw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from busy_clock import busy
from test_keep_drawing import KeepDrawing, gui, hooks, panel, qt, window

B, R = pya.Box, pya.Region


class ClickVeto(KeepDrawing):
    """Uses the fixture only: pads of net A at x = -12 and of net B at x = 12."""

    def pad(self, net, box, layer="M1"):
        editor.put(self.top, net, {layer: R(box)})
        gui.settle()
        panel.tick()

    def path(self, mode="Enforce", snap=False):
        self.addCleanup(setattr, panel.mode, "currentText", panel.mode.currentText)
        self.addCleanup(setattr, panel.snap, "checked", panel.snap.checked)
        panel.mode.currentText = mode
        panel.snap.checked = snap
        self.mode("path")
        self.before = self.content()

    def accept(self, *points):
        for point in points:
            self.mouse(*point)
            self.assertNotIn("Rejected", panel.status.text, point)
            self.assertIs(hooks.ed, self.ed)

    def refuse(self, point, text):
        self.mouse(*point)
        self.assertIn("Rejected", panel.status.text, point)
        self.assertIn(text, panel.status.text)
        self.assertIn("µm", panel.status.text)
        self.assertEqual(self.content(), self.before)
        self.assertFalse(self.view.is_transacting())

    def drawn(self):
        """The finished path as points in µm, and nothing else."""
        added = [s for s in self.shapes.each() if str(s) not in self.before]
        self.assertEqual(len(added), 1, panel.status.text)
        self.assertTrue(added[0].is_path())
        return [(p.x / 1000, p.y / 1000) for p in added[0].path.each_point()]

    def test_short_in_all_modes(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                self.path(mode)
                self.accept((-12, 0), (0, 0))
                for _ in range(2):
                    self.refuse((12, 0), "Short: A, B")
                # The refused point is not part of the drawing, which goes on.
                self.accept((0, 4))
                self.mouse(-4, 4, double=True)
                self.assertEqual(self.drawn(), [(-12, 0), (0, 0), (0, 4), (-4, 4)])
                self.undo()

    def test_spacing(self):
        """1.3 µm to net B, where 1.4 µm are required."""
        self.path()
        self.accept((-12, 0), (0, 0))
        self.refuse((7.7, 0), "M1.S1 space 1.3 < 1.4 µm")
        self.accept((7.6, 0))
        self.key(qt.Key_Escape)
        for mode in ("Notify", "Post Edit"):
            with self.subTest(mode=mode):
                self.path(mode)
                self.accept((-12, 0), (0, 0), (7.7, 0))
                self.key(qt.Key_Escape)

    def test_width(self):
        """An entered width below the minimum stays (#409). Clicks are refused until another one is entered."""
        self.path()
        self.view.set_config("edit-path-width", "1")
        self.refuse((0, 8), "width 1 < 1.8 µm")
        self.accept((-12, 0))  # Inside of a pad the metal is wide enough.
        self.refuse((0, 0), "width 1 < 1.8 µm")
        self.assertEqual(float(self.view.get_config("edit-path-width")), 1)
        self.view.set_config("edit-path-width", "1.8")
        self.accept((0, 0))
        self.assertEqual(float(self.view.get_config("edit-path-width")), 1.8)
        self.mouse(0, 5, double=True)
        self.assertEqual(self.drawn(), [(-12, 0), (0, 0), (0, 5)])
        added, = [s for s in self.shapes.each() if str(s) not in self.before]
        self.assertEqual(added.path.width, 1800)

    def test_angle(self):
        self.path()
        self.accept((-12, 0))
        self.refuse((0, 5), "Align to 0°, 45° or 90°")

    def test_repairable(self):
        """What the next point can still repair is only shown."""
        self.path()
        # No net yet. 0.5 µm beside a pad of the same net, before reaching it.
        self.accept((0, 0), (-7.5, 0))
        self.mouse(-12, 0, double=True)
        self.assertEqual(self.drawn(), [(0, 0), (-7.5, 0), (-12, 0)])

    def narrow(self, angle="any", snap=False):
        """1.8 µm wide. The pad of net A ends at x = -9 and y = 2."""
        self.path(snap=snap)
        self.addCleanup(self.view.set_config, "edit-connect-angle-mode", self.view.get_config("edit-connect-angle-mode"))
        for key, value in (("edit-connect-angle-mode", angle), ("edit-path-width", "1.8")):
            self.view.set_config(key, value)

    def finish(self):
        """Enter. The wire is legal."""
        self.key(qt.Key_Return)
        self.assertNotIn("Rejected", panel.status.text)
        self.assertNotEqual(self.content(), self.before)
        self.assertEqual([str(i) for i in panel.require().issues if i.rule.startswith("M1.")], [])
        self.undo()

    def test_narrow_loop(self):
        """1.3 µm inside of the wire's own loop. When the loop is low, all of the gap is close to the last point."""
        # With snapping, a legal end is offered in the higher loops.
        for snap, angle, side, top in ((s, a, d, y) for s in (False, True) for a in ("any", "ortho")
                                       for d in (1, -1) for y in ((3.2,) if s else (3.2, 3.6, 5))):
            with self.subTest(snap=snap, angle=angle, side=side, top=top):
                self.narrow(angle, snap)
                self.accept((-12, 0), (0, 0), (0, side * top), (-3.1, side * top))
                for _ in range(2):
                    self.refuse((-3.1, 0), "M1.S1 notch 1.3 < 1.4 µm")
                # The refused point is not part of the drawing, which goes on.
                self.accept((-3.1, side * (top + 4)), (-6, side * (top + 4)))
                self.finish()

    def test_legal_loop(self):
        """The same loops with 1.4 µm inside."""
        for angle, side, top in ((a, d, y) for a in ("any", "ortho") for d in (1, -1) for y in (3.2, 3.6, 5)):
            with self.subTest(angle=angle, side=side, top=top):
                self.narrow(angle, True)
                self.accept((-12, 0), (0, 0), (0, side * top), (-3.2, side * top), (-3.2, 0))
                self.finish()

    def test_gap_beside_the_pad(self):
        """The wire comes back along the pad where it began."""
        for x, text in ((-7.8, "M1.S1 notch 0.3 < 1.4 µm"), (-6.8, "M1.S1 notch 1.3 < 1.4 µm")):
            with self.subTest(x=x):
                self.narrow("ortho")
                self.accept((-12, 0), (0, 0), (0, -5), (x, -5))
                self.refuse((x, 0), text)
                self.key(qt.Key_Escape)

    def test_filled_gap(self):
        """A gap that one more segment fills is only shown, and the finished wire is legal."""
        for angle, points in (("ortho", ((0, 2.5), (-1.5, 2.5), (-1.5, 0))),
                              ("ortho", ((0, 2.9), (-1.7, 2.9), (-1.7, 0.4))),
                              ("ortho", ((0, 2.5), (1.5, 2.5), (1.5, 0))),
                              ("any", ((0, 2.5), (-1.5, 2.5), (-1.5, 0)))):
            with self.subTest(angle=angle, points=points):
                self.narrow(angle, True)
                self.accept((-12, 0), (0, 0), *points)
                self.finish()

    def test_open_gap(self):
        """The wire has not come back yet. One segment is not enough to fill this gap, but two are."""
        for angle in ("any", "ortho"):
            with self.subTest(angle=angle):
                self.narrow(angle)
                self.accept((-12, 0), (0, 0), (0, 2.5), (-2.4, 2.5))
                self.assertIn("M1.S1 notch 0.7 < 1.4 µm", panel.status.text)
                self.accept((-2.4, 0.9), (0, 0.9))
                self.key(qt.Key_Escape)

    def test_narrow_loop_in_other_modes(self):
        """Only the modes that stop a drawing refuse it."""
        for mode in ("Notify", "Post Edit"):
            with self.subTest(mode=mode):
                self.path(mode)
                self.view.set_config("edit-path-width", "1.8")
                self.accept((-12, 0), (0, 0), (0, 3.2), (-3.1, 3.2), (-3.1, 0))
                self.key(qt.Key_Escape)

    def test_starts(self):
        """Legal exits from wide pads, also right at an edge or a corner."""
        self.view.set_config("edit-path-width", "2")
        for snap in (False, True):
            for start, end in (((-9, 0), (0, 0)), ((-10, 1), (0, 1)), ((-10, 2), (-10, 5)), ((-14, -1), (-14, -8)),
                               ((-15, 0), (-22, 0)), ((9, 0), (0, 0)), ((14, 1), (14, 8))):
                with self.subTest(snap=snap, start=start):
                    self.path(snap=snap)
                    try:
                        self.accept(start, end)
                    finally:
                        self.key(qt.Key_Escape)

    def test_shorted_start(self):
        """Net A on the left and right, net B above and below."""
        for net, dx, dy in (("A", 4000, 0), ("B", 0, 4000)):
            for sign in (-1, 1):
                self.pad(net, B(-1000 - dx // 4, -1000 - dy // 4, 1000 + dx // 4, 1000 + dy // 4)
                         .moved(sign * dx, -25000 + sign * dy))
        self.view.set_config("edit-path-width", "6")
        self.path()
        # A flush end can leave between the other two pads.
        self.accept((0, -25))
        self.key(qt.Key_Escape)
        self.view.set_config("edit-path-ext-type", "square")
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                self.path(mode)
                self.refuse((0, -25), "Short: A, B")
                # Nothing has begun, not even with the second half of a double click.
                self.mouse(0, -25, double=True)
                self.mouse(0, -10, click=False)
                self.assertIsNone(hooks.ed)
                self.assertEqual(self.content(), self.before)

    def test_existing_violation(self):
        """0.5 µm between the nets already. The drawing does not make it worse."""
        self.pad("A", B(4000, -2000, 8500, 2000))
        self.path()
        self.accept((6, 0), (6, 6), (0, 6))
        self.mouse(0, 0, double=True)
        self.assertEqual(self.drawn(), [(6, 0), (6, 6), (0, 6), (0, 0)])

    def test_double_click(self):
        """The second half must not finish the path without the refused point."""
        self.path()
        self.accept((-12, 0), (0, 0))
        self.mouse(12, 0, double=True)
        self.assertIn("Rejected · Short: A, B", panel.status.text)
        self.assertEqual(self.content(), self.before)
        self.mouse(0, 4, click=False)
        self.assertIs(hooks.ed, self.ed)
        self.mouse(0, 4, double=True)
        self.assertEqual(self.drawn(), [(-12, 0), (0, 0), (0, 4)])

    def test_backspace(self):
        self.path()
        self.accept((-12, 0), (0, 0), (0, 4))
        self.refuse((12, 0), "Rejected")
        self.key(qt.Key_Backspace)
        self.refuse((12, 0), "Short: A, B")
        self.accept((0, -4))
        self.mouse(-4, -4, double=True)
        self.assertEqual(self.drawn(), [(-12, 0), (0, 0), (0, -4), (-4, -4)])

    def test_not_protected(self):
        self.path()
        panel.protected.checked = False
        self.addCleanup(setattr, panel.protected, "checked", True)
        self.mouse(-12, 0)
        self.mouse(12, 0)
        self.mouse(12, 4, double=True)
        self.assertEqual(self.drawn(), [(-12, 0), (12, 0), (12, 4)])

    def test_unavailable_check(self):
        """Without an answer the click counts. The finished shape is checked anyway."""
        self.path()
        with patch.object(stock_click, "assess", side_effect=RuntimeError("injected")) as check:
            self.accept((-12, 0), (12, 0))
            self.assertTrue(check.called)
            self.mouse(12, 4, double=True)
        self.assertIn("Rejected · Short: A, B", panel.status.text)
        self.assertEqual(self.content(), self.before)

    def test_preview_is_confirmed(self):
        """Only the check of the finished shape can refuse a click."""
        self.path()
        self.accept((-12, 0), (0, 0))
        with patch.object(stock_draw, "_apply", side_effect=ValueError("injected")) as replay, \
                patch.object(click_window, "faults", return_value=[]):
            self.accept((12, 0))
            self.assertTrue(replay.called)
        self.key(qt.Key_Escape)

    def test_unavailable_surroundings(self):
        """The whole layout is checked then. The click is still refused."""
        self.path()
        self.accept((-12, 0), (0, 0))
        with patch.object(click_window, "_extract", side_effect=ValueError("injected")) as local:
            self.refuse((12, 0), "Short: A, B")
        self.assertTrue(local.called)

    def test_surroundings_are_enough(self):
        """A plain violation needs no copy of the layout, neither at a click nor at the end."""
        self.path()
        self.accept((-12, 0), (0, 0))
        with patch.object(stock_delete, "shape_faults", side_effect=AssertionError("whole layout")) as full:
            self.refuse((12, 0), "Short: A, B")
            with patch.object(stock_click, "assess", return_value=None):
                self.mouse(12, 0, double=True)
        self.assertFalse(full.called)
        self.assertIn("Rejected · Short: A, B", panel.status.text)
        self.assertEqual(self.content(), self.before)

    def test_busy_computer(self):
        """Other programs do not let a shorted start through (#426)."""
        with busy():
            self.test_shorted_start()


class PolygonVeto(ClickVeto):
    def polygon(self, mode="Enforce", snap=False):
        self.path(mode, snap)
        self.mode("polygon")

    def drawn(self):
        added = [s for s in self.shapes.each() if str(s) not in self.before]
        self.assertEqual(len(added), 1, panel.status.text)
        return added[0].polygon

    def shape(self, *points):
        return pya.Polygon([pya.Point(round(x * 1000), round(y * 1000)) for x, y in points])

    def legal(self, points, snap=False):
        """Every click counts, and the result is exactly this shape."""
        self.polygon(snap=snap)
        self.accept(*points[:-1])
        self.mouse(*points[-1], double=True)
        self.assertEqual(self.drawn(), self.shape(*points), panel.status.text)
        self.undo()

    def test_short_in_all_modes(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                self.polygon(mode)
                self.accept((-12, -1), (-12, 1))
                for _ in range(2):
                    self.refuse((12, 1), "Short: A, B")
                self.accept((0, 1))
                self.mouse(0, -1, double=True)
                self.assertEqual(self.drawn(), self.shape((-12, -1), (-12, 1), (0, 1), (0, -1)))
                self.undo()

    def test_spacing(self):
        """The message has the distance from the edge itself, on whichever side the interior is."""
        for points in ([(-12, -1), (-12, 1)], [(-12, 1), (-12, -1)]):
            y = points[-1][1]
            for mode in editor.MODES:
                with self.subTest(points=points, mode=mode):
                    self.polygon(mode)
                    self.accept(*points)
                    if mode != "Enforce":
                        self.accept((8, y))
                    else:
                        self.refuse((8, y), "M1.S1 space 1 < 1.4 µm")
                        self.accept((7.5, y))
                    self.key(qt.Key_Escape)

    def test_edges_along_another_net(self):
        """No corner is close to net B, but the edge passes it."""
        self.polygon()
        self.accept((-12, -3.5), (-12, -1), (-16, -1), (-16, -3))
        self.refuse((18, -2.5), "M1.S1 space")
        self.refuse((18, -3), "M1.S1 space 1 < 1.4 µm")
        # This clears B but cuts across the first edge at (-12, -3.118).
        self.refuse((18, -4), "crosses itself")
        self.key(qt.Key_Escape)
        # The same three attempts without that crossing. Only the last
        # one clears B and may be clicked.
        self.polygon()
        self.accept((-12, -2.5), (-12, -1), (-16, -1), (-16, -3))
        self.refuse((18, -2.5), "M1.S1 space")
        self.refuse((18, -3), "M1.S1 space 1 < 1.4 µm")
        self.accept((18, -4))
        self.key(qt.Key_Escape)

    def test_only_shown(self):
        """The closing edge, the width, the area and a missing net are not final."""
        self.polygon()
        self.accept((-10, 0), (0, 0), (0, 0.5), (-1, 0.5), (-1, 3), (-10, 3))
        self.key(qt.Key_Escape)
        self.polygon()
        self.accept((0, 0), (4, 0), (4, 4))
        self.key(qt.Key_Escape)
        # The provisional closing edge crosses net B.
        self.polygon()
        self.accept((-14, 0), (-14, 13), (16.5, 13), (16.5, 4))
        self.key(qt.Key_Escape)

    def test_legal_shapes(self):
        self.pad("B", B(-3000, -8000, 0, -5000))
        concave = [(-12, -1), (-12, 1), (6, 1), (6, -12), (-7, -12), (-7, -9.5), (3.5, -9.5), (3.5, -1)]
        bevel = [(-12, -1), (-12, 1), (0, 1), (3, 4), (6, 4), (6, 2), (3.8, 2), (0.8, -1)]
        for points in (concave, bevel):
            for sequence in (points, points[::-1]):
                with self.subTest(sequence=sequence):
                    self.legal(sequence)

    def test_diagonal_edges(self):
        """Only the metal at the edge counts, not everything in its bounding box."""
        self.pad("B", B(-3000, 2000, 0, 4000))
        self.polygon()
        self.accept((-12, -1), (-12, 1), (2, 15))
        self.key(qt.Key_Escape)
        self.polygon()
        self.accept((-12, -1), (-7, -1))
        self.refuse((-1, 5), "Short: A, B")
        self.accept((-7, -4))
        self.key(qt.Key_Escape)

    def test_double_click(self):
        self.polygon()
        self.accept((-12, -1), (-12, 1), (0, 1))
        self.mouse(12, 1, double=True)
        self.assertIn("Rejected · Short: A, B", panel.status.text)
        self.assertEqual(self.content(), self.before)
        self.mouse(0, -1, double=True)
        self.assertEqual(self.drawn(), self.shape((-12, -1), (-12, 1), (0, 1), (0, -1)))

    def test_backspace(self):
        self.polygon()
        self.accept((-12, -1), (-12, 1), (0, 1))
        self.refuse((12, 1), "Short: A, B")
        self.key(qt.Key_Backspace)
        self.refuse((12, 1), "Short: A, B")
        self.accept((4, 1))
        self.mouse(4, -1, double=True)
        self.assertEqual(self.drawn(), self.shape((-12, -1), (-12, 1), (4, 1), (4, -1)))

    def test_existing_violation(self):
        """0.5 µm between the nets already."""
        self.pad("A", B(4000, -2000, 8500, 2000))
        self.legal([(5, -1), (5, 6), (7, 6), (7, -1)])

    def test_not_protected(self):
        self.polygon()
        panel.protected.checked = False
        self.addCleanup(setattr, panel.protected, "checked", True)
        self.mouse(-12, -1)
        self.mouse(-12, 1)
        self.mouse(12, 1)
        self.mouse(12, -1, double=True)
        self.assertEqual(self.drawn(), self.shape((-12, -1), (-12, 1), (12, 1), (12, -1)))

    def test_unavailable_check(self):
        self.polygon()
        with patch.object(stock_click, "assess", side_effect=RuntimeError("injected")) as check:
            self.accept((-12, -1), (-12, 1), (12, 1))
            self.assertTrue(check.called)
            self.mouse(12, -1, double=True)
        self.assertIn("Rejected · Short: A, B", panel.status.text)
        self.assertEqual(self.content(), self.before)


class CornerVeto(PolygonVeto):
    """First corners of Box and Polygon."""

    def test_corners(self):
        """Any place where one direction stays legal, also between the nets and at their edges."""
        for tool in ("box", "polygon"):
            for snap in (False, True):
                for point in ((0, 0), (-9, 0), (-9, 2), (-12, 0), (9, 0), (9, 2), (8.9, 0), (15, -2)):
                    with self.subTest(tool=tool, snap=snap, point=point):
                        self.path(snap=snap)
                        self.mode(tool)
                        self.accept(point)
                        self.key(qt.Key_Escape)

    def test_refused_corner(self):
        """Every direction is too close to other diffusion, which no growth can repair."""
        self.top.shapes(self.top.layout().layer(*editor.LAYERS["AP"])).insert(B(1000, -20000, 6000, -10000))
        gui.settle()
        panel.tick()
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS["AN"]:
            node.next()
        self.view.current_layer = node
        for tool in ("box", "polygon"):
            with self.subTest(tool=tool):
                self.path()
                self.mode(tool)
                self.refuse((0, -15), "AP.AN")
                self.assertIsNone(hooks.ed)
                self.mouse(0, -15, double=True)
                self.mouse(4, -4, click=False)
                self.assertIsNone(hooks.ed)

    def test_busy_computer(self):
        with busy(wall=.1):
            self.test_refused_corner()


if __name__ == "__main__":
    suite = unittest.TestSuite(case(name) for case in (ClickVeto, PolygonVeto, CornerVeto)
                               for name in case.__dict__ if name.startswith("test_"))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Refusing clicks of the native drawing tools failed")
