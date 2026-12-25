# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent native selections on coincident conductors."""
from collections import Counter
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, stock_candidate, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_move_veto import MoveVeto, B, P, gui, hooks, window


SITE = B(-15000, -2000, -9000, 2000)


class Duplicates(unittest.TestCase):
    fixture, stop_observing, state = MoveVeto.fixture, MoveVeto.stop_observing, MoveVeto.state
    mouse, mode, start = MoveVeto.mouse, MoveVeto.mode, MoveVeto.start
    accept, reject = MoveVeto.accept, MoveVeto.reject

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="duplicates-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()

    def copies(self, value=None, *, bare=False, upper=False):
        self.fixture()
        self.index = self.top.layout().layer(*editor.LAYERS["M1"])
        self.shapes = self.top.shapes(self.index)
        next(s for s in self.shapes.each() if s.bbox() == SITE).delete()
        for _ in range(2):
            wire = self.shapes.insert(value if value is not None else pya.Polygon(SITE))
            wire.set_property(70, "trace")
            if not bare:
                wire.set_property(editor.NET, editor.PREFIX + "A")
        if bare:
            editor.put(self.top, "A", {"M1": pya.Region(B(-18500, -1000, -13500, 1000))})
        self.layers = [self.index]
        if upper:
            self.layers.append(self.top.layout().layer(*editor.LAYERS["M2"]))
            for _ in range(2):
                wire = self.top.shapes(self.layers[-1]).insert(SITE)
                wire.set_property(70, "trace")
            editor.put(self.top, "C", {"M2": pya.Region(B(-18500, -2000, -13500, 2000))})
            editor.put(self.top, "D", {"M2": pya.Region(B(9000, -2000, 15000, 2000))})
            self.view.add_missing_layers()
        self.ed.refresh()
        gui.settle()
        self.view.save_as(self.view.active_cellview_index, str(self.saved), pya.SaveLayoutOptions())
        self.view.clear_transactions()
        gui.settle()
        self.assertFalse(self.view.is_dirty())
        self.before = self.records()

    def records(self):
        return Counter((index, stock_candidate.shape_value(s), s.prop_id)
                       for index in self.layers for s in self.top.shapes(index).each())

    def paths(self, index):
        paths = []
        for wire in self.top.shapes(index).each():
            if wire.property(70) != "trace":
                continue
            obj = pya.ObjectInstPath()
            obj.cv_index = self.view.active_cellview_index
            obj.top = self.top.cell_index()
            obj.layer = index
            obj.shape = wire
            paths.append(obj)
        self.assertEqual(len(paths), 2)
        return paths

    def move(self, count, *, upper=False):
        self.view.cancel()
        self.mode("select")
        paths = self.paths(self.index)[:count]
        if upper:
            paths.append(self.paths(self.layers[-1])[0])
        self.view.object_selection = paths
        self.assertEqual(self.view.selection_size(), len(paths))
        self.mode("move")
        self.mouse(-12, 0)

    def legal(self, target, count):
        self.accept(target)
        moved = self.records()
        self.assertEqual(sum((self.before - moved).values()), count)
        self.assertEqual(sum((moved - self.before).values()), count)
        window.cm_undo()
        gui.settle()
        self.assertEqual(self.records(), self.before)
        window.cm_redo()
        gui.settle()
        self.assertEqual(self.records(), moved)

    def test_one_or_both(self):
        self.copies()
        for mode in editor.MODES:
            ui.panel.mode.currentText = mode
            for count in (1, 2):
                self.move(count)
                self.reject((10, 0))
                self.assertEqual(self.records(), self.before)
        self.move(2)
        self.legal((-12, 7), 2)

    def test_partial(self):
        self.copies()
        for mode in editor.MODES:
            ui.panel.mode.currentText = mode
            self.start((-9, 0), "partial")
            self.reject((10, 0))
            self.assertEqual(self.records(), self.before)
        self.start((-9, 0), "partial")
        self.legal((-6, 0), 1)

    def test_bare(self):
        self.copies(SITE, bare=True)
        self.move(1)
        self.reject((10, 0))
        self.move(1)
        self.legal((-11, 0), 1)

    def test_bare_two_layers(self):
        self.copies(SITE, bare=True, upper=True)
        for lower in (0, 1):
            self.move(lower, upper=True)
            self.mouse(10, 0, click=False)
            peers = {v.nets for v in hooks.faults if v.rule == "SHORT"}
            self.assertEqual(peers, {("C", "D")} | ({("A", "B")} if lower else set()))
            self.reject((10, 0))
            self.assertEqual(self.records(), self.before)
        self.move(1, upper=True)
        self.legal((-11, 0), 2)
        # Each level retains exactly one original and one shifted box.
        for index in self.layers:
            self.assertCountEqual([s.box for s in self.top.shapes(index).each() if s.property(70)],
                                  [SITE, SITE.moved(1000, 0)])

    def test_exact_path(self):
        path = pya.Path([P(-14000, 0), P(-11000, 0)], 4000, 1000, 2000)
        self.copies(path)
        self.move(1)
        self.mouse(10, 0, click=False)
        move = hooks.move
        context, units, changes, edits = move.final
        key, = changes
        # Identical polygon, but the endpoints and end extensions differ.
        other = pya.Path([P(-15000, 0), P(-9000, 0)], 4000)
        self.assertEqual(path.polygon(), other.polygon())
        move.final = context, units, changes, {key: (("path", other), edits[key][1], None)}
        faults, why = move.assess_final()
        self.assertFalse(faults)
        self.assertIn("source shape", why)
        self.reject((10, 0))
        self.move(1)
        self.legal((-12, 7), 1)
        paths = [s.path for s in self.shapes.each() if s.is_path()]
        self.assertEqual([(p.bgn_ext, p.end_ext) for p in paths], [(1000, 2000)] * 2)

    def test_simple_polygon(self):
        self.copies(pya.SimplePolygon(SITE))
        self.move(1)
        self.reject((10, 0))
        self.move(1)
        self.legal((-12, 7), 1)
        self.assertEqual(sum(s.is_simple_polygon() for s in self.shapes.each()), 2)

    def test_partial_simple_polygon(self):
        self.copies(pya.SimplePolygon(SITE))
        self.start((-9, 0), "partial")
        self.reject((10, 0))
        self.start((-9, 0), "partial")
        self.legal((-6, 0), 1)

    def test_partial_path(self):
        self.copies(pya.Path([P(-14000, 0), P(-11000, 0)], 4000, 1000, 2000))
        self.start((-11, 0), "partial")
        self.reject((10, 0))
        self.start((-11, 0), "partial")
        self.legal((-6, 0), 1)

    def test_mixed_kind_collision(self):
        self.copies()
        one = next(s for s in self.shapes.each() if s.bbox() == SITE)
        one.box = SITE
        self.ed.refresh()
        self.move(2)
        self.mouse(10, 0, click=False)
        move = hooks.move
        context, units, changes, edits = move.final
        self.assertEqual({e[0][0] for e in edits.values()}, {"box", "polygon"})
        # Simulate a collapsed delivery key. Its remaining source must
        # not be treated as the sole selected wire.
        key = next(iter(changes))
        move.final = context, units, {key: changes[key]}, {key: edits[key]}
        with patch.object(stock_candidate, "hash", return_value=key[3], create=True):
            faults, why = move.assess_final()
        self.assertFalse(faults)
        self.assertIn("source shape identity", why)
        self.reject((10, 0))

    def test_unproven_sources_defer(self):
        self.copies()
        self.move(1)
        self.mouse(10, 0, click=False)
        move = hooks.move
        context, units, changes, edits = move.final
        key, = changes
        layer, poly, prop_id, identity = key
        _, applied, _ = edits[key]

        def uncertain(source=key, original=edits[key][0]):
            move.final = context, units, {source: changes[key]}, {source: (original, applied, None)}
            faults, why = move.assess_final()
            self.assertFalse(faults)
            self.assertIn("source shape", why)

        uncertain((layer, poly, prop_id, 0))
        uncertain((layer, poly, 0, identity))
        uncertain(original=("simple_polygon", pya.SimplePolygon(SITE)))
        with patch.object(stock_candidate, "hash", return_value=identity, create=True):
            uncertain()

        # A lost identical copy in the trial must not become an early veto.
        clone = editor._trial_layout(self.top)
        cell = clone.cell(self.top.cell_index())
        next(s for s in cell.shapes(self.index).each() if s.bbox() == SITE).delete()
        with patch.object(editor, "_trial_layout", return_value=clone):
            uncertain()
        # If exact source identity really is unavailable, the ordinary
        # transaction guard must still reject the actual short.
        before = self.witness.starts
        with patch.object(stock_candidate, "hash", return_value=identity, create=True):
            self.mouse(10, 0)
        self.assertEqual(self.witness.starts, before + 1)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.records(), self.before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Duplicates)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Duplicate stock edit failed")
