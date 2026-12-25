# SPDX-License-Identifier: GPL-3.0-or-later
"""#445 The free corner of a Box and of a Polygon stays where it is while the hand moves by a pixel or two.

Real mouse events. A box above its first click is flat for a pixel. The edge of a polygon at any angle passes the
corner of metal at one pixel and not at the next.
"""
# penguin: default mode
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import pya
from penguin import stock_click

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_keepout as base
from test_path_keepout import B, P, gui, hooks, panel, qt


class Spy(pya.EditorHooks):
    shape = None

    def create_shape(self, shape, view_trans):
        self.shape = shape.box.dup() if shape.is_box() else shape.polygon.dup()


class Steady(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key
    start, shapes = base.PathKeepout.start, base.PathKeepout.shapes

    @classmethod
    def setUpClass(cls):
        base.PathKeepout.setUpClass.__func__(cls)
        cls.spy = Spy()
        cls.spy.register("penguin.test-steady-corner")

    def hover(self, x, y):
        self.mouse(x, y, click=False)
        return self.spy.shape

    def pixel(self):
        return 1 / self.view.viewport_trans().mag

    def test_box_right_above_its_first_click(self):
        """The metal of another net crosses the way. Right above the click the corner does not run through it."""
        for layer, space in (("M1", 1400), ("M2", 2000)):
            for angle in ("any", "ortho"):
                for turned in (False, True):
                    with self.subTest(layer=layer, angle=angle, turned=turned):
                        bar = B(-9000, 0, 9000, 3000)
                        self.start(layer, [B(0, -9000, 3000, 9000) if turned else bar], angle=angle)
                        self.view.set_config("edit-grid", "0.05")  # As every design on TR-1um has it (#338).
                        self.mode("box")
                        self.mouse(*((-10, 5) if turned else (5, -10)))
                        first, seen = hooks.area.points[0], []
                        for away in (-3, -2, -1, 0, 1, 2, 1, 0, -1):
                            side = (first.y if turned else first.x) / 1000 + away * self.pixel()
                            box = self.hover(*((8, side) if turned else (side, 8)))
                            self.assertTrue(first in (box.p1, box.p2, P(box.left, box.top), P(box.right, box.bottom)))
                            seen.append(box.right if turned else box.top)
                        self.assertLessEqual(max(seen), -space)
                        self.assertGreater(min(seen), -space - 300)
                        self.key(qt.Key_Escape)

    def test_flat_box_on_free_ground_and_to_its_own_net(self):
        """Nothing is in the way there. The flat box still ends at the pointer."""
        self.start("M1", [B(-9000, 0, 9000, 3000)])
        self.view.set_config("edit-grid", "0.05")  # As every design on TR-1um has it (#338).
        self.mode("box")
        self.mouse(5, -10)
        first = hooks.area.points[0]
        for y in (-6, -14, 1.5):  # The last one is on the metal, which joins it.
            box = self.hover(first.x / 1000, y)
            self.assertLessEqual(abs((box.top if y > -10 else box.bottom) - y * 1000), 400, str(box))

    def corner(self, first):
        """The vertex at the pointer of an outline whose first two clicks are known."""
        return next((p for p in self.spy.shape.each_point_hull() if p not in first), first[-1])

    def test_polygon_behind_metal(self):
        """The hand goes around behind the terminals of two transistors by single pixels.

        The vertex is at another place there. It moves on with the hand and changes the side of the metal once.
        """
        terminals = [B(-11500, 7500, -8500, 10500), B(3600, 7500, 6600, 10500), B(-3300, -1300, -700, 1300),
                     B(700, -1300, 3300, 1300), B(8800, -1300, 11400, 1300)]
        for a, b, most in (((4.6, 1.4), (8.6, .46), 1), ((3.4, -4), (-5, -4), 1), ((-8, 11.5), (3, 11), 0)):
            with self.subTest(to=b):
                self.start("M1", terminals, view=pya.DBox(-15, -8, 15, 18))
                self.mode("polygon")
                self.mouse(0, 2.55)
                self.mouse(-8.5, 6.1)
                first, seen = hooks.area.points[:2], []
                self.assertEqual(len(first), 2)
                n = round(max(abs(b[0] - a[0]), abs(b[1] - a[1])) / self.pixel() / 2)
                for i in range(n):
                    x, y = (p + (q - p) * i / n for p, q in zip(a, b))
                    self.hover(x, y + (i % 3 - 1) * self.pixel())
                    seen.append((round(x, 2), self.corner(first)))
                jumps = [(a, b) for a, b in zip(seen, seen[1:]) if a[1].distance(b[1]) > 1500]
                self.assertLessEqual(len(jumps), most)
                self.key(qt.Key_Escape)

    def test_polygon_over_metal_out_of_reach(self):
        """The hand rests on metal that another net hides, and shakes by a pixel in the middle between both ways round.

        The vertex keeps its side, and the same few places are not checked again for every motion.
        """
        self.start("M1", [B(-4000, 0, 4000, 3000), B(-1500, 8000, 1500, 11000)], view=pya.DBox(-15, -10, 15, 16))
        self.mode("polygon")
        self.mouse(9, -6)
        self.mouse(0, -6)
        first, seen, checks = hooks.area.points[:2], [], []
        self.assertEqual(len(first), 2)
        with patch.object(stock_click, "fixed", wraps=stock_click.fixed) as fixed:
            for i in range(24):
                self.hover((i % 3 - 1) * self.pixel(), 9.5 + (i // 3 % 3 - 1) * self.pixel())
                seen.append(self.corner(first))
                checks.append(fixed.call_count)
        self.assertNotIn(first[-1], seen)
        jumps = [(a, b) for a, b in zip(seen, seen[1:]) if a.distance(b) > 1500]
        self.assertEqual(jumps, [])
        self.assertGreater(checks[8], 0)
        self.assertEqual(checks[-1], checks[8])  # All nine places of the hand are known by then.
        self.key(qt.Key_Escape)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Steady)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Steady corner failed")
