# SPDX-License-Identifier: GPL-3.0-or-later
"""#311 A wide Path at any angle ended KLayout while the pointer moved.

A clip can leave nothing but horizontal edges. The edge processor drops these
and then read the first edge of an empty list. A failure ends this process.
"""
from pathlib import Path
import random
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_native_snap as native
import test_stock_gui as gui
from penguin import editor, stock_preview, ui

B, P, R, E = pya.Box, pya.Point, pya.Region, pya.Edge
panel, hooks = ui.panel, stock_preview.hooks


def slanted(rng):
    a = P(rng.randint(-20000, 20000), rng.randint(-20000, 20000))
    b = a + pya.Vector(rng.randint(-300000, 300000), rng.randint(-60000, 60000))
    return pya.Path([a, b], 2 * rng.randint(300, 3000)).polygon()


def grazing(rng, polygon):
    """A box with one corner within 2 DBU of an edge. Rounding decides these cases."""
    edge, t = rng.choice(list(polygon.each_edge())), rng.random()
    x = round(edge.x1 + t * edge.dx()) + rng.randint(-2, 2)
    y = round(edge.y1 + t * edge.dy()) + rng.randint(-2, 2)
    return B(x, y, x + rng.choice((-1, 1)) * rng.randint(1, 6000), y + rng.choice((-1, 1)) * rng.randint(1, 6000))


class SlantedAnd(unittest.TestCase):
    def same(self, a, b):
        both, expected = a & b, a - (a - b)
        self.assertTrue((both ^ (b & a)).is_empty(), (str(a), str(b)))
        # A slanted edge is cut at whole DBU, once here and twice in the other formula.
        # Only a sliver of up to 2 DBU can differ.
        self.assertTrue((both ^ expected).sized(-1).is_empty(), (str(a), str(b)))
        return both

    def test_reported(self):
        a = R(pya.Polygon([P(292504, -54059), P(-12496, -2959), P(-11504, 2959), P(293496, -48141)]))
        self.assertTrue(self.same(a, R(B(36000, -5000, 38000, -2300))).is_empty())

    def test_only_horizontal_edges(self):
        ep = pya.EdgeProcessor()
        for edges in ([E(0, 0, 10, 0)], [E(0, 0, 10, 0), E(10, 0, 0, 0)], [E(5, 5, 5, 5)]):
            self.assertEqual(ep.simple_merge_e2p(edges, False, False), [])
        # The next input on the same processor is not affected.
        self.assertEqual(ep.simple_merge_e2p(list(pya.Polygon(B(0, 0, 9, 9)).each_edge()), False, False),
                         [pya.Polygon(B(0, 0, 9, 9))])

    def test_flat_box(self):
        """A box without height, as in a child cell of test_stock_hierarchy."""
        around = R(B(100, 90, 120, 110))
        for trans in (pya.Trans(), pya.Trans.R90):
            flat = R(B(109, 100, 112, 100)).transformed(trans)
            raw = R(pya.Polygon([P(109, 100), P(112, 100), P(109, 100)], True)).transformed(trans)
            other = around.transformed(trans)
            for shape in (flat, raw):
                self.assertTrue(shape.merged().is_empty())
                self.assertEqual((shape & other).area(), 0)
                self.assertEqual((shape - other).area(), 0)
                self.assertTrue(((shape + other).merged() ^ other).is_empty())

    def test_random(self):
        rng = random.Random(311)
        overlaps = 0
        for _ in range(20000):
            wire = slanted(rng)
            for other in (R(grazing(rng, wire)), R(slanted(rng)),
                          R([grazing(rng, wire) for _ in range(3)]).merged()):
                overlaps += not self.same(R(wire), other).is_empty()
        self.assertGreater(overlaps, 20000)

    def test_random_manhattan(self):
        """Nothing is rounded here: the results are identical."""
        rng = random.Random(1)

        def boxes():
            return R([B(x, y, x + rng.randint(0, 9), y + rng.randint(0, 9))
                      for x, y in ((rng.randint(0, 20), rng.randint(0, 20)) for _ in range(4))])
        for _ in range(20000):
            a, b = boxes(), boxes()
            self.assertTrue(((a & b) ^ (a - (a - b))).merged().is_empty(), (str(a), str(b)))


class Hover(unittest.TestCase):
    mouse, mode, state = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.state
    setUpClass = native.NativeSnap.setUpClass

    def test_wide_path_at_any_angle(self):
        native.NativeSnap.setUp(self)
        panel.detour.checked = False
        # The corner of this metal of another net touches the edge of the wire by less than 1 DBU.
        editor.put(self.top, "C", {"M1": R(B(36000, -5000, 38000, -2300))})
        gui.settle()
        panel.tick()
        self.mode("path")
        self.view.set_config("edit-path-width", "6")
        gui.settle()
        before = self.state()
        for snap in (True, False):
            panel.snap.checked = snap
            self.view.zoom_box(pya.DBox(-24, -14, 24, 14))
            gui.settle()
            self.mouse(-12, 0)
            # Close to the end one pixel is finer than the grid.
            self.view.zoom_box(pya.DBox(283, -57, 303, -45))
            gui.settle()
            for y in range(-520, -500):
                self.mouse(293, y / 10, click=False)
                self.assertIsNotNone(hooks.ed)  # Still drawing
            self.view.cancel()
            self.assertEqual(self.state(), before)


if __name__ == "__main__":
    load = unittest.defaultTestLoader.loadTestsFromTestCase
    if not unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(
            unittest.TestSuite(map(load, (SlantedAnd, Hover)))).wasSuccessful():
        raise RuntimeError("Slanted AND failed")
