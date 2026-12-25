# SPDX-License-Identifier: GPL-3.0-or-later
"""What the full check takes over from the last layout equals what a check without any memory finds.

Boxes on every mask, also where no real device would have them. Each step changes one or two masks.
"""
import random
import unittest

import pya
from penguin import tr1um
from penguin.physical import Physical

LAYERS = {k: v for k, v in tr1um.LAYERS.items()}
SIZES = {"SCRB": 400, "WN": 120, "PO": 100, "PTECT": 60, "ESD": 60, "M1": 90, "M2": 90}


class Reuse(unittest.TestCase):
    def setUp(self):
        self.layout = pya.Layout()
        self.layout.dbu = .001
        self.top = self.layout.create_cell("TOP")

    def shapes(self, layer):
        return self.top.shapes(self.layout.layer(*LAYERS[layer]))

    def box(self, rng, layer):
        size = lambda: rng.choice((1, 1.4, 1.8, 3, 10, SIZES.get(layer, 12))) * 1000 + rng.choice((0, 0, 0, 50, 7))
        x, y = (rng.randrange(0, 160) * 1000 for _ in range(2))
        return pya.Box(x, y, x + size(), y + size())

    def ring(self):
        """A closed scribe ring makes the deck clip at the die."""
        outer = pya.Region(pya.Box(-20000, -20000, 220000, 220000))
        self.shapes("SCRB").insert(outer - pya.Region(pya.Box(5000, 5000, 190000, 190000)))

    def compare(self, state):
        fresh = Physical(self.top, [])
        self.assertEqual(state.report(True), fresh.report(True))
        return len(fresh.report(True))

    def check(self, seed):
        rng, found, taken = random.Random(seed), 0, 0
        names = sorted(LAYERS)
        for layer in names:
            for _ in range(0 if layer in ("SCRB", "PTECT") else 6):
                self.shapes(layer).insert(self.box(rng, layer))
        if seed % 2:
            self.ring()
        state = Physical(self.top, [])
        found += self.compare(state)
        for layer in names * 2:
            for name in {layer, rng.choice(names) if rng.random() < .3 else layer}:
                old = list(self.shapes(name).each())
                if old and rng.random() < .5:
                    rng.choice(old).delete()
                else:
                    self.shapes(name).insert(self.box(rng, name))
            previous, state = state, Physical(self.top, [])
            state.take_checks(previous)
            taken += len(state.process._parts)
            found += self.compare(state)
        self.assertGreater(found, 1000)
        self.assertGreater(taken, 100)


for seed in range(6):
    setattr(Reuse, f"test_{seed}", lambda self, seed=seed: self.check(seed))

result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Reuse))
if not result.wasSuccessful():
    raise RuntimeError("Reused findings differ")
