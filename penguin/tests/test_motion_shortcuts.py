# SPDX-License-Identifier: GPL-3.0-or-later
"""#185 The shortcuts for a fast motion give the same results as the plain way."""
from functools import lru_cache
from math import floor
import os
from pathlib import Path
import random
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pya
from penguin import convex_sum, path_keepout, path_walk, schematic, snap_marks
from penguin.physical import LAYERS, Physical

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

    def islands(self, shift=0):
        whole = pya.Region(B(-200000, 0, 10000, 8000))
        for x in range(-180000, -60000, 3000):
            whole.insert(B(x, 7000, x + 1500, 10000))
        whole.insert(B(25000, 0, 40000, 20000))  # A second, unchanged island.
        whole.insert(pya.Polygon([P(2000, 0), P(10000, 8000), P(10000, -8000)]))
        hole = pya.Region(B(-130000 + shift, 1200, -2000 + shift, 6800))
        return (whole - hole).merged()

    def test_path_interiors(self):
        """A distant change to an island or its hole matters even with the same bounding box."""
        inside = lru_cache(maxsize=32)(path_keepout._inside)
        for shift in (0, 1, 0):
            region = self.islands(shift)
            plain = path_keepout.Zone(region, 50)
            kept = path_keepout.Zone(region, 50, inside)
            self.assertCountEqual([s.polygon for s in kept.pieces.each()], [s.polygon for s in plain.pieces.each()])
            for q in (P(-130000, 3000), P(-129999, 3000), P(-2000, 3000), P(-1999, 3000),
                      P(5000, -3000), P(5000, -2999)):
                self.assertEqual(kept.hits(q), plain.hits(q))
                self.assertEqual(kept.entry(P(-125000, 3000), q), plain.entry(P(-125000, 3000), q))
        self.assertEqual(inside.cache_info().misses, 3)
        self.assertEqual(inside.cache_info().hits, 3)

    def test_nearby_interiors(self):
        """Every kind of query can be the first to reach an island. A later wire needs all of them."""
        whole = self.islands()
        plain = path_keepout.Zone(whole, 50)
        for query in (lambda z: z.hits(P(25001, 4000)),
                      lambda z: z.entry(P(21000, 4000), P(26000, 4000)),
                      lambda z: z.ahead(P(21000, 4000), P(21000, 6000), pya.Vector(8000, 0)),
                      lambda z: z.slant(P(21000, 0), pya.Vector(1, 1), 10000, 707)):
            inside = lru_cache(maxsize=8)(path_keepout._inside)
            zone = path_keepout.Zone(whole, 50, inside, on_demand=True)
            self.assertEqual(inside.cache_info().misses, 0)
            expected = query(plain)
            self.assertTrue(expected)
            self.assertEqual(query(zone), expected)
            self.assertEqual(zone.outside(P(25000, 4000), 5000), plain.outside(P(25000, 4000), 5000))
            self.assertEqual(inside.cache_info().misses, 1)
            self.assertCountEqual([s.polygon for s in zone.pieces.each()], [s.polygon for s in plain.pieces.each()])
            self.assertEqual(inside.cache_info().misses, 2)

    def test_past_the_view(self):
        """A pan can reach the margin after only the visible islands were prepared."""
        inside = lru_cache(maxsize=8)(path_keepout._inside)
        zone = path_keepout.Zone(self.islands(), 50, inside, on_demand=True)
        zone._interior(B(30000, 1000, 34000, 2000))
        self.assertEqual(inside.cache_info().misses, 1)
        self.assertTrue(zone.hits(P(25001, 3000)))
        self.assertEqual(inside.cache_info().misses, 1)
        self.assertFalse(zone.hits(P(-60000, 1200)))  # The edge of a hole.
        self.assertTrue(zone.hits(P(-60000, 1199)))
        self.assertEqual(inside.cache_info().misses, 2)
        self.assertEqual(inside.cache_info().hits, 0)

    def test_grown_islands(self):
        """Excluding metal of the wire's net can join or split islands, even far from the change."""
        pen = (-500, -500, 500, 500)

        def compare(a, b):
            for old, new in ((a, b), (b, a)):
                result = path_keepout._remerge(new, old, old.merged())
                self.assertIsNotNone(result)
                self.assertTrue(result.is_merged())
                self.assertEqual(list(result.each()), list(new.merged().each()))

        far = convex_sum.grown(self.metal(12).moved(-150000, 0), 1200, pen)
        first = far + convex_sum.grown(pya.Region(B(-2000, -2000, 0, 0)), 0, pen)
        for step in (-1, 0, 1):
            for y in (-2000, 1000):  # Edge or corner contact only after growing.
                metal = pya.Region(B(1000 + step, y, 3000, y + 2000))
                compare(first, first + convex_sum.grown(metal, 0, pen))
            ring = pya.Region(B(0, 0, 600000, 20000)) - pya.Region(B(5000, 5000, 595000 + step, 15000))
            cut = ring - pya.Region(B(12000, -1000, 16000 + step, 6000))
            compare(far + convex_sum.grown(ring, 1200, pen), far + convex_sum.grown(cut, 1200, pen))
        # A change across the whole window has no separate island to keep.
        self.assertIsNone(path_keepout._remerge(pya.Region(), first, first.merged()))

    def test_click_inside_a_hole(self):
        """A frame surrounding the change stays separate, even when two inner pieces join at one point."""
        frame = pya.Region(B(-30000, -30000, 30000, 30000)) - pya.Region(B(-20000, -20000, 20000, 20000))
        old = convex_sum.grown(frame, 1200) + pya.Region(B(-2000, -2000, 0, 0))
        for step in (-1, 0, 1):
            new = old + pya.Region(B(step, step, 2000, 2000))
            for a, b in ((old, new), (new, old)):
                result = path_keepout._remerge(b, a, a.merged())
                self.assertIsNotNone(result)
                self.assertEqual(list(result.each()), list(b.merged().each()))

    def test_outer_islands(self):
        """Excluding four connected bars leaves the islands inside the hole, including a changed one."""
        frame = pya.Region([pya.Polygon(box) for box in (
            B(-150, -150, 150, -120), B(-150, 120, 150, 150),
            B(-150, -120, -120, 120), B(120, -120, 150, 120))])
        core = pya.Region(B(-80, -50, -60, -30)) + pya.Region(B(70, 30, 100, 60))
        core += pya.Region(B(-30, -10, 0, 0)) + pya.Region(B(10, 0, 30, 10))
        old = core + frame
        merged = old.merged()
        result = path_keepout._remerge(core, old, merged, subset=True)
        self.assertIsNotNone(result)
        self.assertEqual(list(result.each()), list(core.merged().each()))
        for step in (-1, 0, 1):
            new = core + pya.Region(B(step, step, 10, 10))
            self.assertIsNone(path_keepout._remerge(new, old, merged, subset=True))
            result = path_keepout._remerge(new, old, merged)
            self.assertIsNotNone(result)
            self.assertEqual(list(result.each()), list(new.merged().each()))

    def test_removed_island_order(self):
        """At a diagonal approach to a corner the first of two equally good edges sets the Stop direction."""
        def inward(region):
            marks = []
            ed = SimpleNamespace(view=None, dbu=.001)
            with patch.object(snap_marks, "_sheet", return_value=None):
                self.assertTrue(snap_marks._stop(ed, marks, path_keepout.Zone(region, 1), P(-5, -5), P(0, 0), 6))
            return marks[0].inward

        for n in (98, 99, 100, 128):
            new = pya.Region([pya.Polygon(B(0, 0, 11, 11).moved(i % 17 * 20, i // 17 * 20)) for i in range(n)])
            left = pya.Region(B(-100, -2, -1, 10))
            right = pya.Region(B(332, 0, 420, 10))
            expected = new.merged()
            for old in (new + left, new + left + right):
                merged = old.merged()
                result = path_keepout._remerge(new, old, merged, subset=True)
                self.assertEqual(result is not None, merged.count() <= 100)
                if result is None:
                    result = path_keepout._remerge(new, old, merged)
                self.assertTrue(result.is_merged())
                self.assertEqual(list(result.each()), list(expected.each()))
                self.assertEqual(inward(result), inward(expected))

    def test_return_to_added_area(self):
        """Returning to the same wires after shorter ones finds their exact grown pieces again."""
        outside = pya.Region(B(-300, 0, -200, 3000)) + pya.Region(B(16000, 0, 16100, 3000))
        for n in (64, 128):  # Both sides of the threshold for dropping whole islands.
            growth = {}

            def check(raw):
                area = SimpleNamespace(layer="GC", _parts=[], _blocked=raw, _growth=growth)
                actual = path_keepout.Area._grown(area, (0, 0, 0, 0))
                self.assertTrue(actual.is_merged())
                self.assertEqual(list(actual.each()), list(raw.merged().each()))

            pieces = pya.Region([pya.Polygon(B(0, 0, 100, 100).moved(i % 16 * 1000, i // 16 * 1000)) for i in range(n)])
            core = pieces + pieces  # Raw pieces of different shapes can coincide after growth.
            shorter = core + pya.Region([pya.Polygon(B(x, 500, x + 100, 600)) for x in (500, 1500, 2500)])
            longer = shorter + pya.Region(B(3500, 500, 3600, 600))
            check(core + outside)
            check(longer + outside)
            check(longer)
            check(core)
            check(shorter)
            with patch.object(path_keepout, "_remerge", wraps=path_keepout._remerge) as compare:
                check(longer.dup())
            compare.assert_called_once()
            raw, previous, _ = compare.call_args.args
            self.assertCountEqual(list(raw.each()), list(previous.each()))
            # Same bounds and count, different last wire. Join and split an island.
            check(shorter + pya.Region(B(100, 0, 200, 100)))
            check(longer)

    def test_first_area(self):
        """The loose wire can use its first point's area only after checking the masks for its width."""
        layout = pya.Layout()
        top = layout.create_cell("TOP")
        top.shapes(layout.layer(*LAYERS["GC"])).insert(B(6000, -2000, 7000, 3000))
        ed = SimpleNamespace(dbu=layout.dbu, view=SimpleNamespace(box=lambda: pya.DBox(-10, -10, 10, 10)))
        steer = path_keepout.Steer(SimpleNamespace(panel=SimpleNamespace(detour=pya.QCheckBox())))

        def check(width, shared, *, bars=False, late=False, net=path_walk.LOOSE, mine=frozenset()):
            work = Physical(top, [])
            wire = ed, work, "GC", width, width // 2, net, mine
            first = steer._place(*wire)
            area = steer._place(*wire, wire=width)
            self.assertEqual(area is first, shared)
            self.assertEqual((bool(area.bars), area.late), (bars, late))
            self.assertFalse(first.bars or first.late)
            self.assertIs(steer._place(*wire, wire=width), area)
            plain = path_keepout.Area(work, "GC", net, first.pen, work.is_wide("GC", width),
                                      first.window, mine, wire=width)
            for actual, expected in ((area.region, plain.region), (area.closed, plain.closed), (area.lit(), plain.lit())):
                self.assertEqual(list(actual.each()), list(expected.each()))

        check(1000, True)
        check(1000, False, net="A")
        check(1000, False, mine=None)  # All plain metal belongs to this wire.
        top.shapes(layout.layer(*LAYERS["CO"])).insert(B(0, -500, 1000, 500))
        check(2550, False, bars=True)
        check(2600, False, late=True)  # It fits, but only the fixed part will tell how it must be covered.
        active = top.shapes(layout.layer(*LAYERS["AN"]))
        active.insert(B(1001, -500, 2100, 500))
        check(1000, False, bars=True)
        active.insert(B(1000, -500, 1001, 500))
        check(1000, True)  # The cut touches active, so it no longer bars GC.

    def test_next_extraction(self):
        """The next click, Undo, Redo and a different cell all see the full newly grown area."""
        manager = pya.Manager()
        layout = pya.Layout(True, manager)
        layer = layout.layer(*LAYERS["GC"])
        top, other = layout.create_cell("TOP"), layout.create_cell("OTHER")
        for cell in (top, other):
            for x in range(-25000, 25000, 2500):
                for y in range(10000, 80000, 8000):
                    cell.shapes(layer).insert(B(x, y, x + 1000, y + 1000))
        other.shapes(layer).insert(B(9000, 0, 10000, 1000))
        ed = SimpleNamespace(dbu=layout.dbu, view=SimpleNamespace(box=lambda: pya.DBox(-90, -90, 90, 90)))
        steer = path_keepout.Steer(SimpleNamespace(panel=SimpleNamespace(detour=pya.QCheckBox())))
        mine = frozenset()

        def check(cell, occupied):
            work = Physical(cell, [])
            area = steer._place(ed, work, "GC", 1000, 500, path_walk.LOOSE, mine)
            plain = path_keepout.Area(work, "GC", path_walk.LOOSE, B(-500, -500, 500, 500), False, area.window, mine)
            self.assertIs(area.work, work)
            self.assertEqual([area.hits(P(x, 500)) for x in (500, 9500)], occupied)
            for actual, expected in ((area.region, plain.region), (area.closed, plain.closed), (area.lit(), plain.lit())):
                self.assertEqual(list(actual.each()), list(expected.each()))
            self.assertCountEqual([s.polygon for s in area.pieces.each()], [s.polygon for s in plain.pieces.each()])

        check(top, [False, False])
        self.assertTrue(steer._growth)
        manager.transaction("Add metal")
        top.shapes(layer).insert(B(0, 0, 1000, 1000))
        manager.commit()
        check(top, [True, False])
        manager.undo()
        check(top, [False, False])
        manager.redo()
        check(top, [True, False])
        check(other, [False, True])
        check(top, [True, False])
        manager.undo()
        manager.transaction("Replace the addition after Undo")
        top.shapes(layer).insert(B(9000, 0, 10000, 1000))
        manager.commit()
        check(top, [False, True])
        manager.undo()
        check(top, [False, False])
        manager.redo()
        check(top, [False, True])
        self.assertGreater(steer._inside.cache_info().hits, 0)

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
