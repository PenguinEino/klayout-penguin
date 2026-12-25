# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the first rejected Move and the immediate retry, including the dock timer."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, ui, stock_candidate, stock_move, stock_preview

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui
from test_stock_gui import StockGui, app, settle, window, B, R

dock, T = ui.panel, pya.Trans


class RollbackRefresh(unittest.TestCase):
    mouse, mode, command = StockGui.mouse, StockGui.mode, StockGui.command
    select_left, state = StockGui.select_left, StockGui.state

    @classmethod
    def setUpClass(cls):
        if os.environ.get("PENGUIN_RESULTS"):
            root = Path(os.environ["PENGUIN_RESULTS"])
            root.mkdir(parents=True, exist_ok=True)
            path = Path(tempfile.mkdtemp(prefix="rollback-refresh-", dir=root))
            output = patch.object(test_stock_gui, "results", path, create=True)
            output.start()
            cls.addClassCleanup(output.stop)
            print("Rollback Qt actions", path, flush=True)
        StockGui.setUpClass()

    def setUp(self):
        cv = window.create_layout("TR-1um", 1)
        self.view = window.current_view()
        self.addCleanup(window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.layout = cv.layout()
        self.top = self.layout.create_cell("PAIR")
        cv.cell = self.top
        self.shapes = self.top.shapes(self.layout.layer(*editor.LAYERS["M1"]))
        for y in (0, 7000):
            for net, x in (("A", -12000), ("Y", 12000)):
                editor.put(self.top, net, {"M1": R(B(x - 3000, y - 2000, x + 3000, y + 2000))})
        self.ed = dock.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        self.view.set_config("edit-grid", "0.5")
        self.view.set_config("edit-snap-to-objects", "false")
        settle()
        self.canvas, = (c for c in app.allWidgets() if c.isVisible() and c.objectName == "canvas")
        self.canvas.setFocus()
        settle()
        dock.tick()

    def move(self, x, short, *, early=False, fallback=False):
        self.select_left()
        self.mode("move")
        self.mouse(-12, 0)
        self.mouse(x, 0, click=False)
        if short:
            fault = stock_preview.hooks.faults[0]
            self.assertEqual((fault.rule, fault.nets), ("SHORT", ("A", "Y")))
        else:
            self.assertFalse(stock_preview.hooks.faults)
        before = self.ed.base
        wires = before._wires
        checks = []
        cls = type(before.process)
        drc = cls.drc

        def check(rules, layers, changed):
            if layers is rules.layers:
                checks.append(rules)
            return drc(rules, layers, changed)

        extract = editor.snapshot
        live = []

        def observe(cell, *args, **kwargs):
            live.append(cell.layout() == self.layout)
            return extract(cell, *args, **kwargs)

        with patch.object(cls, "drc", check), patch.object(editor, "snapshot", observe):
            self.mouse(x, 0)
            dock.tick()
            self.assertEqual(self.ed.guard.vetoed, short)
            if early:
                # Reuse only the independently matched pre-state. The
                # candidate always gets a full detached extraction and DRC.
                self.assertEqual(live, [False, False] if fallback else [False])
                self.assertEqual(len(checks), len(live))
                self.assertIs(self.ed.base, before)
            else:
                self.assertEqual(live, [True])
                self.assertEqual(len(checks), 1)
        self.assertIs(before._wires, wires)
        current = self.ed.base
        self.assertTrue(current.matches(self.top, editor.anchors(self.top, None), identities=True))
        fresh = editor.snapshot(self.top, None)
        self.assertEqual(current.anchors, fresh.anchors)
        self.assertEqual(current.flightlines(), fresh.flightlines())
        self.assertEqual(self.ed.issues, fresh.report(True))
        if short:
            self.assertEqual(current.flightlines(), before.flightlines())
            self.assertEqual(self.ed.issues, before.report(True))
            self.assertIn("Short", dock.status.text)
            self.assertTrue(dock.focus)
        self.view.cancel()
        window.cm_unselect_all()
        settle()

    def exercise(self, *, early):
        initial = self.state()
        self.move(10, True, early=early)
        self.assertEqual(self.state(), initial)
        self.move(-12.5, False)
        accepted = self.state()
        self.assertNotEqual(accepted, initial)
        self.command("cm_undo")
        dock.tick()
        self.assertEqual(self.state(), initial)
        self.command("cm_redo")
        dock.tick()
        self.assertEqual(self.state(), accepted)
        self.command("cm_undo")
        dock.tick()
        self.move(10, True, early=early)
        self.assertEqual(self.state(), initial)

    def test_first_short_legal_retry_and_undo(self):
        self.exercise(early=True)

    def test_late_rollback_legal_retry_and_undo(self):
        with patch.object(stock_move.MoveSession, "assess_final", return_value=([], "unsupported")) as trial:
            self.exercise(early=False)
            self.assertEqual(trial.call_count, 2)

    def test_unconfirmed_remap_extracts_both(self):
        def unconfirmed(cell):
            self.assertNotEqual(cell.layout(), self.layout)
            return None

        with patch.object(self.ed.base, "after_rollback", side_effect=unconfirmed) as remap:
            self.move(10, True, early=True, fallback=True)
            remap.assert_called_once()

    def test_remap_matches_fresh_trial(self):
        self.shapes.insert(B(-9000, 6000, -3000, 8000))
        self.ed.refresh()
        dock.snap.checked = False
        initial = self.state()
        for start, destination, expected in (
                ((-12, 0), (-12.5, 0), ""),
                ((-12, 0), (5, 0), "M1.S1"),
                ((-12, 0), (10, 0), "SHORT"),
                ((-6, 7), (-6.5, 7), ""),
                ((-6, 7), (10, 7), "SHORT")):
            with self.subTest(start=start, destination=destination):
                self.mode("select")
                self.mouse(*start)
                self.assertEqual(self.view.selection_size(), 1)
                self.mode("move")
                self.mouse(*start)
                self.mouse(*destination, click=False)
                move = stock_preview.hooks.move
                _, units, changes, edits = move.final
                reference, _ = stock_candidate.assess(
                    self.ed, units, changes, edits, stock_move._ownership, final=True)
                self.assertEqual(reference[0].rule if reference else "", expected)
                base = self.ed.base
                with patch.object(editor, "snapshot", wraps=editor.snapshot) as extract:
                    self.assertEqual(move.assess_final(), (reference, ""))
                    extract.assert_called_once()
                self.assertIs(self.ed.base, base)
                self.assertEqual(self.state(), initial)
                self.view.cancel()
                window.cm_unselect_all()
                settle()

    def test_only_record_ids_may_change(self):
        # Retain duplicate terms even when the merged polygon is unchanged.
        extra = B(-15000, 5000, -9000, 9000)
        editor.put(self.top, "A", {"M1": R(extra)})
        original = editor.snapshot(self.top, None)
        self.assertEqual(len(original.anchors), 5)
        self.assertEqual(len(set(original.anchors)), 4)
        self.assertIs(original.after_rollback(self.top), original)
        duplicate = next(s for s in self.shapes.each() if s.bbox() == extra)
        duplicate.set_property(editor.NET, editor.PREFIX + "B")
        self.assertIsNone(original.after_rollback(self.top))
        duplicate.delete()
        self.assertIsNone(original.after_rollback(self.top))
        single = editor.snapshot(self.top, None)
        self.shapes.insert(extra)
        self.assertTrue(single.matches(self.top, editor.anchors(self.top, None)))
        self.assertIsNone(single.after_rollback(self.top))

    def test_instance_multiplicity_and_cell_indices(self):
        child = self.layout.create_cell("UNIT")
        array = pya.CellInstArray(child.cell_index(), T(0, 30000))
        instance = self.top.insert(array)
        original = editor.snapshot(self.top, None)
        second = self.top.insert(array)
        self.assertIsNone(original.after_rollback(self.top))
        second.delete()
        instance.transform(T(0, 1))
        self.assertIsNone(original.after_rollback(self.top))
        instance.transform(T(0, -1))
        instance.set_property(122, "pg1:x1:block")
        self.assertIsNone(original.after_rollback(self.top))
        other = pya.Layout()
        other.create_cell("OFFSET")
        clone = other.create_cell("PAIR")
        clone.copy_tree(self.top)
        self.assertIsNone(editor.snapshot(self.top, None).after_rollback(clone))

    def test_old_index_survives_recycled_slots(self):
        first = self.shapes.insert(B(-5000, -7000, -3000, -5000))
        second = self.shapes.insert(B(3000, -7000, 5000, -5000))
        old = editor.snapshot(self.top, None)
        first.transform(T(8000, 0))
        second.transform(T(-8000, 0))
        new = old.after_rollback(self.top)
        self.assertIsNotNone(new)
        self.assertIsNot(new, old)
        self.assertIsNot(new._cache, old._cache)
        self.assertTrue(new.matches(self.top, old.anchors, identities=True))
        self.assertFalse(old.matches(self.top, old.anchors, identities=True))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RollbackRefresh)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Rollback refresh tests failed")
