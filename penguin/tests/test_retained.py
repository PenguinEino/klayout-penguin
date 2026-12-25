# SPDX-License-Identifier: GPL-3.0-or-later
"""Ownership controls for edits that preserve merged routing geometry."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin.physical import Anchor, LAYERS, Physical, pya


def label(net, x):
    return Anchor(net, "M1", pya.Point(x, 0), "label." + net)


class RetainedMetal(unittest.TestCase):
    def setUp(self):
        self.layout = pya.Layout()
        self.layout.dbu = 0.001
        self.top = self.layout.create_cell("TOP")
        self.metal = self.top.shapes(self.layout.layer(*LAYERS["M1"]))
        self.left = pya.Box(-1000, -14000, 1000, 1000)
        self.right = self.left.moved(12800, 0)
        self.initial = [label("REF", 0), label("OUT", 12800)]
        self.swapped = [label("OUT", 0), label("REF", 12800)]

    def assert_transfer(self, old, new):
        fault, = new.violations_since(old, drc=False)
        self.assertEqual(fault.rule, "UNKNOWN")
        self.assertEqual(fault.layer, "M1")
        self.assertEqual(fault.nets, ("OUT", "REF"))
        self.assertTrue(fault.blocking)

    def test_initial_assignment_and_relabel(self):
        self.metal.insert(self.left)
        self.metal.insert(self.right)
        empty = Physical(self.top, [])
        old = Physical(self.top, self.initial)
        self.assertEqual(old.violations_since(empty), [])
        moved = Physical(self.top, [label("REF", 500), self.initial[1]])
        self.assertEqual(moved.violations_since(old), [])
        self.assert_transfer(old, Physical(self.top, self.swapped))

    def test_coincident_wire_left_behind(self):
        left = self.metal.insert(self.left)
        right = self.metal.insert(self.right)
        extra = self.metal.insert(self.left)
        old = Physical(self.top, self.initial)
        left.transform(pya.Trans(12800, 0))
        right.transform(pya.Trans(-12800, 0))
        self.assertTrue(old.matches(self.top, self.initial))
        self.assertFalse(old.matches(self.top, self.initial, identities=True))
        self.assert_transfer(old, Physical(self.top, self.swapped))
        extra.transform(pya.Trans(12800, 0))
        self.assertEqual(Physical(self.top, self.swapped).violations_since(old), [])

    def test_mirrored_child_in_detached_layout(self):
        def populate(top):
            layout = top.layout()
            child = layout.create_cell("WIRE")
            child.shapes(layout.layer(*LAYERS["M1"])).insert(self.left)
            top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(0, True, 0, 0),
                                         pya.Vector(12800, 0), pya.Vector(0, 0), 2, 1))

        populate(self.top)
        old = Physical(self.top, self.initial)
        clone = pya.Layout()
        clone.dbu = self.layout.dbu
        clone.create_cell("OTHER")
        trial = clone.create_cell("TOP")
        populate(trial)
        self.assert_transfer(old, Physical(trial, self.swapped))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RetainedMetal)
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        raise RuntimeError("Retained metal tests failed")
