# SPDX-License-Identifier: GPL-3.0-or-later
"""Drive final stock shape callbacks with offscreen Qt canvas events."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from test_move_veto import Witness


def snapshot(shapes):
    return sorted((str(s), s.prop_id) for s in shapes)


class Observer(pya.EditorHooks):
    def begin_create_shapes(self, cv, layer):
        self.events.append("begin")
        self.target = cv.cell_index, layer.layer_index()

    def create_shape(self, shape, view_trans):
        self.previews.append(str(shape))

    def commit_shapes(self):
        self.events.append("commit")

    def end_create_shapes(self):
        self.events.append("end")
        self.rollback = self.shape_rolled_back()
        if self.throw_end:
            raise ValueError("injected end failure")


class Predicate(Observer):
    def constrain(self, tool, target, grid, shape, view_trans):
        if self.correct and tool == "box" and target.x == 10:
            return pya.DVector(-0.5, 0)
        return pya.DVector()

    def veto_shapes(self, cv, layer_index, removed, added):
        self.events.append("veto")
        self.final = cv.cell_index, layer_index
        self.boxes = [s.bbox() for s in added]
        self.originals = all(s.is_valid() and s.cell == cv.cell and s.layer == layer_index for s in removed)
        self.temporary = all(s.is_valid() and s.cell is None for s in added)
        self.removed, self.added = snapshot(removed), snapshot(added)
        if self.throw:
            raise ValueError("injected shape failure")
        return self.reject


class NativeShapes(unittest.TestCase):
    state, mouse = gui.StockGui.state, gui.StockGui.mouse
    mode, command = gui.StockGui.mode, gui.StockGui.command

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="native-shapes-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()
        cls.check, cls.observer = Predicate(), Observer()
        cls.check.register("test.shape.predicate")
        cls.observer.register("test.shape.observer")

    def setUp(self):
        gui.StockGui.setUp(self)
        self.addCleanup(self.view.set_config, "combine-mode", "add")
        self.view.set_config("combine-mode", "add")
        self.check.throw = self.check.correct = False
        self.check.reject = True
        self.reset_events()

    def reset_events(self):
        for hook in self.check, self.observer:
            hook.events, hook.previews = [], []
            hook.rollback, hook.throw_end = None, False

    def assert_rollback(self, expected):
        for hook in self.check, self.observer:
            self.assertIs(hook.rollback, expected)
            self.assertFalse(hook.shape_rolled_back())  # Outside end_create_shapes.

    def draw(self, tool, end=10):
        if tool == "box":
            self.mouse(-10, -1)
            y = 1
        elif tool == "path":
            self.mouse(-10, 0)
            y = 0
        else:
            self.mouse(-10, -1)
            self.mouse(-10, 1)
            self.mouse(end, 1)
            y = -1
        self.mouse(end, y, click=False)
        self.assertEqual(self.check.events, ["begin"])
        self.mouse(end, y, double=tool != "box")
        self.assertFalse(self.view.is_transacting())
        self.assertTrue(self.check.previews)
        self.assertEqual(self.check.previews, self.observer.previews)

    def pair(self, tool, operation="add"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.view.save_as(self.view.active_cellview_index, str(Path(tmp.name) / "before.gds"), pya.SaveLayoutOptions())
        self.view.clear_transactions()
        self.view.set_config("combine-mode", operation)
        self.mode(tool)
        # Exercise a native veto independently of the electrical rules.
        self.ed.protect = False
        before = snapshot(self.shapes.each())
        witness = Witness()
        witness.watch(self.top.layout())
        self.addCleanup(witness.detach)
        self.assertFalse(self.view.is_dirty())
        self.view.on_geometry_changed += witness.changed
        try:
            self.draw(tool)
        finally:
            self.view.on_geometry_changed -= witness.changed
        self.assertFalse(self.view.is_dirty() or self.cv.is_dirty() or gui.window.manager().has_undo())
        self.assertEqual(self.check.events, ["begin", "veto", "end"])
        self.assertEqual(self.observer.events, ["begin", "end"])
        self.assert_rollback(False)
        self.assertEqual(witness.counts(), (0, 0, 0))
        self.assertEqual(snapshot(self.shapes.each()), before)
        self.assertEqual(self.check.target, self.check.final)
        self.assertEqual(self.check.final, (self.top.cell_index(), self.view.current_layer.current().layer_index()))
        self.assertTrue(self.check.originals and self.check.temporary)
        self.assertEqual(self.check.removed, [] if operation == "add" else before)
        added = self.check.added
        if operation == "diff":
            self.assertEqual(sorted(pid for _, pid in added), sorted([0] + [pid for _, pid in before]))
        self.view.cancel()  # Drop the rejected drawing.
        self.reset_events()
        self.check.reject = False
        self.draw(tool)
        self.assertEqual(self.check.events, ["begin", "veto", "commit", "end"])
        self.assertEqual(self.observer.events, ["begin", "commit", "end"])
        self.assert_rollback(False)
        self.assertEqual(self.check.added, added)
        self.assertEqual(witness.counts(), (1, 0, 1))
        expected = sorted(added + (before if operation == "add" else []))
        self.assertEqual(snapshot(self.shapes.each()), expected)
        self.command("cm_undo")
        self.assertEqual(snapshot(self.shapes.each()), before)
        self.command("cm_redo")
        self.assertEqual(snapshot(self.shapes.each()), expected)

    def test_box(self):
        self.check.correct = True
        self.pair("box")
        self.assertEqual(self.check.boxes, [pya.Box(-10000, -1000, 9500, 1000)])

    def test_path(self):
        self.pair("path")

    def test_polygon(self):
        self.pair("polygon")

    def test_merge(self):
        self.pair("box", "merge")

    def test_erase(self):
        self.pair("box", "erase")

    def test_diff(self):
        self.pair("box", "diff")

    def test_mask(self):
        self.pair("box", "mask")

    def test_erase_all(self):
        self.view.set_config("combine-mode", "erase")
        self.mode("box")
        self.mouse(-16, -3)
        self.mouse(16, 3)
        self.assertEqual(self.check.events, ["begin", "veto", "end"])
        self.assertEqual(self.check.added, [])
        self.assertEqual(self.check.removed, snapshot(self.shapes.each()))
        self.assertEqual(self.state(), self.original)

    def test_unwatched(self):
        self.ed.guard.detach()
        self.mode("box")
        self.draw("box", 0)
        self.assertEqual(self.check.events, ["begin", "commit", "end"])
        self.assertNotEqual(self.state(), self.original)

    def draw_with_error(self, expected):
        with tempfile.TemporaryFile() as log:
            saved = os.dup(2)
            try:
                os.dup2(log.fileno(), 2)
                self.draw("box")
            finally:
                os.dup2(saved, 2)
                os.close(saved)
            log.seek(0)
            diagnostic = log.read().decode()
        self.assertEqual([s for s in diagnostic.splitlines() if s.startswith("ERROR:")],
                         ["ERROR: ValueError: " + expected], diagnostic)

    def test_exception_keeps_guard(self):
        self.mode("box")
        self.check.throw = True
        self.draw_with_error("injected shape failure in EditorHooks.veto_shapes")
        # The guard rolled the transaction back, so there is no commit.
        self.assertEqual(self.check.events, ["begin", "veto", "end"])
        self.assert_rollback(True)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertIn("Short", self.ed.rejected)
        self.assertEqual(self.state(), self.original)

    def test_rollback_scope(self):
        self.mode("box")
        self.check.reject = False
        self.check.throw_end = True
        self.draw_with_error("injected end failure in EditorHooks.end_create_shapes")
        self.assert_rollback(True)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)

        self.reset_events()
        self.mouse(0, 1)  # Retry the same box, stopping short of B.
        self.assertEqual(self.check.events, ["begin", "veto", "commit", "end"])
        self.assert_rollback(False)
        self.assertNotEqual(self.state(), self.original)
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)

        self.reset_events()
        self.view.set_config("combine-mode", "erase")
        self.mode("box")
        self.mouse(-2, 5)
        self.mouse(2, 9)
        self.assertEqual((self.check.removed, self.check.added), ([], []))
        self.assertEqual(self.check.events, ["begin", "veto", "commit", "end"])
        self.assert_rollback(False)
        self.assertEqual(self.state(), self.original)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativeShapes)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native shape tests failed")
