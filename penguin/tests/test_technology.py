# SPDX-License-Identifier: GPL-3.0-or-later
"""A non-TR process with unrelated names and topology, for portability checks."""
from dataclasses import replace
import unittest

from penguin.tech import Technology, pya
from penguin.physical import Physical, Anchor
from penguin.router import route

TEST = Technology(
    name="wiring-test", grid_um=.01, routing=("lower", "upper"),
    layers={"lower": (78, 7), "cut": (43, 1), "upper": (101, 4)},
    labels={"lower": (78, 9), "upper": (101, 3)},
    connections=(("lower", "cut"), ("cut", "upper")),
    landings={"Via": (("lower", .32), ("cut", .11), ("upper", .36))},
    widths_spaces={"lower": (.24, .18), "cut": (.22, .2), "upper": (.44, .3)},
)


class TechnologyTests(unittest.TestCase):
    def test_different_stack_and_dimensions(self):
        pt, box = pya.Point, pya.Box
        layout = pya.Layout()
        layout.dbu = .002
        top = layout.create_cell("test")
        for name in TEST.layers:
            top.shapes(layout.layer(*TEST.layers[name])).insert(box(-250, -250, 250, 250))
        top.shapes(layout.layer(13, 0)).insert(box(-5000, -5000, 5000, 5000))
        x = Physical(top, [Anchor("rail", "lower", pt(0, 0))], tech=TEST)
        self.assertEqual(x.grid, 5)
        self.assertEqual(x.probe("upper", pt(0, 0)), {"rail"})
        self.assertEqual(x.via(pt(0, 0))["cut"].bbox().width(), 110)
        self.assertEqual(x.report(True), [])
        self.assertEqual(x.check("signal", {"lower": pya.Region(box(340, 0, 600, 120))}), [])
        self.assertIn("lower.S", {v.rule for v in x.check("signal", {"lower": pya.Region(box(335, 0, 600, 120))})})
        self.assertTrue(x.check("signal", x.via(pt(0, 0)), drc=False)[0].blocking)
        self.assertGreater(len(route(x, "signal", "lower", pt(-1200, 0), pt(1200, 0), 120)), 2)

    def test_invalid_process(self):
        with self.assertRaises(ValueError):
            replace(TEST, routing=("M1",))
        with self.assertRaises(ValueError):
            replace(TEST, labels={"upper": (43, 1)})
        with self.assertRaises(ValueError):
            TEST.grid(.003)
        with self.assertRaises(TypeError):
            TEST.layers["upper"] = (8, 7)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TechnologyTests)
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        raise RuntimeError("Technology tests failed")
