# SPDX-License-Identifier: GPL-3.0-or-later
"""#294 The free corner of the stock Box cannot enter the area of another net.

Every place gets an ordinary click in the default mode. The finished box is
compared by its coordinates with a search over the whole grid.
"""
# penguin: default mode
from math import ceil, sqrt
from pathlib import Path
import random
import statistics
import sys
import time
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import test_path_keepout as base
from test_path_keepout import B, R, editor, gui, hooks, panel, qt

SPACE = {"M1": 1400, "M2": 2000}
SHAPES = {
    "box": [B(-2000, -2000, 3000, 2000)],
    "two": [B(-6000, 1000, -3000, 6000), B(1000, -5000, 5000, -1000)],
    "bar": [B(-9000, 0, 9000, 3000)],
    "slope": [pya.Polygon([pya.Point(-3000, -3000), pya.Point(-3000, 0), pya.Point(1000, 4000), pya.Point(4000, 4000),
                           pya.Point(4000, 1000), pya.Point(0, -3000)])],
}


class BoxKeepout(base.PathKeepout):
    def box(self, start, x, y):
        self.mode("box")
        self.mouse(*start)
        begun = time.process_time()
        self.mouse(x, y, click=False)
        spent = time.process_time() - begun
        self.assertFalse(self.red() or hooks.faults, panel.status.text)
        self.mouse(x, y)
        gui.settle()
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        new = [s for s in self.top.shapes(self.index).each() if s.is_box() and s.bbox() not in self.before]
        return (new[0].bbox() if new else None), spent

    def test_hit_rate(self):
        """The corner stays, or stops at the closest legal place."""
        rng, times, exact, legal, count, bad = random.Random(294), [], 0, 0, 0, []
        for layer in ("M1", "M2"):
            for name, shapes in SHAPES.items():
                self.start(layer, shapes)
                self.before = [s.bbox() for s in self.top.shapes(self.index).each()]
                metal = R([pya.Polygon(s) if isinstance(s, pya.Box) else s for s in shapes])
                peers = [p.bbox() for p in metal.each()] if name != "slope" else None
                for _ in range(12):
                    x, y = rng.uniform(-9, 10), rng.choice((-1, 1)) * rng.uniform(3.2, 9)
                    start = -17, 0
                    count += 1
                    with self.subTest(layer=layer, shape=name, x=round(x, 2), y=round(y, 2)):
                        found, spent = self.box(start, x, y)
                        times.append(spent * 1000)
                        faults = [f for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"]
                        self.assertFalse(faults)
                        legal += 1
                        if peers is not None:
                            best = self.closest(peers, SPACE[layer], x, y)
                            corner = self.corner(found)
                            off = max(abs(corner.x - best.x), abs(corner.y - best.y)) if corner else None
                            exact += off is not None and off <= 100
                            if off is None or off > 100:
                                bad.append((layer, name, round(x, 2), round(y, 2), str(corner), str(best)))
                        self.undo()
                        continue
                    self.key(qt.Key_Escape)
        print(f"RATE box: legal {legal}/{count}, at the closest place {exact}/{count * 3 // 4}, "
              f"hover CPU p50 {statistics.median(times):.0f} ms, p95 {sorted(times)[len(times) * 95 // 100]:.0f} ms")
        print("OFF", bad)

    FIXED = pya.Point(-17000, 0)

    def corner(self, box):
        if box is None:
            return None
        return pya.Point(box.right if box.left == self.FIXED.x else box.left,
                         box.top if box.bottom == self.FIXED.y else box.bottom)

    def closest(self, boxes, space, x, y, step=50):
        """Over every height, the widest box with the spacing to all obstacles."""
        target, best = pya.Point(round(x * 1000), round(y * 1000)), None
        up = 1 if target.y > 0 else -1
        for high in range(step, abs(target.y) + step, step):
            right = target.x
            for b in boxes:
                low, top = (b.bottom, b.top) if up > 0 else (-b.top, -b.bottom)
                away = max(low - high, 0, -top)
                if away < space:
                    right = min(right, b.left - ceil(sqrt(space ** 2 - away ** 2)))
            q = pya.Point(right, up * high)
            if best is None or q.sq_distance(target) < best.sq_distance(target):
                best = q
        return best

    def test_nand_of_the_owner(self):
        """Boxes from a terminal, into every direction around the others."""
        self.row()
        self.before = list(self.ROW.values())
        other = R(self.ROW["Y"]).sized(1399)
        for x, y in ((-1, 34), (2, 34), (6, 34), (6, 22), (-1, 30.5), (2, 22)):
            with self.subTest(x=x, y=y):
                found, _ = self.box((-3, 28), x, y)
                self.assertIsNotNone(found)
                self.assertTrue((R(found) & other).is_empty(), str(found))
                self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"])
                self.undo()
        # A flat box is no metal yet, but it does not run into the other net either.
        for x, y in ((2, 28), (2, 28.05), (5, 27.95), (12, 28.5)):
            with self.subTest(x=x, y=y):
                self.mode("box")
                self.mouse(-3, 28)
                self.mouse(x, y, click=False)
                self.assertNotIn("SHORT", [f.rule for f in hooks.faults], panel.status.text)
                self.key(qt.Key_Escape)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(["test_hit_rate", "test_nand_of_the_owner"], BoxKeepout)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Box keepout failed")
