# SPDX-License-Identifier: GPL-3.0-or-later
"""#185 The shortcuts for a fast motion give the same results as the plain way."""
from math import floor
import os
from pathlib import Path
import random
import tempfile
import time
import unittest

import pya
from penguin import convex_sum, path_keepout, schematic

B, P = pya.Box, pya.Point


class Shortcuts(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(185)

    def metal(self, count, size=60000):
        region, r = pya.Region(), self.rng.randrange
        for _ in range(count):
            x, y = r(0, size, 50), r(0, size, 50)
            if r(3):
                region.insert(B(x, y, x + r(1000, 9000, 50), y + r(1000, 9000, 50)))
            else:
                n = r(2000, 6000, 50)
                region.insert(pya.Path([P(x, y), P(x + n, y), P(x + 2 * n, y + n), P(x + 2 * n, y + 3 * n)], 1800).polygon())
        return region.merged()

    def test_sum(self):
        """The hulls of the pieces are the Minkowski sum, up to the rounding of slanted crossings."""
        for radius, pen in ((1400, (-900, -900, 900, 900)), (2000, (-1500, -1450, 1500, 1550)), (0, (-900, -900, 900, 900)),
                            (1200, (0, 0, 0, 0))):
            for _ in range(6):
                region = self.metal(12)
                whole = region.minkowski_sum(convex_sum.disc(radius)) if radius else region
                if any(pen):
                    whole = whole.minkowski_sum(B(*pen))
                with self.subTest(radius=radius, pen=pen):
                    other = whole.merged() ^ convex_sum.grown(region, radius, pen).merged()
                    self.assertTrue(other.sized(-1).is_empty(), other.area())

    def test_borders(self):
        """Growing the window finds the same places as a look at all borders."""
        zone = path_keepout.Zone(convex_sum.grown(self.metal(40), 1400).merged(), 50)
        for _ in range(300):
            p, reach = P(self.rng.randrange(-9000, 70000), self.rng.randrange(-9000, 70000)), self.rng.choice((300, 2600.7, 90000))
            spots = []
            for s in zone.borders.each_touching(B(p, p).enlarged(floor(reach))):
                x, y = path_keepout._foot(s.edge, p)
                spots.append(((x - p.x) ** 2 + (y - p.y) ** 2, x, y))
            self.assertEqual(zone._spots(p, reach, 12), sorted(spots)[:12])

    def test_changed_schematic(self):
        """A file that is saved again is read again, also with the same length and the old date."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.sch"
            path.write_text("one")
            project = dict(source=str(path), revision=schematic._hash(path))
            self.assertFalse(schematic.stale(project, schematic._known))
            time.sleep(2.1)
            reads, read = [], schematic._hash
            self.addCleanup(setattr, schematic, "_hash", read)
            schematic._hash = lambda p: reads.append(p) or read(p)
            for _ in range(5):
                self.assertFalse(schematic.stale(project, schematic._known))
            self.assertEqual(len(reads), 1)
            times = os.stat(path)
            path.write_text("two")
            os.utime(path, ns=(times.st_atime_ns, times.st_mtime_ns))
            self.assertTrue(schematic.stale(project, schematic._known))
            path.write_text("one")
            self.assertFalse(schematic.stale(project, schematic._known))
            other = Path(folder) / "b.sch"
            other.write_text("two")
            other.replace(path)
            self.assertTrue(schematic.stale(project, schematic._known))
            path.unlink()
            self.assertTrue(schematic.stale(project, schematic._known))


if __name__ == "__main__":
    if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Shortcuts)).wasSuccessful():
        raise RuntimeError("Shortcuts failed")
