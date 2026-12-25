# SPDX-License-Identifier: GPL-3.0-or-later
"""#294 The free vertex of the stock Polygon cannot enter the area of another net.

The place of every click is compared with a search over a grid of 0.25 µm.
"""
# penguin: default mode
from pathlib import Path
from math import floor
import random
import statistics
import sys
import time
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import test_path_keepout as base
from test_box_keepout import SHAPES, SPACE
from penguin import landmarks
from test_path_keepout import B, R, editor, gui, hooks, panel, qt

P = pya.Point


def grown(shapes, space):
    region = R([pya.Polygon(s) if isinstance(s, pya.Box) else s for s in shapes])
    circle = pya.Polygon.ellipse(pya.Box(-space, -space, space, space), 128)
    return region.minkowski_sum(circle).merged().sized(-3)


class PolygonKeepout(base.PathKeepout):
    def click(self, x, y):
        """The vertex of an ordinary click after its preview."""
        begun = time.process_time()
        self.mouse(x, y, click=False)
        spent = time.process_time() - begun
        self.mouse(x, y)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertNotIn("Rejected", panel.status.text)
        return hooks.area.points[-1], spent * 1000

    def closest(self, area, start, x, y):
        """The distance from the pointer to the closest place that an edge from the start can reach."""
        target = P(round(x * 1000), round(y * 1000))
        edges = pya.Edges([pya.Edge(start, P(i, j)) for i in range(-24000, 18001, 250) for j in range(-17000, 17001, 250)
                           if P(i, j) != start and P(i, j).distance(target) < 12000])
        edges.merged_semantics = False
        clear = edges.outside(area)
        ends = [q for e in clear.each() for q in (e.p1, e.p2) if q != start]
        return min((q.distance(target) for q in ends), default=None)

    def test_hit_rate(self):
        rng, times, legal, close, count, off = random.Random(2940), [], 0, 0, 0, []
        for layer in ("M1", "M2"):
            for name, shapes in SHAPES.items():
                self.start(layer, shapes)
                area = grown(shapes, SPACE[layer])
                for first in (True, False):
                    for _ in range(8):
                        x, y = rng.uniform(-9, 10), rng.uniform(-8, 9)
                        count += 1
                        with self.subTest(layer=layer, shape=name, first=first, x=round(x, 2), y=round(y, 2)):
                            self.mode("polygon")
                            self.mouse(-17, 0)
                            if not first:
                                self.mouse(-15, 7)
                            start = hooks.area.points[-1]
                            end, spent = self.click(x, y)
                            times.append(spent)
                            self.assertTrue(pya.Edges([pya.Edge(start, end)]).outside(area).count(), (start, end))
                            legal += 1
                            best = self.closest(area, start, x, y)
                            far = end.distance(P(round(x * 1000), round(y * 1000)))
                            # No way around is searched. An edge that would cross stops in front of the obstacle.
                            straight = pya.Edges([pya.Edge(start, P(round(x * 1000), round(y * 1000)))]) & area
                            hits = [q for e in straight.each() for q in (e.p1, e.p2)]
                            front = min(hits, key=lambda q: q.distance(start), default=None)
                            if (best is not None and far <= best + 200
                                    or front is not None and end.distance(front) <= 300):
                                close += 1
                            else:
                                off.append((layer, name, first, round(x, 2), round(y, 2), str(end), far, best))
                        self.key(qt.Key_Escape)
        print(f"RATE polygon: legal {legal}/{count}, at the closest place or in front {close}/{count}, "
              f"hover CPU p50 {statistics.median(times):.0f} ms, p95 {sorted(times)[len(times) * 95 // 100]:.0f} ms")
        print("OFF", off)
        self.assertGreaterEqual(close, 0.95 * count)

    def straight(self, area, points, x, y):
        """Distances along the only edge from the last click: (its end for this pointer, the furthest clear place)."""
        before, back = points[-2:]
        d, px = P(round(x * 1000), round(y * 1000)) - back, landmarks.pixel_size(self.ed) * 1000
        ways = [pya.Vector(d.x, 0), pya.Vector(0, d.y)]  # The closer one first. It is no way back over the edge before.
        ways.sort(key=pya.Vector.length, reverse=True)
        if ways[0].sprod(back - before) < 0 and not ways[0].vprod(back - before):
            ways = ways[1:] if ways[1].length() > 8 * px else [pya.Vector()]
        found = []
        for way in ways[:1 if len(ways) < 2 or ways[0].length() - ways[1].length() > 4 * px else 2]:
            if way.sprod(back - before) < 0 and not way.vprod(back - before):
                continue
            n = floor(way.length() / 50)
            clear = next((k for k in range(1, n + 1) if not pya.Edges([pya.Edge(back, back + way * (k / n))]).outside(area).count()
                          or (pya.Edges([pya.Edge(back, back + way * (k / n))]) & area).count()), n + 1) - 1
            found.append((back + way, back + way * (clear / n) if n else back))
        return found

    def test_orthogonal(self):
        """The setting of the owner. One straight edge leaves the last click, and all edges stay clear."""
        rng, legal, count, times, close, bends, off = random.Random(2941), 0, 0, [], 0, 0, []
        for layer in ("M1", "M2"):
            for name, shapes in SHAPES.items():
                self.start(layer, shapes, angle="ortho")
                self.view.set_config("edit-grid", "0.05")
                area = grown(shapes, SPACE[layer])
                pull = 8000 * landmarks.pixel_size(self.ed) + 50
                for _ in range(12):
                    places = [(rng.uniform(-9, 10), rng.uniform(-8, 9)) for _ in range(3)]
                    count += 1
                    with self.subTest(layer=layer, shape=name, places=[(round(x, 2), round(y, 2)) for x, y in places]):
                        self.mode("polygon")
                        self.mouse(-17, 0)
                        for x, y in places:
                            before = [p for i, p in enumerate(hooks.area.points) if not i or p != hooks.area.points[i - 1]]
                            end, spent = self.click(x, y)
                            times.append(spent)
                            if len(before) > 1:
                                bends += 1
                                found = self.straight(area, before, x, y)
                                # A border or line beside the pointer pulls. Nothing goes past the first obstacle.
                                if any(end.distance(front) <= 300 or front == aim and end.distance(aim) <= pull for aim, front in found):
                                    close += 1
                                else:
                                    off.append((layer, name, round(x, 2), round(y, 2), [str(p) for p in before],
                                                str(end), [(str(a), str(b)) for a, b in found]))
                            points = hooks.area.points
                            edges = [pya.Edge(a, b) for a, b in zip(points, points[1:]) if a != b]
                            self.assertTrue(all(not e.dx() or not e.dy() for e in edges), [str(p) for p in points])
                            clear = pya.Edges(edges).outside(area).count()
                            self.assertEqual(clear, pya.Edges(edges).merged().count(), [str(p) for p in points])
                        legal += 1
                    self.key(qt.Key_Escape)
        print(f"RATE polygon ortho: three clicks in a row legal {legal}/{count}, "
              f"at the closest place or in front {close}/{bends}, hover CPU p95 {sorted(times)[len(times) * 95 // 100]:.0f} ms")
        print("OFF", off)
        self.assertGreaterEqual(close, 0.95 * bends)

    def test_around_a_terminal(self):
        """An outline whose corners are aimed into the other net. The finished metal is legal."""
        for angle in ("any", "ortho", "diagonal"):
            with self.subTest(angle=angle):
                self.row()
                self.view.set_config("edit-connect-angle-mode", angle)
                self.view.set_config("edit-grid", "0.05")  # As every design on TR-1um has it (#338).
                other = R(self.ROW["Y"]).sized(1399)
                self.mode("polygon")
                self.mouse(-3, 28)
                for x, y in ((2, 28), (None, 33), (-3, None)):
                    # Level with the last vertex, so that the outline closes with right angles.
                    last = hooks.area.points[-1]
                    end, _ = self.click(last.x / 1000 if x is None else x, last.y / 1000 if y is None else y)
                    self.assertFalse(any(p.inside(end) for p in other.each()), str(end))
                self.key(qt.Key_Return)
                gui.settle()
                self.assertFalse(self.ed.guard.vetoed, (panel.status.text, [str(p) for p in hooks.area.points]))
                new = [s.polygon for s in self.wires()]
                self.assertEqual(len(new), 1, panel.status.text)
                self.assertTrue((R(new[0]) & other).is_empty(), str(new[0]))
                self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(["test_hit_rate", "test_orthogonal", "test_around_a_terminal"], PolygonKeepout)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Polygon keepout failed")
