# SPDX-License-Identifier: GPL-3.0-or-later
"""Route centerlines must obey the same spacing as the live geometry checks."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin import router
from penguin.physical import Anchor, LAYERS, Physical, pya
from penguin.tr1um import TR1UM

B, P, R = pya.Box, pya.Point, pya.Region


class RouteSnap(unittest.TestCase):
    def setUp(self):
        self.layout = pya.Layout()
        self.layout.dbu = 0.001
        self.top = self.layout.create_cell("TOP")
        self.anchors = []

    def add(self, layer, shape, net=None):
        self.top.shapes(self.layout.layer(*LAYERS[layer])).insert(shape)
        if net:
            self.anchors.append(Anchor(net, layer, shape.center()))

    def check(self, snapshot, layer, x, width):
        wire = pya.Path([P(x, -20000), P(x, 20000)], width)
        return {issue.rule for issue in snapshot.check("A", {layer: R(wire.polygon())})}

    def test_wide_route_clearance(self):
        self.add("M1", B(0, -30000, 2000, 30000), "B")
        state = Physical(self.top, self.anchors)
        self.assertEqual(self.check(state, "M1", -7400, 12000), {"M1.SW"})
        self.assertEqual(state.snap("A", "M1", P(-7900, 0), 1000, 6000), P(-8000, 0))
        self.assertEqual(self.check(state, "M1", -8000, 12000), set())
        self.assertEqual(state.snap("A", "M1", P(-7900, 0), 99, 6000), P(-7900, 0))
        self.assertEqual(state.snap("B", "M1", P(-7900, 0), 1000, 6000), P(-7900, 0))
        self.assertEqual(state.snap("A", "M2", P(-7900, 0), 1000, 6000), P(-7900, 0))

    def test_threshold_in_snap_guides_and_detour(self):
        self.add("M1", B(-2000, -2000, 2000, 2000), "B")
        start, end = P(-20000, 0), P(20000, 0)
        for threshold in (10, 6):
            tech = replace(TR1UM, wide={"M1": (threshold, 2)})
            state = Physical(self.top, self.anchors, tech)
            for delta in (-100, 0, 100):
                width = threshold * 1000 + delta
                target = 2000 + width // 2 + (2000 if delta > 0 else 1400)
                with self.subTest(threshold=threshold, delta=delta):
                    p = state.snap("A", "M1", P(0, target - 100), 1000, width // 2)
                    self.assertEqual(p, P(0, target))
                    block = state.route_obstacles("A", "M1", B(-30000, -30000, 30000, 30000), width)
                    self.assertEqual(block.bbox().top, target)
                    path = router.route(state, "A", "M1", start, end, width)
                    self.assertTrue(path)
                    self.assertEqual(max(abs(pt.y) for pt in path), target)
                    self.assertEqual(state.check("A", {"M1": R(pya.Path(path, width).polygon())}), [])

    def test_grid_rounding_and_half_grid_centers(self):
        self.add("M1", B(0, -30000, 2000, 30000), "B")
        state = Physical(self.top, self.anchors)
        for width, x in ((1850, -2325), (10050, -7025)):
            with self.subTest(width=width):
                p = state.snap("A", "M1", P(x + 75, 0), 1000, width // 2)
                self.assertEqual(p, P(x, 0))
                self.assertEqual(self.check(state, "M1", p.x, width), set())
        # Existing off-grid metal must never pull the new wire inside clearance.
        self.add("M1", B(20040, -30000, 22010, 30000), "B")
        state = Physical(self.top, self.anchors)
        for x, expected in ((17750, 17700), (24300, 24350)):
            p = state.snap("A", "M1", P(x, 0), 100, 900)
            self.assertEqual(p, P(expected, 0))
            self.assertEqual(self.check(state, "M1", p.x, 1800), set())

    def test_gate_layer_obstacles(self):
        for obstacle, target, code in (("AN", -900, "GA.AN"), ("AP", -900, "GA.AP"),
                                       ("GR", -1700, "GC.GR"), ("V1", -1700, "V1.GA")):
            with self.subTest(obstacle=obstacle):
                self.top.clear()
                if obstacle == "V1":
                    for k, reg in Physical(self.top, []).via(P(700, 0)).items():
                        self.add(k, reg)
                else:
                    self.add(obstacle, B(0, -5000, 2000, 5000))
                # Keep the far end on a discharged landing while checking
                # only the active, resistor or via clearance near y=0.
                pad = B(-4000, 18700, 5000, 21300)
                for layer in ("M1", "GC"):
                    self.add(layer, pad)
                self.add("CO", B(0, 19500, 1000, 20500))
                self.top.shapes(self.layout.layer(48, 0)).insert(pya.Text("A", 500, 20000))
                state = Physical(self.top, [Anchor("A", "M1", pad.center())])
                p = state.snap("A", "GC", P(target + 50, 0), 100, 500)
                self.assertEqual(p, P(target, 0))
                self.assertIn(code, self.check(state, "GC", target + 50, 1000))
                self.assertEqual(self.check(state, "GC", p.x, 1000), set())
                if obstacle in ("AN", "AP"):
                    # Edge contact and 50 nm of new gate over active are
                    # distinct from a subminimum positive gap.
                    self.assertIn(code, self.check(state, "GC", -500, 1000))
                    self.assertIn("UNSUPPORTED", self.check(state, "GC", -450, 1000))
                    self.assertEqual(state.snap("A", "GC", P(-950, 0), 100, 500), P(-900, 0))
                    self.assertEqual(self.check(state, "GC", -950, 1000), set())
                    self.assertEqual(state.snap("A", "GC", P(2850, 0), 100, 500), P(2900, 0))
                    self.assertEqual(self.check(state, "GC", 2900, 1000), set())

    def test_other_missing_anchor_is_not_a_destination(self):
        state = Physical(self.top, [Anchor("B", "M1", P(0, 0))])
        self.assertEqual(state.snap("A", "M1", P(-900, 0), 100, 900), P(-950, 0))
        self.assertEqual(self.check(state, "M1", -900, 1800), {"SHORT"})
        self.assertEqual(self.check(state, "M1", -950, 1800), set())
        self.assertEqual(state.snap("B", "M1", P(-900, 0), 100, 900), P(-900, 0))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RouteSnap)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Route snap tests failed")
