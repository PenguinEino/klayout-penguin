# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with PYTHONPATH=penguin/python python -m unittest discover -s penguin/tests."""
import os
from pathlib import Path
import tempfile
import unittest

from penguin.physical import Anchor, LAYERS, Physical, pya
from penguin.router import _isolated, route

Point, Box = pya.Point, pya.Box


class TestRouter(unittest.TestCase):
    def setUp(self):
        self.layout = pya.Layout()
        self.layout.dbu = 0.001
        self.top = self.layout.create_cell("TOP")
        self.anchors = []

    def add(self, box, net=None, layer="M1"):
        self.top.shapes(self.layout.layer(*LAYERS[layer])).insert(box)
        if net:
            self.anchors.append(Anchor(net, layer, box.center()))

    def checked(self, start, end, width=1800, layer="M1"):
        if layer == "GC":
            pad = Box(start, start).enlarged(1300)
            self.add(pad, "Y")
            self.add(pad, layer="GC")
            self.add(Box(start, start).enlarged(500), layer="CO")
            self.top.shapes(self.layout.layer(48, 0)).insert(pya.Text("Y", pya.Trans(start)))
        snapshot = Physical(self.top, self.anchors)
        path = route(snapshot, "Y", layer, start, end, width)
        self.assertTrue(path)
        self.assertEqual((path[0], path[-1]), (start, end))
        for a, b in zip(path, path[1:]):
            self.assertTrue((a.x == b.x) ^ (a.y == b.y))
        for a, b, c in zip(path, path[1:], path[2:]):
            self.assertNotEqual(a.x == b.x, b.x == c.x)
        wire = pya.Region(pya.Path(path, width).polygon())
        self.assertEqual(snapshot.check("Y", {layer: wire}), [])
        return path

    def test_direct_and_corner(self):
        self.add(Box(5000, -1000, 7000, 1000), "GND", "M2")
        self.assertEqual(self.checked(Point(0, 0), Point(12000, 0)),
                         [Point(0, 0), Point(12000, 0)])
        self.add(Box(5000, -1000, 7000, 1000))
        self.assertEqual(self.checked(Point(0, 0), Point(12000, 6000)),
                         [Point(0, 0), Point(0, 6000), Point(12000, 6000)])

    def test_walk_around_and_extract(self):
        self.add(Box(-1000, -1000, 1000, 1000), "Y")
        self.add(Box(19000, -1000, 21000, 1000), "Y")
        self.add(Box(9000, -5000, 11000, 5000), "GND")
        path = self.checked(Point(0, 0), Point(20000, 0))
        self.assertEqual(len(path), 4)
        self.assertEqual(abs(path[1].y), 7300)
        self.assertEqual(self.top.shapes(self.layout.layer(13, 0)).size(), 3)
        self.assertEqual([v.rule for v in Physical(self.top, self.anchors).report()], ["OPEN"])
        self.top.shapes(self.layout.layer(13, 0)).insert(pya.Path(path, 1800))
        self.assertEqual(Physical(self.top, self.anchors).report(True), [])

    def test_slots_exact_width_and_alternating_obstacles(self):
        # A channel exactly 2 × spacing + minimum width must remain open.
        self.add(Box(7500, 5000, 10000, 22000))
        self.add(Box(7500, -22000, 10000, 400))
        self.add(Box(18000, -500, 20000, 22000))
        path = self.checked(Point(0, 0), Point(30000, 0))
        self.assertIn(2700, [p.y for p in path])
        self.assertLessEqual(min(p.y for p in path), -2800)
        self.assertGreaterEqual(len(path), 6)

    def test_target_component(self):
        # A split row, then the same row with its only link restored.
        blocked = [{(2, 0)}, set()]
        self.assertTrue(_isolated((5, 0), (0, 0), range(6), [0], blocked))
        blocked[0].clear()
        self.assertFalse(_isolated((5, 0), (0, 0), range(6), [0], blocked))
        # Exceeding the small-component budget must not veto a long path.
        self.assertFalse(_isolated((99, 0), (0, 0), range(100), [0], blocked))

    def test_enclosed_and_bad_requests(self):
        ring = pya.Region(Box(-6000, -6000, 6000, 6000)) - pya.Region(Box(-4000, -4000, 4000, 4000))
        self.top.shapes(self.layout.layer(13, 0)).insert(ring)
        s = Physical(self.top, self.anchors)
        a, b = Point(0, 0), Point(18000, 0)
        self.assertEqual(route(s, "Y", "M1", a, b, 1800), [])
        self.assertEqual(route(s, "Y", "M1", b, a, 1800), [])
        self.assertEqual(route(s, "", "M1", b, a, 1800), [])
        self.assertEqual(route(s, "Y", "V1", b, a, 1800), [])
        self.assertEqual(route(s, "Y", "M2", b, a, 1800), [])
        self.assertEqual(route(s, "Y", "M1", a, a, 1800), [])

    def test_gate_avoids_active(self):
        for layer in ("AN", "AP"):
            with self.subTest(layer=layer):
                self.top.clear()
                self.anchors.clear()
                self.add(Box(-4000, -1500, 4000, 1500), layer=layer)
                path = self.checked(Point(0, -10000), Point(0, 10000), 1000, "GC")
                self.assertGreaterEqual(abs(path[1].x), 4900)

    def test_anchor_without_metal(self):
        self.anchors.append(Anchor("A", "M1", Point(0, 0)))
        path = self.checked(Point(-12000, 0), Point(12000, 0))
        self.assertGreater(abs(path[1].y), 900)

    def test_same_net_gap_and_forbidden_terminal(self):
        self.add(Box(-2000, 1200, 2000, 3200), "Y")
        self.assertGreater(len(self.checked(Point(-10000, 0), Point(10000, 0))), 2)
        self.add(Box(9000, -1000, 11000, 1000), "GND")
        s = Physical(self.top, self.anchors)
        for x in (10000, 9000):
            self.assertEqual(route(s, "Y", "M1", Point(-10000, 0), Point(x, 0), 1800), [])

    def test_cross_poly_resistor(self):
        self.add(Box(-4000, -1500, 4000, 1500), layer="GR")
        path = self.checked(Point(0, -10000), Point(0, 10000), 1000, "GC")
        self.assertGreaterEqual(abs(path[1].x), 5700)

    def test_wide_metal_and_dbu(self):
        self.layout.dbu = 0.005
        self.add(Box(-1100, -1100, 1100, 1100), "GND")
        path = self.checked(Point(-4000, 0), Point(4000, 0), 2000)
        self.assertGreaterEqual(abs(path[1].y), 2500)
        self.add(Box(-300, -300, 300, 300), "GND", "M2")
        path = self.checked(Point(0, 4000), Point(0, -4000), 600, "M2")
        self.assertGreaterEqual(abs(path[1].x), 1000)

    @unittest.skipUnless(os.environ.get("PDK") == "TR-1um" and hasattr(pya, "Application"),
                         "Requires the TR-1um KLayout library and verification decks")
    def test_inverter_with_ground_obstacle(self):
        from penguin import schematic, verify
        source = Path(os.environ["PDK_ROOT"]) / "TR-1um/libs.tech/xschem/TR-1um_5_stdcell/INV_X1.sch"
        project = schematic.read(source)
        top = self.layout.create_cell(project["cell"])
        schematic.apply(top, project)
        terminals = schematic.anchors(top, project)
        points = {label: point for _, _, point, label, _ in terminals}
        metal = top.shapes(self.layout.layer(*LAYERS["M1"]))
        # Put grounded metal across the straight drain-to-drain route.
        source = points["M2.S"]
        metal.insert(pya.Path([source, Point(source.x, 12500), Point(6000, 12500)], 1800))

        def connect(net, a, b):
            path = route(Physical(top, terminals), net, "M1", a, b, 1800)
            self.assertTrue(path, net)
            metal.insert(pya.Path(path, 1800))
            return path

        drains = connect("Y", points["M2.D"], points["M7.D"])
        self.assertGreaterEqual(len(drains), 4)
        connect("A", points["M2.G"], points["M7.G"])
        connect("GND", source, points["port.GND"])
        connect("VDD", points["M7.S"], points["port.VDD"])
        for net, x in (("A", points["M2.G"].x), ("Y", drains[1].x)):
            port = points["port." + net]
            connect(net, port, Point(x, port.y))

        self.assertEqual(Physical(top, terminals).report(True), [])
        with tempfile.TemporaryDirectory() as work:
            result = verify.run(top, project, work)
            self.assertEqual(result["drc_count"], 0)
            self.assertTrue(result["lvs_match"])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestRouter)
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        raise RuntimeError("Router tests failed")
