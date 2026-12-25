# SPDX-License-Identifier: GPL-3.0-or-later
"""What a mouse motion leaves out or takes from the motion before never changes the answer."""
import math
import os
from pathlib import Path
import random
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import pya
from penguin import budget, path_walk, snap_marks, stock_via, tech
from penguin.physical import Anchor, Physical
from penguin.tr1um import LAYERS

B, R = pya.Box, pya.Region
CELL = Path(os.environ["PDK_ROOT"]) / "TR-1um/STDLIB/LogicCells/gds/DFFS.gds"


def plain_drc(work, additions):
    """local_drc() without any reuse. The rules run in full on plain dictionaries."""
    before = work._drc_context(additions)
    after = {**before, **{k: (before[k] + v).merged() for k, v in additions.items()}}
    device = not additions.keys() <= work.rules.keys()

    def report(r):
        return [*work.process.drc(r, additions), *(work.process.device_drc(r) if device else ())]

    old = set(report(before))
    return [v for v in report(after) if v not in old]


def plain_nearest(mine, around):
    best, step = None, max(around.steps)
    for layer, edges, broad in mine:
        box = B()
        for e in edges:
            box += e.bbox()
        for other, space in around.spaces(layer):
            more = max(space, around.wide.get(layer, 0)) if other == layer else space
            for polygon in around.polygons(other, box.enlarged(more + step)):
                need = more if more > space and (broad or around.is_wide(layer, polygon)) else space
                found = None
                for b in snap_marks._near_edges(polygon, box.enlarged(4 * more)):
                    for a in edges:
                        for edge, points in ((b, (a.p1, a.p2)), (a, (b.p1, b.p2))):
                            for p in points:
                                x, y = snap_marks._foot(edge, p)
                                far = math.hypot(x - p.x, y - p.y)
                                if found is None or far < found[0]:
                                    q = pya.Point(round(x), round(y))
                                    found = far, *((p, q) if edge is b else (q, p)), (layer, other)
                if found and need - 1 < found[0] < need + step and (best is None or found[0] < best[0]):
                    if not around.covers(layer, found[1] + (found[2] - found[1]) * .5):
                        best = found
    return [(best[1], best[2], best[0], best[3])] if best else []


