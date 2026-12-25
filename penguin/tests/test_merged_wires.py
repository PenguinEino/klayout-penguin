# SPDX-License-Identifier: GPL-3.0-or-later
"""Distinguish Boolean joins of tagged wires from ambiguous ownership loss."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin.physical import Anchor, LAYERS, Physical, pya


class MergedWires(unittest.TestCase):
    left = pya.Box(-15000, -4000, -4000, 4000)
    right = pya.Box(4000, -4000, 15000, 4000)
    bridge = pya.Box(-5000, -2000, 5000, 2000)
    a = Anchor("A", "M1", left.p1, "wire")
    b = Anchor("B", "M1", right.p1, "wire")
    label = Anchor("A", "M1", pya.Point(-12000, 0), "label.A")

    def state(self, anchors, *boxes):
        layout = pya.Layout()
        layout.dbu = 0.001
        top = layout.create_cell("TOP")
        region = pya.Region()
        for box in boxes:
            region.insert(box)
        top.shapes(layout.layer(*LAYERS["M1"])).insert(region.merged())
        return Physical(top, anchors)

    def test_merge_with_and_without_a_surviving_label(self):
        for old in ([self.a, self.b], [self.b, self.a], [self.label, self.b],
                    [self.a, self.label, self.b]):
            keep = [a for a in old if a == self.label]
            previous = self.state(old, self.left, self.right)
            current = self.state(keep, self.left, self.right, self.bridge)
            for drc in (False, True):
                with self.subTest(old=old, drc=drc):
                    faults = current.violations_since(previous, drc)
                    self.assertEqual(faults[0].rule, "SHORT", faults)
                    self.assertEqual(faults[0].nets, ("A", "B"))
                    self.assertEqual(faults[0].layer, "M1")
                    site = faults[0].box.center()
                    self.assertLessEqual(abs(abs(site.x) - 4000), 1)
                    self.assertLessEqual(abs(site.y), 2000)
                    self.assertTrue(any(v.rule == "UNKNOWN" for v in faults))
                    self.assertEqual(current.report(drc), [])
                    self.assertEqual(previous.report(drc), [])

    def test_unknown_without_two_retained_known_sides(self):
        for name, old, boxes in (
                ("bare", [self.a], [self.left, self.right, self.bridge]),
                ("same net", [self.a, self.b._replace(net="A")], [self.left, self.right, self.bridge]),
                ("previous short", [self.a, self.b, self.a._replace(net="C")],
                 [self.left, self.right, self.bridge]),
                ("cut", [self.a, self.b], [self.left, self.bridge]),
                ("blind loss", [self.a, self.b], [self.left, self.right]),
                ("separate extensions", [self.a, self.b],
                 [self.left, self.right, self.bridge.moved(-15000, 0), self.bridge.moved(15000, 0)])):
            with self.subTest(name=name):
                previous = self.state(old, self.left, self.right)
                current = self.state([], *boxes)
                faults = current.violations_since(previous, False)
                self.assertEqual(faults[0].rule, "UNKNOWN", faults)
                self.assertNotIn("SHORT", {v.rule for v in faults})

    def test_missing_evidence_does_not_create_a_group(self):
        previous = self.state([self.a, self.b], self.left, self.right)
        del previous._groups["B"]
        current = self.state([], self.left, self.right, self.bridge)
        self.assertEqual(current.violations_since(previous, False)[0].rule, "UNKNOWN")
        self.assertNotIn("B", previous._groups)

    def test_two_disjoint_joins_have_independent_names(self):
        lower = [self.left, self.right]
        upper = [b.moved(0, 24000) for b in lower]
        old = [self.a, self.b, Anchor("C", "M1", upper[0].p1, "wire"),
               Anchor("D", "M1", upper[1].p1, "wire")]
        previous = self.state(old, *lower, *upper)
        current = self.state([], *lower, *upper, self.bridge, self.bridge.moved(0, 24000))
        fault = current.violations_since(previous, False)[0]
        self.assertEqual(fault.rule, "SHORT")
        self.assertEqual(fault.nets, ("A", "B") if fault.box.center().y < 12000 else ("C", "D"))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MergedWires)
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        raise RuntimeError("Boolean wire diagnostic failed")
