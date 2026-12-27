# SPDX-License-Identifier: GPL-3.0-or-later
"""Differential tests for single-shape native Move/Partial trials in the fork."""
import os
from collections import Counter
from pathlib import Path
import random
import sys
import unittest
from unittest.mock import patch

import pya
from penguin import click_window, editor, move_window, net_window, stock_move, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import draw
from test_design_technology import STACK

B, P, Poly, T = pya.Box, pya.Point, pya.Polygon, pya.Trans


class InstrumentedMove(stock_move.MoveSession):
    def _evaluate_full(self, changes, window=None):
        faults = super()._evaluate_full(changes, window)
        if window is None:
            self.oracle = faults
        return faults


class MoveWindowTest(unittest.TestCase):
    def setUp(self):
        self.window = pya.MainWindow.instance()
        cv = self.window.create_layout("TR-1um", 1)
        self.addCleanup(self.window.close_current_view)
        self.layout = cv.layout()
        self.top = self.layout.create_cell("BANK")
        cv.cell = self.top
        self.view = self.window.current_view()

    def attach(self):
        self.ed = editor.Editor(self.view, self.top)
        self.addCleanup(self.ed.close)
        self.move = InstrumentedMove(self.ed)
        self.addCleanup(self.move.close)

    def add(self, net, geometry, layer="M1"):
        shape = self.top.shapes(self.layout.layer(*editor.LAYERS[layer])).insert(geometry)
        if net:
            shape.set_property(editor.NET, editor.PREFIX + net)
        return layer, shape.polygon.dup(), shape.prop_id, hash(shape)

    def compare(self, source, proposed, local=None):
        changes = {source: Poly(proposed) if isinstance(proposed, B) else proposed}
        self.move.oracle = None
        actual = self.move._evaluate(changes)
        if self.move.oracle is None:
            with patch.object(net_window, "trial", return_value=None):
                reference = stock_move.MoveSession._evaluate_full(self.move, changes)
            self.assertEqual(actual, reference, (str(source[1]), str(proposed), self.ed.mode))
        else:
            # A second full run can reverse tied edge pairs. Require that
            # the actual oracle result, in its original order, was returned.
            self.assertIs(actual, self.move.oracle)
            # It may come from the touched nets alone (net_window). Compare
            # it with a check that reads the whole cell.
            with patch.object(net_window, "trial", return_value=None):
                whole = stock_move.MoveSession._evaluate_full(self.move, changes)
            self.assertEqual(Counter(actual), Counter(whole), (str(source[1]), str(proposed), self.ed.mode))
        if local is not None:
            self.assertEqual(self.move.oracle is None, local, (source, proposed, actual))
        return actual

    def test_local_metal_requires_process_opt_in(self):
        self.layout.technology_name = STACK.name
        editor.put(self.top, "A", {"lo": pya.Region(B(0, 0, 4000, 4000))})
        self.attach()
        shape = next(self.top.shapes(self.layout.find_layer(*STACK.layers["lo"])).each())
        source = ("lo", shape.polygon.dup(), shape.prop_id, hash(shape))
        target = Poly(B(10000, 0, 14000, 4000))
        self.assertIsNone(click_window._surroundings(self.ed.base, "lo", pya.Region(target)))
        self.assertIsNone(move_window.isolate(self.ed, {source: target}))
        self.assertIsNone(move_window.isolate_addition(self.ed, "lo", target))
        self.assertIsNone(net_window.trial(self.ed, {source: target}))
        # This synthetic layout has no cuts. Even when the adapter permits
        # the shortcut, the detached cell must still use the design's grid.
        with patch.object(self.ed.base.process, "isolated_metal", return_value=True):
            trial, before, _ = move_window.isolate(self.ed, {source: target})
            self.assertIs(before.tech, STACK)
            self.assertEqual(editor.snapshot(trial.top_cell(), None).grid, self.ed.base.grid)

    def test_bank_move_and_partial_use_local_trials(self):
        # Match the offscreen stock latency fixture, including the nearby
        # untagged extension whose only assignment is contact with A.
        root = Path(os.environ["PDK_ROOT"]) / "TR-1um"
        self.layout.read(str(root / "STDLIB/LogicCells/gds/DFFS.gds"))
        child = self.layout.cell("DFFS")
        row = self.layout.create_cell("ROW")
        row.insert(pya.CellInstArray(child.cell_index(), T(), pya.Vector(120000, 0), pya.Vector(), 2, 1))
        for i in range(8):
            self.top.insert(pya.CellInstArray(row.cell_index(), T(0, bool(i % 2), 0, 160000 * i)))
        x = self.top.bbox().left // 1000 * 1000 - 25000
        tagged = self.add("A", B(x - 15000, -2000, x - 9000, 2000))
        self.add("Y", B(x + 9000, -2000, x + 15000, 2000))
        self.add("A", B(x - 15000, 5000, x - 9000, 9000))
        self.add("Y", B(x + 9000, 5000, x + 15000, 9000))
        bare = self.add("", B(x - 9000, 6000, x - 3000, 8000))
        self.attach()
        original = verify.revision(self.top)
        for source, center in ((tagged, x - 12000), (bare, x - 6000)):
            old = source[1].bbox()
            for new, short in ((old.moved(-500, 0), False),
                               (old.moved(x + 10500 - center, 0), True),
                               (B(old.left, old.bottom, x, old.top), False),
                               (B(old.left, old.bottom, x + 10500, old.top), True)):
                faults = self.compare(source, new, local=True)
                self.assertEqual(bool(faults), short)
                if short:
                    self.assertEqual((faults[0].rule, faults[0].nets), ("SHORT", ("A", "Y")))
        self.assertEqual(verify.revision(self.top), original)

    def test_seeded_moves_and_edge_changes(self):
        rng = random.Random(51402)
        # Include remote components with the same names, an existing short,
        # and a hole whose bbox intersects some candidate windows.
        for i in range(35):
            x = (i + 5) * 20000
            self.add("A", B(x, 0, x + 5000, 4000))
        self.add("B", B(100000, 0, 104000, 4000))
        ring = Poly(B(24000, -12000, 62000, 12000))
        ring.insert_hole(B(30000, -7000, 56000, 7000))
        self.add("B", ring)
        candidates = []
        for layer in ("M1", "M2"):
            candidates.append(self.add("A", B(-15000, -2000, -9000, 2000), layer))
            candidates.append(self.add("", B(-9000, -1500, -3000, 1500), layer))
            self.add("B", B(9000, -6000, 20000, 6000), layer)
            self.add("", B(-2000, 12000, 7000, 16000), layer)
        self.attach()
        original = verify.revision(self.top)
        local = 0
        for i in range(180):
            self.ed.mode = editor.MODES[i % len(editor.MODES)]
            source = rng.choice(candidates)
            box = source[1].bbox()
            x = rng.randrange(-160, 900) * 50
            y = rng.randrange(-180, 310) * 50
            if i % 2:
                proposed = box.moved(x, y)
            else:
                proposed = B(box.left, box.bottom, x, box.top)
            self.compare(source, proposed)
            local += self.move.oracle is None
        self.assertGreater(local, 90)
        self.assertEqual(verify.revision(self.top), original)

    def test_split_extension_and_remote_peer(self):
        def row(y):
            self.add("A", B(-15000, y-2000, -9000, y+2000))
            self.add("A", B(-15000, y+1000, -13000, y+6000))
            self.add("A", B(-15000, y+4000, 2500, y+6000))
            self.add("A", B(500, y-1000, 2500, y+6000))
            self.add("Y", B(9000, y-2000, 15000, y+2000))
            return self.add("", B(-9000, y-1000, -3000, y+1000))

        source, remote = row(0), row(50000)
        self.attach()
        target = B(-9000, -1000, 10000, 1000)
        for x, expected in ((7500, []), (8000, ["M1.S1"]), (10000, ["SHORT"])):
            faults = self.compare(source, B(-9000, -1000, x, 1000), local=True)
            self.assertEqual([v.rule for v in faults], expected)
        hit = B(9000, -1000, 10000, 1000)
        self.assertEqual(faults[0].box, hit)
        both = self.move._evaluate({source: Poly(target), remote: Poly(target.moved(0, 50000))})
        self.assertEqual([v.box for v in both[:2]], [hit, hit.moved(0, 50000)])
        self.assertTrue(all(v.nets == ("A", "Y") for v in both[:2]))

        # Two disconnected foreign pads, even of the same name, and an
        # unbound pad must both keep the full trial.
        self.add("Y", B(18000, -2000, 24000, 2000))
        self.add("", B(4000, 49000, 6000, 51000))
        self.ed.refresh()
        original = verify.revision(self.top)
        self.compare(source, B(-9000, -1000, 20000, 1000), local=False)
        self.compare(remote, target.moved(0, 50000), local=False)
        self.assertEqual(verify.revision(self.top), original)

    def test_bridge_split_detachment_and_remote_anchor(self):
        self.add("A", B(0, 0, 4000, 4000))
        bridge = self.add("", B(4000, 1000, 9000, 3000))
        self.add("", B(9000, 0, 63000, 4000))
        self.add("B", B(0, 20000, 4000, 24000))
        self.attach()
        for y in (5000, 20000):
            faults = self.compare(bridge, B(4000, y, 9000, y + 2000))
            self.assertIn("UNKNOWN", [v.rule for v in faults])
        self.add("A", B(63000, 0, 67000, 4000))
        self.ed.refresh()
        self.assertFalse(self.compare(bridge, B(1000, 1000, 3000, 3000), local=True))
        labels = self.top.shapes(self.layout.layer(*editor.LABELS["M1"]))
        labels.insert(pya.Text("A", T(65000, 1000)))
        self.ed.refresh()
        self.compare(bridge, B(1000, 1000, 3000, 3000), local=False)

    def test_pad_clearance_beyond_metal_halo(self):
        self.add("", B(0, 0, 80000, 80000), "PO")
        self.add("PAD", B(-5000, -5000, 85000, 85000))
        source = self.add("A", B(120000, 20000, 125000, 30000))
        self.attach()
        for delta in (-50, 0, 50):
            faults = self.compare(source, B(99000 + delta, 20000, 105000, 30000), local=False)
            self.assertEqual([v.rule for v in faults], ["M1P.M1"] if delta < 0 else [])

    def test_wide_boundary_and_notch(self):
        source = self.add("A", B(0, 0, 5000, 12000))
        self.add("B", B(20000, 0, 32000, 12000))
        self.attach()
        for gap in (1350, 1400, 1450, 1950, 2000, 2050):
            faults = self.compare(source, B(0, 0, 20000 - gap, 12000), local=True)
            self.assertEqual(any(v.rule == "M1.SW" for v in faults), gap < 2000)
        notch = Poly([P(0, 0), P(0, 10000), P(4000, 10000), P(4000, 4000),
                      P(5100, 4000), P(5100, 10000), P(10000, 10000), P(10000, 0)])
        self.assertTrue(any("notch" in v.message for v in self.compare(source, notch)))

    def test_ambiguous_and_cross_layer_fallbacks(self):
        source = self.add("A", B(0, 0, 4000, 4000))
        target = B(10000, 0, 14000, 4000)
        self.attach()
        for layer in ("V1", "CO", "AC", "PTECT", "PO"):
            self.add("", B(10500, 500, 11500, 1500), layer)
            self.ed.refresh()
            self.compare(source, target, local=False)
            self.top.shapes(self.layout.find_layer(*editor.LAYERS[layer])).clear()
        self.add("A", B(0, 0, 4000, 4000))
        self.ed.refresh()
        self.compare(source, target, local=False)
        second = self.add("B", B(40000, 0, 44000, 4000))
        self.ed.refresh()
        changes = {source: second[1], second: source[1]}
        self.move.oracle = None
        self.assertIs(self.move._evaluate(changes), self.move.oracle)

    def test_undo_redo_and_hierarchy(self):
        source = self.add("A", B(0, 0, 4000, 4000))
        target = B(10000, 0, 14000, 4000)
        self.attach()
        self.assertFalse(self.compare(source, target, local=True))
        draw.box(self.ed, "B", "M1", P(10000, 0), P(14000, 4000))
        self.assertEqual(self.compare(source, target)[0].rule, "SHORT")
        self.window.cm_undo()
        self.ed.invalidate()
        self.assertFalse(self.compare(source, target, local=False))
        self.ed.refresh()
        self.assertFalse(self.compare(source, target, local=True))
        self.window.cm_redo()
        self.ed.refresh()
        self.assertEqual(self.compare(source, target)[0].rule, "SHORT")
        child = self.layout.create_cell("CHILD")
        editor.put(child, "Y", {"M1": pya.Region(B(0, 0, 4000, 4000))})
        self.top.insert(pya.CellInstArray(child.cell_index(), T(1, True, 20000, 0)))
        self.ed.refresh()
        self.compare(source, B(20000, 0, 24000, 4000), local=False)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MoveWindowTest)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Move window tests failed")
