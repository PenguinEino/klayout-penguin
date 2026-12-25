# SPDX-License-Identifier: GPL-3.0-or-later
"""Manufacturing-grid outlines. All distances below are integer DBU unless noted."""
from math import sqrt
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin import path_grid
from penguin.tech import pya

P, R = pya.Point, pya.Region


class PathGrid(unittest.TestCase):
    def outline(self, coords, width, bgn=0, end=0, minimum=0, grid=50):
        spine = [P(x, y) for x, y in coords]
        path = pya.Path(spine, width, bgn, end)
        before = str(path)
        poly, widths = path_grid.polygon_with_widths(path, grid, minimum)
        self.assertEqual(str(path), before)
        self.assertEqual(widths, tuple(sorted(set(widths))))
        self.assertTrue(all(w >= max(width, minimum) for w in widths))
        self.assertTrue(poly.is_halfmanhattan())
        self.assertTrue(R(poly).grid_check(grid, grid).is_empty())
        self.assertTrue(R(poly).strange_polygon_check().is_empty())
        stroke = pya.Edges([pya.Edge(a, b) for a, b in zip(spine, spine[1:]) if a != b])
        self.assertTrue((stroke - R(poly)).is_empty())
        reverse = pya.Path(spine[::-1], width, end, bgn)
        self.assertEqual(poly, path_grid.polygon(reverse, grid, minimum))
        return poly, widths

    def test_flush_diagonal_all_quadrants(self):
        # Rounding each corner independently to 600 instead of 650 would
        # put the two parallel edges less than 1.8 µm apart.
        for dx, dy in ((1, 1), (1, -1), (-1, -1), (-1, 1)):
            poly, (w,) = self.outline([(0, 0), (10000*dx, 10000*dy)], 500, minimum=1800)
            self.assertAlmostEqual(w, 1300*sqrt(2))
            self.assertTrue(R(poly).width_check(1800).is_empty())
            self.assertEqual({(p.x*dx, p.y*dy) for p in poly.each_point_hull()},
                             {(-650, 650), (650, -650), (9350, 10650), (10650, 9350)})

    def test_mixed_miters_and_parity(self):
        poly, (w,) = self.outline([(0, 0), (10000, 0), (15000, 5000),
                                  (20000, 0), (30000, 0)], 3000)
        self.assertAlmostEqual(w, 2150*sqrt(2))
        self.assertTrue(R(poly).width_check(3000).is_empty())
        self.assertEqual({p.y for p in poly.each_point_hull() if p.x == 15000}, {2850, 7150})
        # Flush cap with even parity forces the diagonal supports from 43
        # to 44 pitches. The second diagonal ends with a square extension.
        mixed, widths = self.outline([(0, 0), (10000, 10000), (10000, 20000),
                                      (20000, 30000)], 3000, end=1500)
        self.assertEqual(len(widths), 2)
        self.assertAlmostEqual(widths[0], 2150*sqrt(2))
        self.assertAlmostEqual(widths[1], 2200*sqrt(2))
        self.assertTrue(R(mixed).width_check(3000).is_empty())

    def test_axial_duplicate_and_collinear_points(self):
        poly, widths = self.outline([(0, 0), (2000, 0), (2000, 0), (4000, 0)], 1800, 900, 300)
        self.assertEqual(poly, pya.Polygon(pya.Box(-900, -900, 4300, 900)))
        self.assertEqual(widths, ())
        poly, _ = self.outline([(-501, -19), (9999, -19)], 1801, 101, 201)
        self.assertEqual(poly.bbox(), pya.Box(-650, -950, 10200, 900))

    def test_extensions_and_large_coordinates(self):
        for x, y, width, bgn, end, grid in (
                (0, 0, 1800, 900, 900, 50), (8, 17, 1850, 925, 925, 50),
                (-20, 7, 1000, 0, 0, 50), (1000000001, -999999997, 1801, 0, 127, 5)):
            with self.subTest(x=x, width=width):
                poly, (w,) = self.outline([(x, y), (x+9000, y+9000)], width, bgn, end, grid=grid)
                pts = list(poly.each_point_hull())
                t = [(p.x-x)+(p.y-y) for p in pts]
                across = [(p.x-x)-(p.y-y) for p in pts]
                self.assertAlmostEqual((max(across)-min(across))/sqrt(2), w)
                for actual, required in ((-min(t), bgn), (max(t)-18000, end)):
                    self.assertGreaterEqual(actual / sqrt(2), required)
                    self.assertLessEqual(actual / sqrt(2), required + grid)
                for side in (-min(across), max(across)):
                    self.assertGreaterEqual(side / sqrt(2), width/2)

    def test_unsupported_spines_and_caps(self):
        for coords in ([(0, 0), (0, 0)], [(0, 0), (2000, 2001)],
                       [(0, 0), (5000, 0), (0, 5000)],  # 135° turn
                       [(0, 0), (5000, 0), (0, 0)],
                       [(0, 0), (5000, 0), (5000, 900)],  # reversed inner side
                       [(0, 0), (5000, 0), (5000, 5000), (0, 5000), (0, 900)],
                       [(0, 0), (5000, 0), (5000, 5000), (0, 5000), (0, -5000)],
                       [(21, 0), (9021, 9000)]):  # conflicting cap parity, >1 pitch
            with self.subTest(coords=coords), self.assertRaises(ValueError):
                path_grid.polygon(pya.Path([P(*p) for p in coords], 1800), 50)
        for bgn, end, rounded in [(-100, 0, False), (0, -100, False), (900, 900, True)]:
            with self.assertRaises(ValueError):
                path_grid.polygon(pya.Path([P(), P(8000, 8000)], 1800, bgn, end, rounded), 50)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PathGrid)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Path grid regression")
