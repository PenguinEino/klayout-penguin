# SPDX-License-Identifier: GPL-3.0-or-later
"""The preview of a moved device may start from the last extraction. A complete trial must agree."""
from collections import Counter
import os
from pathlib import Path
import random
import unittest
from unittest.mock import patch

import pya
from penguin import editor, keep_connected, schematic, stock_candidate, stock_move

B, T, C = pya.Box, pya.Trans, pya.ICplxTrans
ROOT = Path(os.environ["PDK_ROOT"]) / "TR-1um"
SEED = int(os.environ.get("DEVICE_MOVE_SEED", 185))
ROUNDS = int(os.environ.get("DEVICE_MOVE_ROUNDS", 1))


class DeviceMovePreview(unittest.TestCase):
    def setUp(self):
        self.window = pya.MainWindow.instance()
        cv = self.window.create_layout("TR-1um", 1)
        self.addCleanup(self.window.close_current_view)
        self.layout, self.view = cv.layout(), self.window.current_view()
        self.project = schematic.read(ROOT / editor.PROCESS.demo_schematic)
        self.top = self.layout.create_cell(self.project["cell"])
        cv.cell = self.top
        schematic.apply(self.top, self.project)
        self.ed = editor.Editor(self.view, self.top, self.project)
        self.addCleanup(self.ed.close)
        self.rng = random.Random(SEED)
        self.rules, self.followed = Counter(), 0

    def stubs(self, lengths):
        """Wires on the terminals, so that a move breaks and makes contacts."""
        def draw():
            index = self.layout.layer(*editor.LAYERS["M1"])
            for a in self.ed.base.anchors:
                if a.layer == "M1" and a.label != "wire" and self.rng.random() < .7:
                    x, y = a.point.x // 50 * 50, a.point.y // 50 * 50
                    box = B(x - 1000, y - 1000, x + self.rng.choice(lengths), y + 1000)
                    self.top.shapes(index).insert(box).set_property(editor.NET, editor.PREFIX + a.net)
        self.edit(draw)

    def edit(self, change):
        """An edit that the guard does not judge."""
        self.ed.protect = False
        self.view.transaction("Edit")
        change()
        self.view.commit()
        self.ed.protect = True
        self.ed.refresh()

    def units(self):
        return {uid: inst for uid, inst in schematic._instances(self.top, self.project).items()
                if not inst.is_regular_array()}

    def propose(self):
        units = self.units()
        moves = {}
        for uid in self.rng.sample(sorted(units), self.rng.choice((1, 1, 2))):
            inst = units[uid]
            step = [self.rng.choice((-1, 1)) * self.rng.choice((0, 50, 1000, 3000, 9000, 30000, 200000)) for _ in "xy"]
            at = inst.bbox().center()
            turn = T(at.x, at.y) * T(self.rng.choice((0, 0, 0, 1, 2)), self.rng.random() < .2, 0, 0) * T(-at.x, -at.y)
            moves[uid] = stock_candidate.InstanceMove(
                schematic.instance_name(inst), inst.cell_index, inst.prop_id, inst.cplx_trans.dup(),
                C(T(step[0], step[1]) * turn))
        return moves

    def assess(self, moves, wires=None):
        return stock_candidate.assess(self.ed, moves, {}, {}, stock_move._ownership, wires=wires)

    def follow(self, moves):
        """Keep connected proposes the wires, for one common motion."""
        if len({str(m.applied) for m in moves.values()}) > 1:
            return None
        wires = keep_connected.Follower(self.ed).propose(moves, {}, {})
        self.followed += wires is not None
        return wires

    def compare(self, moves, follow=False):
        with patch.object(stock_candidate, "_before", side_effect=AssertionError("Extracted twice")):
            actual = self.assess(moves, self.follow(moves) if follow else None)
        with patch.object(stock_candidate, "_baseline", return_value=None):
            reference = self.assess(moves, self.follow(moves) if follow else None)
        note = [(m.name, str(m.applied)) for m in moves.values()], self.ed.mode
        extra, lost = Counter(actual[0]) - Counter(reference[0]), Counter(reference[0]) - Counter(actual[0])
        self.assertFalse(extra or lost, (note, [str(v) for v in extra], [str(v) for v in lost]))
        self.assertEqual([v.rule for v in actual[0]], [v.rule for v in reference[0]], note)
        self.assertEqual(actual[1], reference[1])
        self.rules.update({v.rule for v in actual[0]} or {"clean"})
        return actual[0]

    def fuzz(self, follow):
        for i in range(24 * ROUNDS):
            self.ed.mode = editor.MODES[i % len(editor.MODES)] if i % 4 == 0 else "Enforce"
            moves = self.propose()
            if not self.compare(moves, follow) and not follow and self.rng.random() < .5:
                units = self.units()
                self.edit(lambda: [units[uid].transform(m.applied) for uid, m in moves.items()])
                if self.rng.random() < .5:
                    self.ed.protect = False
                    self.window.cm_undo()
                    self.ed.protect = True
                    self.ed.refresh()
        self.assertGreater(self.rules["SHORT"], 0, self.rules)
        self.assertTrue(any("." in rule for rule in self.rules), self.rules)

    def test_random_moves(self):
        self.stubs((1000, 9000))
        self.fuzz(False)

    def test_random_moves_with_wires_that_follow(self):
        self.stubs((1000,))
        self.fuzz(True)
        self.assertGreater(self.rules["clean"], 0, self.rules)
        self.assertGreater(self.followed, 4)

    def test_only_a_current_extraction(self):
        moves = self.propose()
        layout = editor._trial_layout(self.top)
        top = layout.cell(self.top.cell_index())
        self.assertIsNotNone(stock_candidate._baseline(self.ed, top))
        self.top.shapes(self.layout.layer(*editor.LAYERS["M1"])).insert(B(-90000, -90000, -80000, -80000))
        self.assertTrue(self.ed.stale)
        self.assertIsNone(stock_candidate._baseline(self.ed, top))
        self.assertIsNone(stock_candidate.clean_inputs(self.ed))
        before = self.ed.base
        with patch.object(stock_candidate, "_before", wraps=stock_candidate._before) as extracted:
            self.assess(moves)
        self.assertEqual(extracted.call_count, 1)
        self.ed.refresh()
        self.assertIsNot(self.ed.base, before)

    def test_final_check_extracts_both_states(self):
        moves = self.propose()
        with patch.object(stock_candidate, "_baseline", side_effect=AssertionError("Not for the final check")):
            stock_candidate.assess(self.ed, moves, {}, {}, stock_move._ownership, final=True)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DeviceMovePreview)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device move preview tests failed")
