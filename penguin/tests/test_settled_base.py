# SPDX-License-Identifier: GPL-3.0-or-later
"""The first pointer motion after an edit reuses one extraction of the live layout."""
from collections import Counter
import os
from pathlib import Path
import random
import unittest
from unittest import mock

import pya
from penguin import editor, physical, schematic, stock_move

B = pya.Box


class SettledBaseTest(unittest.TestCase):
    def setUp(self):
        self.window = pya.MainWindow.instance()
        cv = self.window.create_layout("TR-1um", 1)
        self.addCleanup(self.window.close_current_view)
        self.layout, self.view = cv.layout(), self.window.current_view()
        self.top = self.layout.create_cell("SETTLE")
        cv.cell = self.top

    def attach(self, project=None):
        self.ed = editor.Editor(self.view, self.top, project)
        self.addCleanup(self.ed.close)

    def metal(self, layer="M1"):
        return self.top.shapes(self.layout.layer(*editor.LAYERS[layer]))

    def add(self, box, net="A", layer="M1"):
        self.view.transaction("Add")
        try:
            shape = self.metal(layer).insert(box)
            shape.set_property(editor.NET, editor.PREFIX + net)
        finally:
            self.view.commit()

    def extractions(self):
        count = []
        init = physical.Physical.__init__

        def counted(*args, **kwargs):
            count.append(1)
            init(*args, **kwargs)
        patch = mock.patch.object(physical.Physical, "__init__", counted)
        patch.start()
        self.addCleanup(patch.stop)
        return count

    def assert_live(self):
        """The base must say exactly what a new extraction says."""
        live = editor.snapshot(self.top, self.ed.project)
        self.assertTrue(self.ed.base.same_inputs(live))
        self.assertTrue(self.ed.base.matches(
            self.top, editor.anchors(self.top, self.ed.project),
            schematic.instance_name if self.ed.project else None, identities=True))
        self.assertEqual(Counter(self.ed.base.report(True)), Counter(live.report(True)))
        self.assertEqual(self.ed.placement, self.ed.placements())

    def test_undo_is_read_once(self):
        self.attach()
        self.add(B(0, 0, 4000, 4000))
        self.add(B(10000, 0, 14000, 4000), "B")
        self.window.cm_undo()
        self.assertTrue(self.ed.dirty and self.ed.stale)
        count = self.extractions()
        self.assertTrue(self.ed.settle())
        self.assertEqual(count, [])
        # The dock has yet to withdraw old reports and to update its lists.
        self.assertTrue(self.ed.dirty)
        self.assertFalse(self.ed.stale)
        self.assertFalse(self.ed.settle())
        self.ed.refresh(for_display=True)
        self.assertEqual(count, [])
        self.assertFalse(self.ed.dirty)
        mock.patch.stopall()
        self.assert_live()

    def test_another_edit_withdraws_the_result(self):
        self.attach()
        self.add(B(0, 0, 4000, 4000))
        self.add(B(10000, 0, 14000, 4000), "B")
        self.window.cm_undo()
        # Not a checked edit, so nothing replaces the result of the Undo.
        self.ed.protect = False
        self.add(B(2000, 0, 8000, 4000), "C")
        self.ed.protect = True
        self.ed.settle()
        self.assert_live()
        self.assertEqual([v.rule for v in self.ed.base.report()], ["SHORT"])

    def test_only_a_property_changed(self):
        self.attach()
        self.add(B(0, 0, 4000, 4000))
        self.add(B(10000, 0, 14000, 4000), "B")
        self.window.cm_undo()
        self.ed.protect = False
        self.view.transaction("Tag")
        next(self.metal().each()).set_property(editor.NET, editor.PREFIX + "Z")
        self.view.commit()
        self.ed.protect = True
        self.ed.settle()
        self.assertEqual(self.ed.base.probe("M1", pya.Point(100, 100)), {"Z"})
        self.assert_live()

    def test_random_edits(self):
        source = Path(os.environ["PDK_ROOT"]) / "TR-1um" / editor.PROCESS.demo_schematic
        for linked in (False, True):
            if linked:
                self.setUp()
                project = schematic.read(source)
                schematic.apply(self.top, project)
                self.attach(project)
            else:
                self.attach()
            rng = random.Random(185)
            undone = 0
            for step in range(24):
                action = rng.choice(("add", "add", "undo", "undo", "redo", "device"))
                if action == "add":
                    x, y = rng.randrange(-60, 0) * 5000, rng.randrange(-20, 20) * 5000
                    self.add(B(x, y, x + 4000, y + 2000), rng.choice(("A", "Y")), rng.choice(("M1", "M2")))
                elif action == "device" and linked:
                    inst = next(i for i in self.top.each_inst() if schematic.instance_name(i))
                    self.view.transaction("Move")
                    inst.transform(pya.Trans(0, 5000 * rng.randrange(1, 4)))
                    self.view.commit()
                elif action == "undo":
                    self.window.cm_undo()
                    undone += 1
                elif action == "redo":
                    self.window.cm_redo()
                if rng.random() < .3:
                    self.ed.refresh(for_display=True)
                self.ed.settle()
                self.assertFalse(self.ed.stale, (linked, step, action))
                self.assert_live()
            self.assertGreater(undone, 2)

    def test_drag_after_undo_reads_the_layout_once(self):
        self.attach()
        for i in range(3):
            self.add(B(20000 * i, 0, 20000 * i + 4000, 4000), "ABC"[i])
        self.window.cm_undo()
        move = stock_move.MoveSession(self.ed)
        self.addCleanup(move.close)
        shape = next(s for s in self.metal().each() if s.bbox().left == 0)
        key = "M1", shape.polygon.dup(), shape.prop_id, hash(shape)
        value = "box", shape.box.dup()
        count, seen = self.extractions(), []
        for dx in (1000, 2000, 3000):
            applied = pya.ICplxTrans(pya.Vector(dx, 0))
            move.begin_edits()
            move.changes = {key: key[1].transformed(applied)}
            move.edits = {key: (value, applied, None)}
            self.assertEqual(move.end_edits(), ([], ""))
            seen.append(len(count))
        # Two small ones around the shape for each motion. None at the start.
        self.assertEqual(seen, [2, 4, 6])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SettledBaseTest)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Settled base tests failed")
