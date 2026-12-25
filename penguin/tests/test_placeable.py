# SPDX-License-Identifier: GPL-3.0-or-later
"""The bright area for the next native point agrees with the click.

Synthetic Qt gestures, offscreen. Points one grid step inside and outside of the
border are clicked with Smart snap off, so nothing moves them.
"""
import json
import os
from pathlib import Path
import sys
import time
import unittest

import pya
from penguin import editor, native_snap, placeable, stock_click, wording

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_keep_drawing import KeepDrawing, gui, hooks, panel, qt, window
from penguin import ui

# These checks read the aids that are off by default.
ui.panel.details.checked = True

B, P, R = pya.Box, pya.Point, pya.Region
area = hooks.area
ATTRIBUTES = "source", "fill_color", "frame_color", "fill_brightness", "frame_brightness", "visible", "dither_pattern"


class PlaceableArea(KeepDrawing):
    """Pads of net A at x = -15 to -9 and of net B at x = 9 to 15, y = -2 to 2.

    Net A has another one 4 µm above the first.
    """

    def setUp(self):
        super().setUp()
        # M1 and M2 show the keepout area instead, see test_path_keepout. The rays remain for GC (#294).
        hooks.steer.on = False
        self.addCleanup(setattr, hooks.steer, "on", True)
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        self.view.set_config("edit-grid", "0.1")
        self.path_mode("Enforce", False)

    def path_mode(self, mode, snap):
        for item, name in ((panel.mode, "currentText"), (panel.snap, "checked")):
            self.addCleanup(setattr, item, name, getattr(item, name))
        panel.mode.currentText, panel.snap.checked = mode, snap

    def put(self, net, layer, box):
        editor.put(self.top, net, {layer: R(box)})
        gui.settle()
        panel.tick()

    def layer(self, name):
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[name]:
            node.next()
        self.view.current_layer = node
        gui.settle()

    def wait(self, seconds=20):
        until = time.monotonic() + seconds
        while area.busy:
            self.assertLess(time.monotonic(), until)
            gui.app.processEvents()
        return area.area

    def begin(self, tool, *points):
        self.view.cancel()
        self.mode(tool)
        for x, y in points:
            self.mouse(x, y)
            self.assertNotIn("Rejected", panel.status.text)
        self.mouse(points[-1][0] + .7, points[-1][1] + .7, click=False)
        self.wait()
        self.assertIsNotNone(area.area, (area.text, area.failure))

    def bright(self, x, y):
        q = P(round(x * 1000), round(y * 1000))
        return any(p.inside(q) for p in area.area.lit.each())

    def screenshot(self, name):
        path = os.path.join(os.environ.get("PENGUIN_RESULTS", "/tmp"), name + ".png")
        self.canvas.grab().save(path)
        return path

    def agrees(self, tool, points, *cases):
        """Click both sides in new gestures. The border decides, nothing else."""
        for inside, outside in cases:
            for q, legal in ((inside, True), (outside, False)):
                with self.subTest(tool=tool, point=q, legal=legal):
                    self.begin(tool, *points)
                    self.assertEqual(self.bright(*q), legal, [str(p) for p in area.area.lit.each()])
                    before = self.content()
                    self.mouse(*q)
                    self.assertEqual("Rejected" not in panel.status.text, legal, panel.status.text)
                    if self.content() != before:
                        self.undo()
        self.view.cancel()

    # Path

    def test_path(self):
        """Clearance to net B 1.4 µm, and the short of a longer wire."""
        self.agrees("path", [(-12, 0)], ((7.6, 0), (7.7, 0)))
        limit = next(item for item in area_limits(self, "path", (-12, 0)) if item.point.y == 0 and item.point.x > 0)
        self.assertEqual((limit.point.x, limit.fault.rule), (7600, "M1.S1"))
        self.assertTrue(any(e.x1 == 9000 for e in limit.fault.edges))

    def test_path_angles(self):
        # Without the grid correction of Smart snap a diagonal wire is refused, as is any other angle.
        self.begin("path", (-12, 0))
        for q in ((-8, 4), (-8, 6)):
            self.assertFalse(self.bright(*q))
        self.mouse(-8, 4)
        self.assertIn("grid", panel.status.text)
        self.view.cancel()
        self.path_mode("Enforce", True)
        self.begin("path", (-12, 0))
        self.assertTrue(self.bright(-8, 4))
        self.assertFalse(self.bright(-8, 6))
        self.path_mode("Enforce", False)
        for angle, inside, outside in (("diagonal", (7.6, 2), (7.7, 2)), ("ortho", (7.6, 5), (7.7, 5))):
            self.view.set_config("edit-connect-angle-mode", angle)
            self.agrees("path", [(-12, 0)], (inside, outside))

    def test_ortho_bend(self):
        """The wire turns at the last click and once more at the pointer, so the area is two-dimensional."""
        self.view.set_config("edit-connect-angle-mode", "ortho")
        # A vertical leg beside pad B at x = 9: half width 1 and space 1.4.
        self.agrees("path", [(-12, 0), (-12, 6)], ((6.6, -5), (6.7, -5)))
        self.agrees("path", [(-12, 0), (-12, 6), (0, 6)], ((12, 4.4), (12, 4.3)))
        self.agrees("path", [(-12, 0), (0, 0)], ((7.6, -2.5), (7.7, -2.5)))

    def test_width(self):
        self.view.set_config("edit-path-width", "4")
        self.begin("path", (-12, 0), (0, 0), (0, 8))
        self.view.set_config("edit-path-width", "2")
        for width, inside, outside in (("2", (0, 0), (7.7, 0)), ("4", (0, 0), (7.7, 0))):
            self.view.set_config("edit-path-width", width)
            self.agrees("path", [(-12, 0)], (inside, outside))
        # Passing above pad B needs half the width more.
        self.view.set_config("edit-path-width", "2")
        self.agrees("path", [(-12, 0), (-12, -4.4)], ((14, -4.4), (14, 0)))
        self.view.set_config("edit-path-width", "4")
        self.agrees("path", [(-12, 0), (-12, -5.4)], ((14, -5.4), (14, 0)))
        self.begin("path", (-12, 0), (-12, -5.3))
        self.assertFalse(self.bright(14, -5.3))

    def test_layer(self):
        """The pads are on M1. On M2 nothing is in the way."""
        self.put("C", "M2", B(4000, -2000, 8000, 2000))
        self.view.set_config("edit-path-width", "3")
        self.begin("path", (0, 6), (0, 0))
        self.assertTrue(self.bright(4, 0))
        self.view.cancel()
        self.layer("M2")
        # Without a net the drawing takes the one it touches.
        self.begin("path", (0, 0))
        self.assertTrue(self.bright(12, 0))
        self.assertIn("C", [net for _, net in area.area.contacts])

    def test_unconnected(self):
        """From nowhere, the first contact with each net is marked. Two nets are too many."""
        self.begin("path", (0, 0))
        self.assertEqual({net for _, net in area.area.contacts}, {"A", "B"})
        self.assertEqual(sorted({e.p1.x for e, _ in area.area.contacts}), [-9000, 9000])
        self.assertFalse(any(self.bright(*q) for q in ((0.7, 5), (0, 40))))

    def test_loose_metal(self):
        """A box of net A joins metal without a net, or keeps away from it."""
        self.shapes.insert(B(-3000, -1000, 1000, 1000))
        self.ed.refresh()
        gui.settle()
        self.agrees("box", [(-12, -1)], ((0, 1), (-3.5, 1)), ((-4.4, 1), (-4.3, 1)))

    def test_modes(self):
        for mode in ("Notify", "Post Edit"):
            self.path_mode(mode, False)
            self.agrees("path", [(-12, 0)], ((8.9, 0), (9, 0)))

    # Box and Polygon

    def test_box(self):
        self.agrees("box", [(-12, -1)], ((7.6, 1), (7.7, 1)), ((0, 0.8), (0, 0.7)))

    def test_box_space(self):
        """A second shape of the same net has to be joined or kept away from."""
        self.agrees("box", [(-12, 0)], ((-10, 4.6), (-10, 4.7)), ((-10, 6), (-10, 5.9)))

    def test_box_corner(self):
        """Around the corner of net B the clearance is a circle."""
        self.put("B", "M1", B(0, -9000, 4000, -6000))
        self.agrees("box", [(-12, 0)], ((-1, -5), (-0.9, -5.1)))

    def test_box_limits(self):
        """Wide metal keeps 2 µm, and no ordinary metal is wider than 45 µm."""
        self.view.zoom_box(pya.DBox(-70, -60, 60, 60))
        self.put("B", "M1", B(-30000, -6000, -26000, 2000))
        self.agrees("box", [(-12, 1)], ((-24.6, 9), (-24.5 - .2, 9)), ((-23.9, 13), (-24.1, 13)))
        self.put("A", "M1", B(-60000, 10000, -56000, 14000))
        self.agrees("box", [(-58, 13)], ((-13.2, 58.4), (-12.6, 58.4)))

    def test_polygon(self):
        self.agrees("polygon", [(-12, -1), (-12, 1)], ((7.6, 1), (7.7, 1)), ((0, 5), (9.5, 3.3)))
        self.view.set_config("edit-connect-angle-mode", "ortho")
        self.agrees("polygon", [(-12, -1), (-12, 1)], ((7.6, 6), (7.7, 6)))
        self.agrees("polygon", [(-12, 1), (0, 1)], ((7.6, 2), (7.7, 2)))

    def test_backspace(self):
        for tool in ("path", "polygon"):
            self.begin(tool, (-12, 0), (0, 0), (0, 5))
            self.key(qt.Key_Backspace)
            self.mouse(3, 0, click=False)
            self.wait()
            # Back at (0, 0) the pad blocks the way to the right.
            self.assertFalse(self.bright(8, 0), tool)
            self.assertTrue(self.bright(7, 0), tool)

    # Start

    def test_start(self):
        """Between two close nets no direction leads out."""
        for net, dx, dy in (("A", 4000, 0), ("B", 0, 4000)):
            for sign in (-1, 1):
                self.put(net, "M1", B(-1000 - dx // 4, -1000 - dy // 4, 1000 + dx // 4, 1000 + dy // 4)
                         .moved(sign * dx, -8000 + sign * dy))
        self.view.set_config("edit-path-width", "6")
        self.mode("path")
        self.mouse(3, 5, click=False)
        self.wait()
        lit = area.area.lit
        self.assertFalse(lit.is_empty())
        self.record_starts("path")

    def record_starts(self, tool):
        """Compare the start area with the check of the click on a coarse raster."""
        wrong = []
        lit = area.area.lit.dup()
        hooks._begin(self.view.active_cellview())
        try:
            hooks.layer = "M1"
            hooks._prepare()
            for x in range(-15000, 15001, 1500):
                for y in range(-11000, 11001, 1000):
                    p = P(x, y)
                    if tool == "path":
                        path = pya.Path([p, p], round(float(self.view.get_config("edit-path-width")) * 1000), 0, 0)
                        fault = stock_click._path_start(_Plain(hooks), path)
                    else:
                        fault = stock_click._corner(_Plain(hooks), p)
                    if panel_corner(p):
                        continue  # A single point. The area is drawn dark there.
                    if (fault is None) != any(q.inside(p) for q in lit.each()):
                        wrong.append((x, y, fault and fault.rule))
        finally:
            hooks.end_edit()
        self.assertEqual(wrong, [])

    def test_start_width(self):
        gui.no_width_yet()
        self.view.set_config("edit-path-width", "0.23")
        self.mode("path")
        self.mouse(0, 5, click=False)
        self.wait()
        # The width is raised to 1.8 µm first. The area is the one of that width.
        self.assertEqual(float(self.view.get_config("edit-path-width")), 1.8)
        self.assertTrue(self.bright(0, 5))
        self.assertTrue(self.bright(-12, 0))
        self.record_starts("path")

    def test_unjudged(self):
        self.layer("V1")
        for tool in ("path", "box"):
            self.mode(tool)
            self.mouse(0, 5, click=False)
            self.assertIsNone(area.area)
            self.assertEqual(self.view.spotlight(), 0)
            self.mouse(0, 5)
            self.mouse(3, 8, click=False)
            self.assertIn("not checked", panel.status.text)
            self.assertEqual(self.view.spotlight(), 0)
            self.view.cancel()

    # Display

    def test_no_trace(self):
        before = self.state()
        layers = [[str(getattr(n.current(), a, "")) for a in ATTRIBUTES] for n in iterate(self.view)]
        hooks.width._keep()  # The dock may write this setting at its next tick, with or without an area (#325).
        config = {k: self.view.get_config(k) for k in self.view.get_config_names()}
        self.begin("path", (-12, 0))
        self.assertGreater(self.view.spotlight(), 0)
        self.assertTrue(area.marks)
        self.key(qt.Key_Escape)
        self.assertEqual(self.view.spotlight(), 0)
        self.assertFalse(area.marks)
        self.assertEqual(self.state()[:3], before[:3])
        self.assertEqual([[str(getattr(n.current(), a, "")) for a in ATTRIBUTES] for n in iterate(self.view)], layers)
        self.assertEqual({k: self.view.get_config(k) for k in self.view.get_config_names()}, config)

    def test_toggle(self):
        self.begin("path", (-12, 0))
        self.key(ord("A"))
        self.assertEqual(self.view.spotlight(), 0)
        self.assertFalse(area.marks)
        self.mouse(-8, 0)
        self.mouse(-5, 0, click=False)
        self.wait(1)
        self.assertEqual(self.view.spotlight(), 0)
        self.key(ord("A"))
        self.wait()
        self.assertGreater(self.view.spotlight(), 0)

    def test_pan(self):
        self.begin("path", (-12, 0))
        self.view.zoom_box(pya.DBox(-60, -40, -20, -16))
        self.assertEqual(self.view.spotlight(), 0)
        gui.settle()
        self.mouse(-30, -20, click=False)
        self.wait()
        self.assertGreater(self.view.spotlight(), 0)
        self.assertTrue(self.view.box().to_itype(.001).inside(area.window))

    def test_brightness(self):
        """Pixels of pad B are dimmed, those of the area keep their color."""
        def colors(points):
            image = self.view.get_screenshot_pixels()
            result = []
            for x, y in points:
                at = self.view.viewport_trans() * pya.DPoint(x, y)
                square = [image.pixel(round(at.x) + i, image.height() - 1 - round(at.y) + j) & 0xffffff
                          for i in range(-8, 8) for j in range(-8, 8)]
                result.append(sorted(square))
            return result
        points = [(-10, 0), (12, 0)]
        self.view.set_config("edit-connect-angle-mode", "diagonal")
        plain = colors(points)
        self.begin("path", (-12, 0))
        self.mouse(-11.5, 8, click=False)
        self.wait()
        shown = colors(points)
        self.assertNotEqual(shown[1], plain[1])
        self.assertLess(len(set(shown[1]) & set(plain[1])), len(set(plain[1])))
        self.screenshot("place-diagonal")

    def test_failure(self):
        """A failing calculation shows nothing and does not touch the drawing."""
        from unittest.mock import patch
        self.mode("path")
        with patch.object(placeable, "next_point", side_effect=RuntimeError("injected")):
            self.mouse(-12, 0)
            self.mouse(0, 0, click=False)
            self.wait()
        self.assertIsNone(area.area)
        self.assertEqual(self.view.spotlight(), 0)
        self.assertIn("not checked", panel.status.text)
        self.mouse(0, 0)
        self.assertIs(hooks.ed, self.ed)

    def test_pictures(self):
        """For the eye. Written next to the log."""
        self.put("B", "M1", B(-4000, 5000, 4000, 8000))
        self.view.set_config("edit-connect-angle-mode", "any")
        self.path_mode("Enforce", True)
        for name, tool, points, angle in (("start", "path", [], "any"), ("path", "path", [(-12, 0)], "any"),
                                          ("bend", "path", [(-12, 0), (0, 0)], "ortho"),
                                          ("diagonal", "path", [(-12, 0)], "diagonal"),
                                          ("box", "box", [(-12, 0)], "any"),
                                          ("polygon", "polygon", [(-12, 1), (0, 1)], "any")):
            self.view.set_config("edit-connect-angle-mode", angle)
            if points:
                self.begin(tool, *points)
            else:
                self.mode(tool)
                self.mouse(0, -5, click=False)
                self.wait()
            self.screenshot("picture-" + name)


class _Plain:
    """The hooks without the replay behind a click, which the display leaves out."""

    def __init__(self, hooks):
        self.__dict__.update(ed=hooks.ed, work=hooks.work, layer=hooks.layer, panel=hooks.panel,
                             draw_index=hooks.ed.top.layout().find_layer(*editor.LAYERS[hooks.layer]),
                             _path_outline=hooks._path_outline)


def panel_corner(p):
    return abs(p.x) in (9000, 15000) and p.y in (-2000, 2000, 6000, 10000)


def iterate(view):
    node = view.begin_layers()
    while not node.at_end():
        yield node
        node.next()


def area_limits(test, tool, *points):
    test.begin(tool, *points)
    return area.area.limits


if __name__ == "__main__":
    suite = unittest.TestSuite(PlaceableArea(name) for name in vars(PlaceableArea) if name.startswith("test_")
                               and (not os.environ.get("ONLY") or name in os.environ["ONLY"].split()))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("The placeable area disagrees with the click")
