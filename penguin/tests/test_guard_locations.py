# SPDX-License-Identifier: GPL-3.0-or-later
"""A rejected edit points to the local contact, even with remote labels."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin.physical import Anchor, LAYERS, Physical, pya
from penguin import meetings

B, P = pya.Box, pya.Point


class GuardLocations(unittest.TestCase):
    def setUp(self):
        self.layout = pya.Layout()
        self.cell = self.layout.create_cell("TOP")
        self.anchors = []

    def snapshot(self):
        return Physical(self.cell, self.anchors)

    def add(self, layer, shape, net=None, point=None):
        self.cell.shapes(self.layout.layer(*LAYERS[layer])).insert(shape)
        if net:
            self.anchors.append(Anchor(net, layer, point or shape.center()))

    def shorts(self, old):
        snap = self.snapshot()
        before = snap.report()
        faults = snap.violations_since(old, drc=False)
        self.assertEqual(snap.report(), before)
        return [v for v in faults if v.rule == "SHORT"]

    def rails(self, y=0):
        self.add("M1", B(-200000, y, -4000, y+3000), "A", P(-198000, y+500))
        self.add("M1", B(4000, y, 200000, y+3000), "B", P(198000, y+500))

    def test_extension_touches_opposite_net(self):
        self.rails()
        before = self.snapshot()
        self.add("M1", B(-8000, 500, 8000, 2500), "A", P(-8000, 500))
        fault, = self.shorts(before)
        self.assertEqual(fault.nets, ("A", "B"))
        self.assertEqual(fault.layer, "M1")
        self.assertTrue(fault.box.contains(P(4000, 1500)), fault)
        self.assertLessEqual(fault.box.width(), 1)

    def test_two_unlabeled_bridges_of_the_same_net_pair(self):
        for y in (0, 10000):
            self.rails(y)
        before = self.snapshot()
        for y in (0, 10000):
            self.add("M1", B(-4000, y+500, 4000, y+2500))
        faults = self.shorts(before)
        self.assertEqual(len(faults), 2)
        self.assertEqual({v.box.center().y for v in faults}, {1500, 11500})
        for v in faults:
            self.assertLessEqual(abs(abs(v.box.center().x)-4000), 1)
            self.assertLessEqual(v.box.width(), 1)

    def test_mid_span_cut_is_exact(self):
        self.add("M1", B(-100000, -2000, 120000, 2000), "A", P(-95000, 0))
        self.add("M2", B(7000, -100000, 11000, 100000), "B", P(9000, 95000))
        before = self.snapshot()
        cut = B(8300, -700, 9700, 700)
        self.add("V1", cut)
        fault, = self.shorts(before)
        self.assertEqual((fault.layer, fault.box), ("V1", cut))

    def test_scattered_meetings(self):
        """One short through distant landings. A bent shape spans two search boxes."""
        via = self.layout.create_cell("CUT")
        via.shapes(self.layout.layer(*LAYERS["V1"])).insert(B(-500, -500, 500, 500))
        self.add("M2", B(-1000, -1000, 201000, 1000))
        metal = self.cell.shapes(self.layout.layer(*LAYERS["M1"]))
        positions = (0, 100000, 200000)
        for x in positions:
            self.cell.insert(pya.CellInstArray(via.cell_index(), pya.Trans(1, x == 100000, x, 0)))
            for name, left, right in (("A", -2000, 2000), ("B", 1500, 4500)):
                box = B(x + left, -1000, x + right, 1000)
                shape = box
                if not x and name == "B":
                    shape = pya.Polygon([box.p1, P(4500, -1000), P(4500, 3000),
                                         P(101000, 3000), P(101000, 4000), P(1500, 4000)])
                metal.insert(shape).set_property(1, name)
                self.anchors.append(Anchor(name, "M1", box.center()))
        for x in range(110000, 195000, 3000):
            metal.insert(B(x, -1000, x + 1000, 1000))
        state = self.snapshot()
        key = state._cluster("M1", P(0, 0))
        self.assertEqual(state.probe("M1", P(100000, 0)), {"A", "B"})
        seen = []

        def tag(s):
            name = s.property(1)
            if name:
                seen.append((name, s.bbox().left))
            return name

        places = meetings.find(self.cell, state, key, ("A", "B"), tag)
        self.assertCountEqual(seen, [(name, x + dx) for x in positions for name, dx in (("A", -2000), ("B", 1500))])
        self.assertEqual(places, [("M1", B(x + 1500, -1000, x + 2000, 1000)) for x in positions])

    def test_ignore_same_net_cut_in_multi_shape_edit(self):
        self.rails()
        self.add("M2", B(-102000, -20000, -98000, 20000), "A")
        before = self.snapshot()
        self.add("V1", B(-100700, 800, -99300, 2200))
        self.add("M1", B(-8000, 500, 8000, 2500), "A", P(-8000, 500))
        fault, = self.shorts(before)
        self.assertEqual(fault.layer, "M1")
        self.assertTrue(fault.box.contains(P(4000, 1500)), fault)

    def test_cut_gate_reports_diffusion_join(self):
        self.add("AN", B(-15000, -2000, 15000, 2000))
        self.add("GC", B(-500, -5000, 500, 5000))
        for x, net in ((-12000, "A"), (12000, "B")):
            self.add("CO", B(x-500, -500, x+500, 500))
            self.add("M1", B(x-1300, -1300, x+1300, 1300), net)
        before = self.snapshot()
        self.cell.shapes(self.layout.layer(*LAYERS["GC"])).clear()
        fault, = self.shorts(before)
        self.assertEqual(fault.layer, "AN")
        self.assertLessEqual(abs(fault.box.center().x), 500)
        self.assertLessEqual(fault.box.width(), 1)

    def test_buried_assignment_no_added_area(self):
        self.add("M1", B(-100000, -2000, 100000, 2000), "A", P(-99000, 0))
        before = self.snapshot()
        here = P(50000, 0)
        self.anchors.append(Anchor("B", "M1", here, "wire"))
        fault, = self.shorts(before)
        self.assertTrue(fault.box.contains(here))
        self.assertLessEqual(fault.box.width(), 2)

    def test_corner_contact_with_unassigned_metal(self):
        self.add("M1", B(-20000, -2000, -5000, 0), "A")
        self.add("M1", B(0, 0, 20000, 20000))
        # A pad opening. The other end of this metal is not known.
        self.add("PO", B(5000, 5000, 15000, 15000))
        before = self.snapshot()
        self.add("M1", B(-5000, -2000, 0, 0))
        fault, = self.snapshot().violations_since(before, drc=False)
        self.assertEqual(fault.rule, "UNKNOWN")
        self.assertTrue(fault.box.contains(P(0, 0)))
        self.assertLessEqual(fault.box.area(), 1)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GuardLocations)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Contact localization failed")
