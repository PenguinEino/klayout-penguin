# SPDX-License-Identifier: GPL-3.0-or-later
"""TR-1um well classes and boundaries. All test geometry is synthetic."""
import unittest

from penguin.tr1um import TR1UM

from penguin.physical import Physical, LAYERS, pya


B, P = pya.Box, pya.Point


def physical(shapes):
    layout = pya.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("WELLS")
    for layer, shape in shapes:
        spec = TR1UM.labels[layer] if isinstance(shape, pya.Text) else LAYERS[layer]
        top.shapes(layout.layer(*spec)).insert(shape)
    return Physical(top, [])


def resistor(x, y):
    # A trimmed active region with four 0.5 µm² corners.
    return pya.Polygon([P(x + dx, y + dy) for dx, dy in (
        (0, 1000), (0, 7000), (1000, 8000), (19000, 8000),
        (20000, 7000), (20000, 1000), (19000, 0), (1000, 0))])


# No contacts, guard ring or plate.
BARE = {"R": ["GC.R1", "EXT.RR"], "C": ["AC.R1", "ERCSIO16"], "M": []}


def device(kind, x):
    if kind == "R":
        return [("AR", resistor(x, 30000))]
    if kind == "C":
        return [("AC", B(x, 25000, x + 30000, 55000))]
    return []


def wells(a, b, gap):
    shapes = [("WN", B(-80000, 0, 0, 80000)), ("WN", B(gap, 0, gap + 80000, 80000))]
    return physical(shapes + device(a, -50000) + device(b, gap + 30000))


class WellRules(unittest.TestCase):
    def test_pair_boundaries(self):
        for a, b, rule, minimum in (("R", "M", "WN.S2", 9500), ("C", "M", "WN.S3", 12000),
                                    ("R", "C", "WN.S4", 9500), ("R", "R", "WN.S5", 8000),
                                    ("C", "C", "WN.S6", 12000), ("M", "M", "WN.S7", 12000)):
            for delta in (-50, 0, 50):
                with self.subTest(rule=rule, delta=delta):
                    state = wells(a, b, minimum + delta)
                    faults = state.report(True)
                    # The deck reports these bare masks as incomplete devices.
                    expected = [rule] if delta < 0 else []
                    self.assertCountEqual([v.rule for v in faults], expected + BARE[a] + BARE[b])
                    # Both drag directions must offer the same target for
                    # the opposing well, including R/C and C/R.
                    gap = minimum + delta
                    for moving, point in ((B(-80000, 0, 0, 80000), P(gap + 1, 40000)),
                                          (B(gap, 0, gap + 80000, 80000), P(-1, 40000))):
                        limits = state.process.partial_limits("WN", pya.Polygon(moving))
                        targets = [(code, distance) for code, distance, mask in limits
                                   if code.startswith("WN.S") and any(p.inside(point) for p in mask.each())]
                        self.assertEqual(targets, [(rule, minimum)])

    def test_universal_minimum_is_not_ordinary_clearance(self):
        for gap, expected in ((3950, {"WN.S1", "WN.S7"}), (4000, {"WN.S7"}),
                              (11950, {"WN.S7"}), (12000, set()), (12050, set())):
            self.assertEqual({v.rule for v in wells("M", "M", gap).report(True)}, expected)

    def test_enclosure_boundaries(self):
        for code, role, minimum in (("AN.WN", "M", 5000), ("AP.WN", "M", 7000),
                                    ("AR.WR", "R", 10000), ("AC.WC", "C", 8000),
                                    ("AN.WR", "R", 10000), ("AN.WC", "C", 3000)):
            for delta in (-50, 0, 50):
                with self.subTest(rule=code, delta=delta):
                    x = minimum + delta
                    layer = code[:2]
                    if layer in ("AR", "AC"):
                        contents = device(role, x)
                    else:
                        contents = device(role, 30000) + [(layer, B(x, 15000, x + 4000, 19000))]
                    state = physical([("WN", B(0, 0, 80000, 80000))] + contents)
                    faults = state.report(True)
                    # The two diagonal trims next to a deficient straight
                    # resistor edge contribute additional markers.
                    count = 3 if layer == "AR" else 1
                    expected = [code] * count if delta < 0 else []
                    self.assertCountEqual([v.rule for v in faults], expected + BARE[role])
                    faults = [v for v in faults if v.rule == code]
                    if faults:
                        self.assertTrue(all("enclosure" in v.message for v in faults))
                        self.assertIn(x, [v.box.width() for v in faults])

    def test_partial_overlap_does_not_classify_a_well(self):
        for role in ("R", "C"):
            state = physical([("WN", B(0, 0, 80000, 80000)), ("WN", B(-91000, 0, -11000, 80000))]
                             + device(role, -1000))
            self.assertIn("WN.S7", {v.rule for v in state.report(True)})

    def test_device_role_follows_the_rules(self):
        """A well may change what stands in it. Only the rules decide."""
        for layer in ("AR", "AC", "AN", "AP"):
            contents = [(layer, B(10000, 10000, 40000, 40000))]
            old = physical([("WN", B(0, 0, 80000, 80000))] + contents)
            new = physical([("WN", B(45000, 0, 80000, 80000))] + contents)
            for before, after in ((old, new), (new, old)):
                self.assertEqual(after.violations_since(before, drc=False), [])

    def test_guard_and_cut_classification(self):
        for role, layer in (("R", "GC"), ("C", "GC"), ("C", "GR"), ("C", "CO")):
            with self.subTest(role=role, layer=layer):
                contents = device(role, 30000) + [(layer, B(1000, 30000, 3000, 32000))]
                old = physical([("WN", B(0, 0, 80000, 80000))] + contents)
                new = physical([("WN", B(5000, 0, 80000, 80000))] + contents)
                self.assertEqual(new.violations_since(old, drc=False), [])
                # A resize of the opposite edge preserves every role.
                legal = physical([("WN", B(0, 0, 85000, 80000))] + contents)
                self.assertEqual(legal.violations_since(old), [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WellRules)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Well rules failed")
