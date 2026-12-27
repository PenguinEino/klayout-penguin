# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the complete TR-1um MOS masks against the original KLayout operations."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin import tr1um
from penguin.physical import Physical, pya
from penguin.tr1um import LAYERS

B, P, R = pya.Box, pya.Point, pya.Region


def region(*shapes):
    result = R()
    for shape in shapes:
        result.insert(shape)
    return result.merged()


def slope(x, y, w=1000, h=1000):
    return pya.Polygon([P(x, y), P(x, y+h), P(x+w, y+h), P(x+w, y+h//2)])


def combined(r):
    return r["GC"] + r["GR"]


class MosGeometry(unittest.TestCase):
    def compare(self, **layers):
        layout = pya.Layout()
        layout.dbu = .001
        top = layout.create_cell("MOS")
        for name, polygons in layers.items():
            top.shapes(layout.layer(*LAYERS[name])).insert(polygons)
        with patch.object(tr1um, "_spacing_poly", combined), \
                patch.object(tr1um, "_standard_cuts", return_value=False):
            expected = Physical(top, [])
            report = expected.report(True)
        actual = Physical(top, [])
        self.assertEqual(actual.report(True), report)
        self.assertEqual(actual._dimensions(), expected._dimensions())
        return report

    def test_diagonal_gate_clipping(self):
        # A local merge at these sloping joins changes the ends of GA markers.
        for gc, active in (
            (region(slope(1600, -400, 4000, 200), slope(1400, 1199, 800, 1000),
                    B(1000, -1400, 2200, -400), B(1, -1600, 1001, 1400)), B(1001, -400, 3401, 1600)),
            (region(B(-200, -2000, 3800, -1600), B(2600, -1000, 6600, 200),
                    slope(400, -1600, 1800, 2000)), B(-1200, -1401, 600, 999)),
            (region(B(0, 2200, 3000, 3200), B(-1600, -1400, 200, 1000),
                    slope(2200, 800, 1000, 2400), slope(-1200, 3000, 3000, 1000)), B(200, 2000, 600, 4000)),
        ):
            for layer in ("AN", "AP"):
                with self.subTest(gc=str(gc), layer=layer):
                    report = self.compare(GC=gc, **{layer: R(active)})
                    self.assertTrue(any(v.rule == "GA." + layer for v in report))

    def test_diagonal_contact_clipping(self):
        # Projected gaps can gain or lose a DBU when an edge is clipped twice.
        for cuts in (region(B(1400, 601, 2400, 1601), slope(1999, 2600), slope(1200, 2200)),
                     region(slope(-1199, 2800), slope(-1, 2400), slope(800, -600), B(-400, 1400, 600, 2400)),
                     region(slope(-799, 2200), slope(0, 3200), B(1600, 1800, 2600, 2800), slope(-1000, 3200))):
            with self.subTest(cuts=str(cuts)):
                self.assertFalse(tr1um._standard_cuts(cuts, 1000))
                self.compare(GC=R(B(-4000, -7000, -3000, 7000)), AN=R(B(-6000, -5000, 6000, 5000)), CO=cuts)

    def test_gate_spacing_and_other_masks(self):
        gc = R(B(0, 0, 1000, 4000))
        for delta in (-1, 0, 1):
            active = R(B(1400 + delta, 0, 5000, 4000))
            layers = dict(GC=gc, GR=R(), AN=active, AP=R())
            self.assertFalse(tr1um._spacing_poly(layers).merged_semantics)
            self.assertTrue(gc.merged_semantics)
            report = self.compare(**layers)
            self.assertEqual(sum(v.rule == "GA.AN" for v in report), int(delta < 0))
        for name in ("GR", "AN", "AP"):
            mixed = {**layers, name: R(slope(1200, 500))}
            self.assertTrue(tr1um._spacing_poly(mixed).merged_semantics)
            self.compare(**mixed)

    def test_unmerged_tagged_and_hollow_gates(self):
        box = B(0, 0, 4000, 4000)
        tagged = region(pya.PolygonWithProperties(pya.Polygon(box), {1: 7}))
        for gate in (R(box) + R(box.moved(1000, 0)), tagged, R(box) - R(box.enlarged(-1000))):
            layers = dict(GC=gate, GR=R(), AN=R(B(4200, 1000, 5200, 3000)), AP=R())
            self.assertTrue(tr1um._spacing_poly(layers).merged_semantics)
            self.compare(**layers)

    def test_supports_touching_at_one_corner(self):
        gc = R(B(-2000, -12000, -1000, 12000))
        active = R(B(-4000, -10000, 10000, 10000))
        for delta in (-1, 0, 1):
            # Each cut has two supports at exactly 1 µm. Their four gap
            # polygons would merge into one, losing all four correct counts.
            cuts = region(*(B(x, y, x+1000, y+1000) for x in (0, 2000+delta) for y in (0, 2000)))
            self.assertTrue(tr1um._standard_cuts(cuts, 1000))
            report = self.compare(GC=gc, AN=active, CO=cuts)
            missing = [v.box for v in report if v.rule == "CO.SM" and not v.edges]
            self.assertEqual(len(missing), 4 if delta > 0 else 0)
            self.assertEqual(sum(v.rule == "CO.SM" and bool(v.edges) for v in report), 2 if delta < 0 else 0)

    def test_clipped_cuts_and_both_dimensions(self):
        gc = R(B(-2000, -4000, -1000, 4000))
        cuts = region(B(0, 0, 1000, 1000), B(2000, 0, 3000, 1000))
        active = R(B(-4000, -2000, 6000, 2000)) - R(B(300, 300, 700, 2000))
        self.assertTrue(cuts.non_squares().is_empty())
        self.assertFalse((cuts & active).non_rectangles().is_empty())
        self.assertFalse(tr1um._standard_cuts(cuts & active, 1000))
        self.compare(GC=gc, AN=active, CO=cuts)
        report = self.compare(GC=gc, AN=active, CO=R(B(2000, 0, 2999, 1001)))
        self.assertEqual(len([v for v in report if v.rule == "CO.WM" and not v.edges]), 2)
        for size in (999, 1000, 1001):
            square = R(B(2000, 0, 2000+size, size))
            report = self.compare(GC=gc, AN=active, CO=square)
            self.assertEqual(sum(v.rule == "CO.WM" and not v.edges for v in report), int(size != 1000))

    def test_touching_cuts_with_distinct_properties(self):
        cuts = region(*(pya.PolygonWithProperties(pya.Polygon(B(x, 0, x+1000, 1000)), {1: x})
                        for x in (0, 1000, 3000)))
        self.assertTrue(cuts.is_merged())
        self.assertEqual(cuts.count(), 3)
        self.assertFalse(tr1um._standard_cuts(cuts, 1000))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MosGeometry)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("MOS geometry mismatch")
