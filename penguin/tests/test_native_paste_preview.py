# SPDX-License-Identifier: GPL-3.0-or-later
"""Preview direct clipboard placements using real offscreen Qt gestures."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_native_paste as paste
from test_native_paste import gui, qt, window


class Preview(paste.Predicate):
    def can_defer_paste(self, cv):
        self.events.append("check")
        return super().can_defer_paste(cv)

    def preview_paste(self, cv, layers, shapes):
        self.events.append("preview")
        view = window.current_view()
        self.valid &= (cv == view.active_cellview() and len(layers) == len(shapes)
                       and all(s.is_valid() and s.cell is None for s in shapes))
        self.previews.append((view.is_transacting(), list(layers), list(map(paste.value, shapes))))
        self.positions.append([s.bbox().dup() for s in shapes])
        if self.fail:
            self.fail = False
            raise ValueError("injected paste preview failure")

    def end_paste_preview(self, cv):
        self.events.append("end")
        self.valid &= cv.is_valid()

    def veto_paste(self, cv, layers, shapes):
        self.events.append("veto")
        return super().veto_paste(cv, layers, shapes)


class NativePastePreview(unittest.TestCase):
    state, mouse, key = gui.StockGui.state, gui.StockGui.mouse, gui.StockGui.key
    mode, command = gui.StockGui.mode, gui.StockGui.command
    select_left, begin_interactive = gui.StockGui.select_left, gui.StockGui.begin_interactive
    stage, unchanged = paste.NativePaste.stage, paste.NativePaste.unchanged
    add, stop_observing = paste.NativePaste.add, paste.NativePaste.stop_observing

    @classmethod
    def setUpClass(cls):
        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="paste-preview-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()
        cls.hook = Preview()
        cls.hook.register("test.native.paste.preview")

    def setUp(self):
        self.hook.events, self.hook.previews, self.hook.positions = [], [], []
        self.hook.valid, self.hook.fail = True, False
        paste.NativePaste.setUp(self)

    def finished(self):
        self.assertTrue(self.hook.valid)
        self.assertEqual(self.hook.events, ["check"] + ["preview"] * len(self.hook.previews)
                         + ["check", "end", "veto"])
        self.assertTrue(self.hook.previews)
        self.assertEqual(self.hook.batches, self.hook.previews[-1:])

    def test_duplicate_repeated_motion(self):
        self.stage()
        self.assertEqual(self.hook.positions[0], [pya.Box(-15000, -2000, -9000, 2000)])
        for x, y in [(0, 6), (12, 0), (0, 6)]:
            self.mouse(x, y, click=False)
            self.assertEqual(self.hook.positions[-1], [pya.Box(-3000, -2000, 3000, 2000).moved(x*1000, y*1000)])
            self.assertFalse(self.hook.batches)
            self.unchanged()
        self.key(qt.Key_Return)
        self.finished()
        self.unchanged()
        self.assertEqual(self.view.selection_size(), 1)

    def test_accepted_paste(self):
        paste.NativePaste.test_accept(self)
        self.finished()

    def test_rotation_enter(self):
        paste.NativePaste.test_right_click_enter(self)
        self.finished()
        self.assertEqual(self.hook.positions[-1], [pya.Box(-2000, 3000, 2000, 9000)])

    def test_two_layers_and_properties(self):
        paste.NativePaste.test_two_layers(self)
        self.finished()

    def test_numeric_placement_checks_actual_target(self):
        paste.NativePaste.test_toolbar(self)
        self.assertEqual(self.hook.events[-3:], ["check", "end", "veto"])
        self.assertNotEqual(self.hook.previews[-1], self.hook.batches[0])

    def test_cancel_retry(self):
        self.stage(False)
        self.mouse(0, 6, click=False)
        self.key(qt.Key_Escape)
        self.assertEqual(self.hook.events[-1], "end")
        self.assertEqual(self.hook.events.count("end"), 1)
        self.assertFalse(self.hook.batches)
        self.unchanged()
        self.stage()
        self.mode("box")
        self.assertEqual(self.hook.events.count("end"), 2)
        self.assertFalse(self.hook.batches)
        self.unchanged()

    def test_disabled_during_drag(self):
        paste.NativePaste.test_disabled_during_drag(self)
        self.assertEqual(self.hook.events[-2:], ["check", "end"])
        self.assertEqual(self.hook.events.count("end"), 1)

    def test_invalidated_destination(self):
        paste.NativePaste.test_cell_switch(self)
        self.assertEqual(self.hook.events.count("end"), 1)
        self.assertEqual(self.hook.events[-1], "end")

    def test_close_pending_view(self):
        paste.NativePaste.test_close_pending_view(self)
        self.assertEqual(self.hook.events.count("end"), 1)
        self.assertEqual(self.hook.events[-1], "end")

    def test_late_guard(self):
        paste.NativePaste.test_late_guard(self)
        self.finished()

    def test_guard_detached(self):
        self.stage()
        self.ed.guard.detach()
        self.watch.detach()
        self.mouse(0, 6, click=False)
        self.key(qt.Key_Return)
        self.assertEqual(self.hook.events.count("end"), 1)
        self.assertEqual(self.hook.events[-1], "end")
        self.assertFalse(self.hook.batches)
        self.unchanged()

    def test_replaced_observer(self):
        events = []

        class Observer(pya.EditorHooks):
            def can_defer_paste(self, cv):
                return True

            def preview_paste(self, cv, layers, shapes):
                events.append("preview")

            def end_paste_preview(self, cv):
                events.append("end")

            def veto_paste(self, cv, layers, shapes):
                events.append("veto")
                return False

        observer = Observer()
        observer.register("test.native.paste.other")
        self.stage()
        self.hook.reject = False
        self.mouse(0, 6, click=False)
        self.assertIn("preview", events)
        pya.EditorHooks().register("test.native.paste.other")
        self.assertTrue(observer._destroyed())
        events.clear()
        self.mouse(2, 6)
        self.assertFalse(events)
        self.assertEqual(self.hook.events.count("end"), 1)
        self.unchanged()

    def test_plain(self):
        paste.NativePaste.test_plain(self)
        self.assertEqual(self.hook.events, ["check", "check", "veto"])

    def test_unguarded(self):
        paste.NativePaste.test_unguarded(self)
        self.assertFalse(self.hook.events)

    def test_preview_error_does_not_skip_veto(self):
        self.stage()
        self.hook.fail = True
        with tempfile.TemporaryFile() as log:
            saved = os.dup(2)
            try:
                os.dup2(log.fileno(), 2)
                self.mouse(0, 6, click=False)
            finally:
                os.dup2(saved, 2)
                os.close(saved)
            log.seek(0)
            diagnostic = log.read().decode()
        self.assertEqual([s for s in diagnostic.splitlines() if s.startswith("ERROR:")],
                         ["ERROR: ValueError: injected paste preview failure in EditorHooks.preview_paste"], diagnostic)
        self.mouse(12, 0)
        self.finished()
        self.unchanged()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativePastePreview)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native Paste preview failed")
