# SPDX-License-Identifier: GPL-3.0-or-later
"""Check native Move/Partial callback isolation with real offscreen Qt inputs."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui


class Observer(pya.EditorHooks):
    def begin_edit(self, cv):
        self.batches, self.events = [], []

    def begin_edits(self):
        self.batch = []

    def modified(self, obj, candidate, view_trans):
        self.batch.append(str(candidate.polygon))

    def transformed(self, obj, applied, view_trans):
        self.batch.append(str(obj.shape.polygon.transformed(applied)))

    def end_edits(self):
        self.batches.append(sorted(self.batch))

    def commit_edit(self):
        self.events.append("commit")

    def end_edit(self):
        self.events.append("end")


class Predicate(Observer):
    reject = True
    throw = False

    def veto_move(self, tool):
        self.events.append(tool)
        if self.throw:
            raise ValueError("injected preflight failure")
        return self.reject


class NativePreflight(unittest.TestCase):
    setUp, state, mouse = gui.StockGui.setUp, gui.StockGui.state, gui.StockGui.mouse
    select_left, mode, command = gui.StockGui.select_left, gui.StockGui.mode, gui.StockGui.command
    key = gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="native-preflight-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()
        cls.predicate, cls.observer = Predicate(), Observer()
        cls.predicate.register("test.preflight.predicate")
        cls.observer.register("test.preflight.observer")

    def add(self, x, y):
        qt, event = gui.qt, pya.QEvent
        p = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(p.x / scale), self.canvas.height - 1 - round(p.y / scale))
        for kind, btn, held in [(event.MouseMove, qt.NoButton, qt.NoButton),
                                (event.MouseButtonPress, qt.LeftButton, qt.LeftButton),
                                (event.MouseButtonRelease, qt.LeftButton, qt.NoButton)]:
            gui.app.sendEvent(self.canvas, pya.QMouseEvent(kind, pos, btn, held, qt.ShiftModifier))
            gui.settle()

    def pair(self, tool, reject):
        check, observer = self.predicate, self.observer
        check.reject = reject
        before = [str(s) for s in self.shapes.each()]
        if tool == "partial":
            self.mode("partial")
            self.add(-12, 2)
            self.add(12, 2)
            self.mouse(-12, 2)
        else:
            self.select_left()
            self.add(12, 0)
            self.mode("move")
            self.mouse(-12, 0)
        self.assertEqual(self.view.selection_size(), 2)
        selection = self.view.selection_bbox()
        self.mouse(-12, 6)
        self.assertFalse(self.view.is_transacting())
        self.assertTrue(observer.batches)
        self.assertEqual(check.batches[:-1], observer.batches)
        self.assertEqual(len(check.batches[-1]), 2)
        self.assertEqual(check.events, [tool] + observer.events)
        if reject:
            self.assertEqual(observer.events, ["end"])
            self.assertEqual(self.view.selection_size(), 2)
            self.assertEqual(self.view.selection_bbox(), selection)
            self.assertEqual(before, [str(s) for s in self.shapes.each()])
        else:
            self.assertEqual(observer.events, ["commit", "end"])
            self.assertNotEqual(self.state(), self.original)
            self.assertEqual(check.batches[-1], sorted(str(s.polygon) for s in self.shapes.each()))
            self.command("cm_undo")
            self.assertEqual(self.state(), self.original)
            self.command("cm_redo")
            self.assertEqual(check.batches[-1], sorted(str(s.polygon) for s in self.shapes.each()))
        gui.record(tool=tool, reject=reject, final=check.batches[-1], predicate=check.events,
                   observer=observer.events, hover_batches=len(observer.batches))

    def test_move_veto(self):
        self.pair("move", True)

    def test_partial_veto(self):
        self.pair("partial", True)

    def test_move_accepted(self):
        self.pair("move", False)

    def test_partial_accepted(self):
        self.pair("partial", False)

    def test_autoselection_is_temporary(self):
        self.predicate.reject = True
        self.mode("move")
        self.assertFalse(self.view.has_selection())
        self.mouse(-12, 0)
        self.assertEqual(self.view.selection_size(), 1)
        self.mouse(-12, 6)
        self.assertEqual(self.predicate.events, ["move", "end"])
        self.assertEqual(self.state(), self.original)
        # The refused object stays on the pointer until Esc or a legal click.
        self.assertEqual(self.view.selection_size(), 1)
        self.key(gui.qt.Key_Escape)
        self.assertFalse(self.view.has_selection())
        self.assertEqual(self.state(), self.original)
        self.mouse(-12, 6, click=False)
        self.assertEqual(self.state(), self.original)

        self.mode("move")  # Esc also leaves the tool.
        self.mouse(-12, 0)
        self.mouse(-12, 6)
        self.assertEqual(self.view.selection_size(), 1)
        self.predicate.reject = False
        self.mouse(-12, 7)
        self.assertEqual(self.predicate.events, ["move", "commit", "end"])
        self.assertFalse(self.view.has_selection())
        self.assertNotEqual(self.state(), self.original)
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)

    def test_unwatched_layout(self):
        self.ed.guard.detach()
        self.predicate.reject = True
        self.select_left()
        self.mode("move")
        self.mouse(-12, 0)
        self.mouse(-12, 6)
        self.assertEqual(self.predicate.batches, self.observer.batches)
        self.assertEqual(self.predicate.events, ["commit", "end"])
        self.assertNotEqual(self.state(), self.original)

    def test_predicate_exception_keeps_guard(self):
        self.select_left()
        self.mode("move")
        self.mouse(-12, 0)
        self.predicate.throw = True
        # The native callback logs the intentional exception on stderr.
        # Match that single diagnostic and fail on any other native error.
        with tempfile.TemporaryFile() as log:
            saved = os.dup(2)
            try:
                os.dup2(log.fileno(), 2)
                self.mouse(10, 0)
            finally:
                self.predicate.throw = False
                os.dup2(saved, 2)
                os.close(saved)
            log.seek(0)
            diagnostic = log.read().decode()
        self.assertEqual([s for s in diagnostic.splitlines() if s.startswith("ERROR:")],
                         ["ERROR: ValueError: injected preflight failure in EditorHooks.veto_move"], diagnostic)
        self.assertEqual(self.predicate.events, ["move", "commit", "end"])
        self.assertTrue(self.ed.guard.vetoed)
        self.assertIn("Short", self.ed.rejected)
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.view.is_transacting())
        gui.record(expected_exception=diagnostic, rejected=self.ed.rejected)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativePreflight)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native preflight tests failed")