class MotionReuse(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(7)
        self.layout = pya.Layout()
        self.layout.read(str(CELL))
        self.top = self.layout.cell("DFFS")
        # Beside the cell: a resistor's well, a loose gate, one on a contact without metal, and a contact that metal ties to a diffusion.
        for layer, box in (("WN", B(-40000, 0, -24000, 16000)), ("AR", B(-36000, 4000, -28000, 12000)),
                           ("GC", B(-20000, 0, -19000, 8000)), ("GC", B(-16000, 0, -14700, 1300)),
                           ("CO", B(-15600, 400, -15100, 900)), ("GR", B(-20000, 12000, -18000, 20000)),
                           ("CO", B(-12000, 400, -11500, 900)), ("M1", B(-12400, 0, -11100, 22000)),
                           ("CO", B(-12000, 20600, -11500, 21100)), ("AN", B(-13000, 19600, -10500, 22100))):
            self.top.shapes(self.layout.layer(*LAYERS[layer])).insert(box)
        islands = sorted(Physical(self.top, []).layers["M1"].each(), key=lambda p: -p.area())[:6]
        self.work = Physical(self.top, [Anchor(f"N{i}", "M1", p.point_hull(0), f"port.N{i}") for i, p in enumerate(islands)])
        self.box = self.top.bbox().enlarged(4000)

    def point(self, grid=50):
        b = self.box
        return pya.Point(self.rng.randrange(b.left, b.right) // grid * grid, self.rng.randrange(b.bottom, b.top) // grid * grid)

    def wire(self, layer, at, reach=12000, grid=50):
        width = {"M1": 1400, "M2": 3000, "GC": 1000}.get(layer, 4000)
        way = pya.Vector(*self.rng.choice(((1, 0), (0, 1), (-1, 0), (0, -1))))
        return R(pya.Path([at, at + way * (self.rng.randrange(1000, reach) // grid * grid)], width).polygon())

    def test_dimensions_around_a_drawing(self):
        """Each drawing goes on for a few motions, so that its surroundings stay the same or change by one shape."""
        found = 0
        for i in range(60):
            layers = self.rng.choice((("M1",), ("M2",), ("GC",), ("WN",), ("AN",), ("CO",), ("M1", "V1", "M2")))
            at = self.point()
            for _ in range(4):
                at += pya.Vector(self.rng.randrange(-8, 9) * 50, self.rng.randrange(-8, 9) * 50)
                adds = {k: R(B(at, at).enlarged(350 if k in ("V1", "CO") else 850)) if len(layers) > 1 or k == "CO"
                        else self.wire(k, at) for k in layers}
                expected = plain_drc(self.work, adds)
                with self.subTest(i=i, layers=layers, at=str(at)):
                    self.assertEqual(self.work.local_drc(adds), expected)
                    self.assertEqual(next(self.work.new_faults(adds), None), next(iter(expected), None))
                found += len(expected)
        self.assertGreater(found, 100)

    def test_gates_without_the_whole_graph(self):
        process, quick, findings = self.work.process, 0, 0
        real = process._joined_gates
        aims = [pya.Point(*p) for p in ((-19500, 4000), (-15400, 700), (-11800, 700), (-19000, 16000), (-19500, 0))]
        for i in range(250):
            at = self.point() if i % 2 else self.rng.choice(aims) + pya.Vector(*(self.rng.randrange(-40, 41) * 50 for _ in "xy"))
            adds = {"GC": self.wire("GC", at)}
            if i % 5 == 0:
                adds["M1"] = self.wire("M1", at)
            short = real(self.work, adds)
            quick += short is not None
            answer = list(process.completion(self.work, adds))
            with patch.object(process, "_joined_gates", return_value=None):
                full = list(process.completion(self.work, adds))
            with self.subTest(i=i, at=str(at)):
                self.assertEqual(answer, full)
            findings += bool(short and full)
        self.assertGreater(quick, 60)
        self.assertGreater(findings, 40)

    def test_first_reason_against_a_via(self):
        ed = SimpleNamespace(mode="Full DRC", stops_drawing=True, parent=None, top=self.top, dbu=.001, base=self.work,
                             bodies=None, project=None)
        hooks, free = SimpleNamespace(ed=ed, work=self.work), 0
        nets = sorted({net for owners in self.work._owners.values() for net in owners})
        self.assertGreater(len(nets), 3)
        for i in range(400):
            at, net = self.point(), self.rng.choice((path_walk.LOOSE, self.rng.choice(nets)))
            adds = dict(stock_via._landing(self.work, "Via", at))
            if i % 2:
                adds["M1"] = (adds["M1"] + self.wire("M1", at)).merged()
            fits = stock_via._fits(hooks, net, adds)
            with self.subTest(i=i, at=str(at), net=net):
                self.assertEqual(fits, not stock_via._faults(hooks, net, adds))
            free += fits
        self.assertGreater(free, 20)

    def test_way_back_for_a_via(self):
        """Leaving out the places beside metal that surely fail finds the same place, on the wire and around its end."""
        ed = SimpleNamespace(mode="Full DRC", stops_drawing=True, snaps=False, parent=None, top=self.top, dbu=.001,
                             base=self.work, bodies=None, project=None)
        hooks = SimpleNamespace(ed=ed, work=self.work, layer="M1", via_back=None)
        checks, found = {True: 0, False: 0}, 0
        real, apart = stock_via._fits, stock_via._apart
        for i in range(120):
            a = self.point()
            way = pya.Vector(*self.rng.choice(((1, 0), (0, 1), (-1, 0), (0, -1))))
            path = pya.Path([a, a + way * self.rng.randrange(4000, 40000, 50)], self.rng.choice((1400, 1800, 3000)))
            places = []
            for skip in (True, False):
                hooks.via_back = None

                def counted(*args):
                    checks[skip] += 1
                    return real(*args)
                with patch.object(stock_via, "_fits", counted), patch.object(stock_via, "SEARCH_LIMIT", 60), \
                        patch.object(stock_via, "_apart", apart if skip else lambda *_: False):
                    q = [stock_via._back(hooks, "Via", path, (50, 50))]
                    q += [stock_via._search(hooks, "Via", path, (50, 50), 1500, budget.Budget(60), same_islands=same)
                          for same in ((True, False) if i % 4 == 0 else ())]
                places.append([p and (p.x, p.y) for p in q])
            with self.subTest(i=i, path=str(path)):
                self.assertEqual(*places)
            found += places[0][0] is not None
        print(f"{checks[True]} checks instead of {checks[False]}, {found} places")
        self.assertGreater(found, 20)
        self.assertLess(checks[True], checks[False])

    def test_closest_points(self):
        near, seen = snap_marks.around(self.work, (50, 50)), 0
        metal = [e for p in self.work.layers["M1"].each() for e in p.each_edge()]
        for i in range(600):
            e = self.rng.choice(metal)
            # Diagonally beside a corner, close to the minimum spacing.
            at = e.p1 + pya.Vector(*(self.rng.choice((-1, 1)) * self.rng.randrange(900, 1150, 5) for _ in "xy"))
            size = pya.Vector(*(self.rng.choice((-1, 1)) * 1400 for _ in "xy"))
            polygon = pya.Polygon(B(at, at + size))
            if i % 3 == 0:
                polygon = pya.Polygon([at, at + size, at + pya.Vector(size.x, 0)])
            mine = [("M1", list(polygon.each_edge()), False)]
            expected = plain_nearest(mine, near)
            with self.subTest(i=i, at=str(at)):
                self.assertEqual(snap_marks._nearest(mine, near), expected)
            seen += bool(expected)
        self.assertGreater(seen, 20)

    def test_erosion(self):
        for layer in ("M1", "M2", "WN", "GC"):
            for radius in (500, 1000, 1350, 5000):
                region = self.work.layers[layer] + R([B(0, 0, 2 * radius, 9000), B(20000, 0, 20001 + 2 * radius, 30000)])
                self.assertEqual(list(tech.eroded(region, radius).merged().each()), list(region.sized(-radius).merged().each()))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MotionReuse)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Reuse between motions changes an answer")
