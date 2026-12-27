# SPDX-License-Identifier: GPL-3.0-or-later
"""Exact TR-1um gate and bottom-contact checks across routing transactions."""
from pathlib import Path
import random
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin import tech, tr1um
from penguin.physical import Physical, pya
from penguin.tr1um import LAYERS

B, R = pya.Box, pya.Region
INPUTS = ("CO", "GC", "AN", "AP", "WN", "ESD", "GR", "AR", "AC")


class GateReuse(unittest.TestCase):
    def setUp(self):
        self.layout = pya.Layout()
        self.layout.dbu = 0.001
        self.top = self.layout.create_cell("MOS")
        for name, box in (("GC", B(0, 0, 3000, 4000)), ("AN", B(3200, 0, 7500, 4000)),
                          ("V1", B(12000, 0, 14000, 2000)), ("CO", B(25000, 0, 26000, 1000))):
            self.shapes(name).insert(box)

    def shapes(self, layer):
        return self.top.shapes(self.layout.layer(*LAYERS[layer]))

    def test_classification_keeps_each_rules_inputs(self):
        """Sharing the split must still register all the masks with each rule, including on a hit."""
        for layer, box in (("AP", B(-2000, 2500, 5000, 4000)), ("AP", B(8000, 0, 11000, 5000)),
                           ("AN", B(-1000, 0, 3000, 1500)), ("WN", B(-3000, 2000, 10000, 6000)),
                           ("ESD", B(2000, 0, 8000, 8000)), ("CO", B(-900, 3000, -300, 3600))):
            self.shapes(layer).insert(box)
        state = Physical(self.top, [])
        layers, known = state.layers, {}
        regions = tech.Reads(layers, known, set())
        diff = tr1um._Diffusions(regions)
        for layer in ("AN", "AP"):
            gated, other = diff.split(layer)
            self.assertTrue((gated ^ layers[layer].interacting(layers["GC"])).is_empty())
            self.assertTrue((other ^ layers[layer].not_interacting(layers["GC"])).is_empty())
        diff.ordinary()  # No rule is collecting reads yet.
        rules = state.process
        for rule in (rules._gate_clearance, rules._special_contacts, rules._mos_contacts, rules._mos_tapeout):
            list(rule(regions, diff))
            self.assertLessEqual({"AN", "AP", "GC", "WN", "ESD"}, known[rule.__name__][0])

    def compare(self, before, hit):
        current = Physical(self.top, [])
        rules = current.process
        with patch.object(rules, "_gate_clearance", wraps=rules._gate_clearance) as gate, \
                patch.object(rules, "_contact_rules", wraps=rules._contact_rules) as cuts:
            current.new_issues(before, True)
            self.assertEqual((gate.call_count, cuts.call_count), (0, 0) if hit else (1, 1))
        # A separate region mapping forces the same uncached path as cursor previews.
        direct = list(rules.drc(dict(current.layers), current.rules))
        self.assertEqual(list(rules.drc(current.layers, current.rules)), direct)
        self.assertEqual(current.report(True), Physical(self.top, []).report(True))
        return current

    def test_reuse_keeps_order_and_owns_marker_boxes(self):
        before = Physical(self.top, [])
        markers = before.report(True)
        codes = [v.rule for v in markers]
        self.assertLess(codes.index("GA.AN"), codes.index("V1.W1"))
        self.assertLess(codes.index("V1.W1"), codes.index("CO.Z1"))
        for v in markers:
            if v.rule in ("GA.AN", "CO.Z1"):
                v.box.move(100000, 0)
        self.shapes("M1").insert(B(-10000, -10000, -9000, -8000))
        current = self.compare(before, True)
        self.assertIn("M1.W1", {v.rule for v in current.report(True)})
        for layer in ("M2", "V1", "PO", "PTECT"):
            self.shapes(layer).insert(B(-10000, -10000, -9000, -8000))
            current = self.compare(current, True)

    def test_each_input_even_with_same_count_and_bounds(self):
        box, hole = B(40000, 0, 50000, 8000), B(42000, 2000, 48000, 6000)
        for layer in INPUTS:
            with self.subTest(layer=layer):
                shapes = self.shapes(layer)
                original = shapes.insert(box)
                before = Physical(self.top, [])
                before.report(True)
                original.delete()
                shapes.insert(R(box) - R(hole))
                changed = self.compare(before, False)
                self.assertEqual(before.layers[layer].count(), changed.layers[layer].count())
                self.assertEqual(before.layers[layer].bbox(), changed.layers[layer].bbox())

    def test_marker_order_is_the_same_in_every_extraction(self):
        # One resistor has many neighbours, so their order is KLayout's choice.
        self.shapes("AR").insert(B(0, 50000, 200000, 60000))
        for i in range(24):
            self.shapes("AN").insert(B(i * 8000, 63000 - i * 50, i * 8000 + 5000, 70000))
        states = [Physical(self.top, []) for _ in range(8)]
        first = states[0].report(True)
        self.assertEqual(sum(v.rule == "AR.AN" for v in first), 24)
        for state in states[1:]:
            self.assertEqual(state.report(True), first)
        # An unchanged fault is not new, and a separate legal shape adds none.
        self.shapes("M1").insert(B(-20000, 0, -15000, 5000))
        self.assertFalse(Physical(self.top, []).new_issues(states[0], True))

    def test_resistor_and_capacitor_bottom_conductors(self):
        for layer in ("AR", "AC"):
            before = Physical(self.top, [])
            pad = self.shapes(layer).insert(B(20000, -4000, 31000, 5000))
            after = self.compare(before, False)
            self.assertNotIn("CO.Z1", {v.rule for v in after.report(True)})
            pad.delete()
            restored = self.compare(after, False)
            self.assertIn("CO.Z1", {v.rule for v in restored.report(True)})

    def test_seeded_edits_match_fresh_extraction(self):
        rng = random.Random(937)
        previous = Physical(self.top, [])
        for i in range(96):
            layer = rng.choice(INPUTS if i % 2 else ("M1", "M2", "V1", "PO", "PTECT"))
            x, y = (rng.randrange(-10, 60) * 500 for _ in range(2))
            w, h = (rng.randrange(1, 14) * 500 for _ in range(2))
            shapes = self.shapes(layer)
            if i % 5 == 0:
                shapes.clear()
            shapes.insert(B(x, y, x + w, y + h))
            same = (pya.Region(shapes) ^ previous.layers[layer]).is_empty()
            with self.subTest(i=i, layer=layer):
                previous = self.compare(previous, layer not in INPUTS or same)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GateReuse)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Gate cache parity failed")
