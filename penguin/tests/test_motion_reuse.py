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

    def test_moving_devices(self):
        """Compare all markers with a fresh extraction, including splits, joins and a long common gate."""
        def row(dx=0, dy=0, extra=()):
            layout = pya.Layout()
            cell = layout.create_cell("ROW")

            def add(k, box):
                cell.shapes(layout.layer(*LAYERS[k])).insert(box)

            for i in range(36):
                x, y = (i % 12 - 5) * 14000, i // 12 * 24000
                if i == 5:
                    x, y = dx, dy
                pm = i % 3 == 0
                if pm:
                    add("WN", B(-5000, -4000, 5000, 4000).moved(x, y))
                add("AP" if pm else "AN", B(-3300, -1700, 3300, 1700).moved(x, y))
                add("GC", B(-500, -2900, 500, 2900).moved(x, y))
                for side in (-2000, 2000):
                    add("CO", B(-500, -500, 500, 500).moved(x + side, y))
            for k, box in extra:
                add(k, box)
            return Physical(cell, [])

        base = row()
        base.report(True)
        self.assertEqual(base.process._mos_result[1:], ((), ()))
        changed, clean = 0, 0
        for dx, dy in [(i * 250, self.rng.randrange(-20, 21) * 50) for i in range(64)] + [(0, 24000), (1000, 0)]:
            with self.subTest(dx=dx, dy=dy):
                fresh, trial = row(dx, dy), row(dx, dy)
                trial.process.preview_move(base.process)
                near = trial.process._preview_mos
                if dx or dy:
                    self.assertIsNotNone(near)
                    self.assertLess(near["GC"].count(), 8)
                else:
                    self.assertIsNone(near)  # Unchanged masks already have a full result.
                trial.take_checks(base)
                self.assertEqual(trial.report(True), fresh.report(True))
                if any(fresh.process._mos_result[1:]):
                    changed += 1
                else:
                    clean += 1
        self.assertGreater(changed, 8)
        self.assertGreater(clean, 8)

        # The last gate has its top right corner at (84500, 50900).
        # Even a point contact outside the moving device's window needs
        # the full antenna graph. One DBU away it cannot carry a signal.
        ground = [("GC", B(83500, 50800, 84500, 57000)), ("CO", B(83500, 55000, 84500, 56000)),
                  ("M1", B(83500, 55000, 88000, 56000)), ("CO", B(87000, 55000, 88000, 56000)),
                  ("AN", B(85000, 54400, 89000, 57800))]
        # A remote pad can discharge the gate through CO, M1, V1 and M2.
        # Keep the gate and its contacts fixed while breaking only M2.
        pad = ground[:3] + [("V1", B(86000, 55000, 87400, 56400)), ("PO", B(180000, 54000, 189000, 57000))]
        wired = pad + [("M2", B(85000, 54000, 190000, 57000))]
        broken = pad + [("M2", B(85000, 54000, 150000, 57000)), ("M2", B(151000, 54000, 190000, 57000))]
        for extra, graph, floating in (([], False, 36), ([("CO", B(84501, 50900, 85501, 51900))], False, 36),
                                       ([("CO", B(84500, 50900, 85500, 51900))], True, 36), (ground, True, 35),
                                       (wired, True, 35), (broken, True, 36), (wired[2:], False, 36)):
            with self.subTest(extra=extra):
                trial, fresh = row(200, 0, extra), row(200, 0, extra)
                trial.process.preview_move(base.process)
                self.assertIsNotNone(trial.process._preview_mos)
                trial.take_checks(base)
                with patch.object(trial.process, "_floating", wraps=trial.process._floating) as checks, \
                        patch.object(fresh.process, "_floating", wraps=fresh.process._floating) as complete:
                    self.assertEqual(trial.report(True), fresh.report(True))
                    self.assertEqual(checks.call_count, int(graph))
                    self.assertEqual(complete.call_count, 1)
                if not graph:
                    self.assertIs(trial.process._gate_result, base.process._gate_result)
                self.assertEqual(sum(v.rule == "GC.ANT" for v in trial.report(True)), floating)

        wire = [("GC", B(-70000, 2600, 70000, 3600))]
        connected = row(extra=wire)
        moved = row(0, -4000, wire)
        connected.report(True)
        moved.process.preview_move(connected.process)
        self.assertGreater(moved.process._preview_mos["AN"].count(), 5)
        self.assertEqual(moved.report(True), row(0, -4000, wire).report(True))

        # Even a chain of distinct wells needs a clear boundary before we can stop.
        chain = [("WN", B(-2000, -8000, 2000, -6000).moved(0, -5000 * i)) for i in range(7)]
        chained = row(extra=chain)
        chained.report(True)
        self.assertEqual(chained.process._mos_result[1:], ((), ()))
        candidate = row(200, 0, chain)
        candidate.process.preview_move(chained.process)
        self.assertIsNone(candidate.process._preview_mos)
        self.assertEqual(candidate.report(True), row(200, 0, chain).report(True))

        # A clean result inherited from a *different* arrangement is not evidence.
        pending = row(300, 0)
        pending.take_checks(base)
        candidate = row(200, 0)
        candidate.process.preview_move(pending.process)
        self.assertIsNone(candidate.process._preview_mos)

        damaged = row(extra=[("CO", B(-90500, 0, -89500, 1000))])
        damaged.report(True)
        candidate = row(200, 0)
        candidate.process.preview_move(damaged.process)
        self.assertIsNone(candidate.process._preview_mos)
        for layer in ("ESD", "AC", "AR", "GR"):
            candidate = row(200, 0, [(layer, B(24000, 0, 30000, 6000))])
            candidate.process.preview_move(base.process)
            self.assertIsNone(candidate.process._preview_mos)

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

    def test_only_the_rules_of_changed_neighbours_run_again(self):
        """A well selects all wiring checks. A different diffusion does not change the M1 width check."""
        work = self.work
        nearby = dict(work.layers)
        adds = {"WN": R(B(20000, 0, 38000, 38000))}
        calls = []
        real = work.process._layer_deck

        def counted(r, layer):
            calls.append(layer)
            return real(r, layer)

        with patch.object(work, "_drc_context", return_value=nearby):
            for name in ("initial", "AN", "M1", "PTECT"):
                if name != "initial":
                    nearby[name] = (nearby[name] + R(B(-45000, -3000, -44000, 3000))).merged()
                expected = plain_drc(work, adds)
                calls.clear()
                with patch.object(work.process, "_layer_deck", counted):
                    self.assertEqual(work.local_drc(adds), expected)
                self.assertEqual("M1" in calls, name != "AN", name)

    def test_alternating_neighbours(self):
        """A second before-state is useful only within one search. Every new wire still gets checked."""
        work = self.work
        adds = {"GC": R(B(-50000, 0, -49600, 2400))}
        a = work._drc_context(adds)
        b = {**a, "GC": R(B(-49000, 100, -48000, 2900))}
        calls = []
        real = work.process.drc

        def counted(r, layers):
            calls.append(not r["GC"].interacting(adds["GC"]).is_empty())
            yield from real(r, layers)

        def check(nearby, extra):
            with patch.object(work, "_drc_context", return_value=nearby):
                expected = plain_drc(work, adds)
                self.assertTrue(expected)
                calls.clear()
                with patch.object(work.process, "drc", counted):
                    self.assertEqual(work.local_drc(adds), expected)
                self.assertEqual(calls, [True, False] if extra else [True])

        with self.assertRaisesRegex(ValueError, "interrupted"):
            with work.alternatives("GC"):
                check(a, True)
                check(b, True)
                adds["GC"] = R(B(-50000, 0, -49550, 2400))
                check(a, False)
                check(b, False)
                raise ValueError("interrupted")
        with work.alternatives("GC"):
            check(a, True)
            check(b, False)
        check(a, True)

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

    def test_via_neighbours(self):
        """A landing crosses the halo of a long wire by one DBU, then returns."""
        layout = pya.Layout()
        cell = layout.create_cell("LANDINGS")
        halo = self.work._u(self.work.tech.halo_um)
        for layer, half in stock_via.halves(self.work, "Via"):
            if layer in self.work.tech.routing:
                width = max(halo, self.work._u(sum(self.work.tech.wide.get(layer, ()))))
                x = half + width
                cell.shapes(layout.layer(*LAYERS[layer])).insert(B(x, -50000, x + 4000, 50000))
        work, unions = Physical(cell, []), {}
        for dx in (-1, 0, 1, 0, -1):
            adds = stock_via.landing(work, "Via", pya.Point(dx, 0))
            nearby = work._drc_context(adds, unions)
            for layer in ("M1", "M2"):
                self.assertEqual(nearby[layer].count(), int(dx >= 0), (layer, dx))
            expected = plain_drc(work, adds)
            self.assertEqual(next(work.new_faults(adds, unions), None), next(iter(expected), None))
            self.assertEqual(list(work.new_faults(adds, unions)), expected)

    def test_via_segment(self):
        """The smaller search must leave exactly the same free intervals on the last leg."""
        ed = SimpleNamespace(stops_drawing=True, snaps=False)
        hooks = SimpleNamespace(ed=ed, work=self.work, layer="M1")
        for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1)):
            a = self.point()
            b = a + pya.Vector(dx, dy) * 30000
            wire = stock_via._reaching(pya.Path([a, b], 1800), 0)
            leg, free = pya.Edges([pya.Edge(b, a)]), []
            for places in (B(b, b).enlarged(30000), B(a, b)):
                blocked = stock_via._blocked(hooks, "Via", path_walk.LOOSE, places, wire)
                free.append(sorted((leg - blocked).each()))
            self.assertEqual(*free, (a, b))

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
