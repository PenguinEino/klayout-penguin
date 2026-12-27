# SPDX-License-Identifier: GPL-3.0-or-later
"""A rejected Path, Polygon or Box stays on the canvas until it is legal or cancelled."""
from contextlib import ExitStack
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import pya
from penguin import editor, stock_click, stock_draw, stock_preview

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_move_veto import MoveVeto, gui, hooks, panel, window
import real_keys

qt = gui.qt
# Everything before the last point, a last point on net B and a legal one.
DRAWINGS = {
    "path": ([(-12, 0), (0, 0)], (12, 0), (0, 6)),
    "polygon": ([(-12, -1), (-12, 1), (0, 1)], (12, 1), (0, -1)),
    "box": ([(-12, -1)], (12, 1), (0, 1)),
}


class KeepDrawing(unittest.TestCase):
    fixture, stop_observing, state = MoveVeto.fixture, MoveVeto.stop_observing, MoveVeto.state
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        MoveVeto.setUpClass.__func__(cls)

    def setUp(self):
        self.fixture()
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS["M1"]:
            node.next()
        self.view.current_layer = node
        for key, value in (("edit-path-width", "2"), ("edit-path-ext-type", "flush"), ("combine-mode", "add"),
                           ("edit-connect-angle-mode", "any")):
            self.view.set_config(key, value)
        self.addCleanup(self.view.set_config, "combine-mode", "add")
        gui.settle()
        panel.tick()
        self.shapes = self.top.shapes(self.top.layout().layer(*editor.LAYERS["M1"]))

    def content(self):
        return sorted(str(s) for s in self.shapes.each())

    def finish(self, tool, point, how):
        if how == "enter":
            self.mouse(*point, click=False)
            self.key(qt.Key_Return)
        else:
            self.mouse(*point, double=tool != "box")

    def begin(self, tool, points):
        self.mode(tool)
        for point in points:
            self.mouse(*point)

    def rejected(self, tool, point, how, before):
        self.finish(tool, point, how)
        self.assertEqual(self.state()[:3] + self.state()[4:6], before[:3] + before[4:6], panel.status.text)
        self.assertFalse(self.view.is_transacting())
        self.assertIsNone(hooks.ed)
        self.assertFalse(hooks.markers)

    def undo(self):
        window.call_menu("cm_undo")
        gui.settle()
        panel.tick()

    def reference(self, tool, points, how, combine):
        """The same drawing without the rejected attempt."""
        self.view.set_config("combine-mode", combine)
        original = self.content()
        self.begin(tool, points[:-1])
        self.finish(tool, points[-1], how)
        result = self.content()
        self.assertNotEqual(result, original)
        self.undo()
        self.assertEqual(self.content(), original)
        return result

    def attempt(self, tool, how="double", combine="add", early=True):
        points, bad, good = DRAWINGS[tool]
        expected = self.reference(tool, [*points, good], how, combine)
        self.begin(tool, points)
        before = self.state()
        if early:
            self.rejected(tool, bad, how, before)
            self.assertEqual(self.state(), before)
            self.assertIn("Rejected", panel.status.text)
            self.assertTrue(panel.focus)
        else:
            # The earlier checks give up. The transaction guard has to reject.
            with patch.object(stock_draw, "assess", side_effect=ValueError("injected")) as check, \
                    patch.object(stock_click, "assess", return_value=None):
                self.rejected(tool, bad, how, before)
            check.assert_called_once()
            panel.tick()
            self.assertIn("Rejected", panel.status.text)
        # The next motion previews the kept points.
        self.mouse(*bad, click=False)
        self.assertIs(hooks.ed, self.ed)
        # Merging both pads into one polygon loses the net of one of them.
        self.assertIn(hooks.faults[0].rule, ("SHORT",) if combine == "add" else ("SHORT", "UNKNOWN"),
                      panel.status.text)
        self.mouse(*good, click=False)
        self.assertFalse(hooks.faults, panel.status.text)
        self.finish(tool, good, how)
        self.assertEqual(self.content(), expected, panel.status.text)
        self.assertIsNone(hooks.ed)
        # Finished: motion does not draw any more, and one step undoes it.
        self.mouse(*bad, click=False)
        self.assertIsNone(hooks.ed)
        self.undo()
        self.assertEqual(self.state()[0], before[0])

    def test_continue_after_early_veto(self):
        for tool in DRAWINGS:
            for how in ("double", "enter"):
                with self.subTest(tool=tool, how=how):
                    self.attempt(tool, how)

    def test_continue_after_transaction_guard(self):
        for tool in DRAWINGS:
            for how in ("double", "enter"):
                with self.subTest(tool=tool, how=how):
                    self.attempt(tool, how, early=False)

    def test_return_at_last_click(self):
        """The extra endpoint is part of the saved path, even after Redo."""
        self.begin("path", [(-12, 0), (0, 0)])
        shown = hooks.clean_add[-1]
        self.assertEqual(shown, ("path", pya.Path([pya.Point(-12000, 0), pya.Point()], 2000)))
        starts, _, checks = self.witness.counts()
        with patch.object(stock_draw, "assess", wraps=stock_draw.assess) as replay:
            self.key(qt.Key_Return)
            replay.assert_not_called()
        self.assertEqual((self.witness.starts, self.witness.checks), (starts + 1, checks + 1))
        saved, = (s.path for s in self.shapes.each() if s.is_path())
        self.assertEqual(saved, pya.Path([pya.Point(-12000, 0), pya.Point(), pya.Point()], 2000))
        self.assertEqual(shown[1].num_points(), 2)
        after = self.content()
        self.undo()
        self.assertFalse(any(s.is_path() for s in self.shapes.each()))
        window.cm_redo()
        self.assertEqual(self.content(), after)

    def test_tip_requires_the_same_path(self):
        a, b, c = pya.Point(-12000, 0), pya.Point(), pya.Point(0, 6000)
        shown = "path", pya.Path([a, b, c], 2000)
        points = [a, b, c, c]
        shapes = pya.Shapes()

        def matches(value, path):
            shape = shapes.insert(path)
            answer = stock_preview._same_add(self.ed, "M1", value, shape)
            self.assertEqual(shape.path, path)
            return answer

        self.assertTrue(matches(shown, pya.Path(points, 2000)))
        for path in (pya.Path([a, pya.Point(-5000, 0), b, c, c], 2000),
                     pya.Path([a, b, c, pya.Point(0, 6001)], 2000),
                     pya.Path([*points, c], 2000), pya.Path(points, 2001),
                     pya.Path(points, 2000, 1, 0), pya.Path(points, 2000, 0, 1),
                     pya.Path(points, 2000, 0, 0, True)):
            with self.subTest(path=str(path)):
                self.assertFalse(matches(shown, path))
        crossing = [a, b, c, pya.Point(-4000, 6000), pya.Point(-4000, -4000)]
        self.assertFalse(matches(("path", pya.Path(crossing, 2000)),
                                 pya.Path([*crossing, crossing[-1]], 2000)))

    def test_return_after_missed_short(self):
        """Even a falsely clean preview cannot postpone the short marker."""
        self.view.set_config("edit-connect-angle-mode", "ortho")
        expected = self.reference("path", [(-12, 0), (-4, 0)], "enter", "add")
        self.begin("path", [(-12, 0), (0, 0)])
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        with patch.object(stock_click, "assess", return_value=None):
            self.mouse(12, 0)
            path = pya.Path([pya.Point(-12000, 0), pya.Point(), pya.Point(12000, 0)], 2000)
            hooks.clean_add = self.ed.base, self.ed.mode, "M1", ("path", path)
            hooks.faults = []
            before = self.state()
            with patch.object(stock_draw, "assess", wraps=stock_draw.assess) as replay:
                self.key(qt.Key_Return)
                replay.assert_called_once()
        self.assertIn("Short: A, B", panel.status.text)
        self.assertTrue(panel.focus)
        self.assertEqual(self.state(), before)
        self.mouse(0, 6, click=False)
        self.assertEqual(list(hooks.placed), list(path.each_point()))
        self.key(qt.Key_Escape)
        self.assertFalse(panel.focus)
        self.assertTrue(window.manager().has_redo())
        window.cm_redo()
        self.assertEqual(self.content(), expected)

    def test_return_after_new_obstacle(self):
        """No mouse motion between an external change and Return."""
        self.begin("path", [(-12, 0), (0, 0)])
        self.assertIsNotNone(hooks.clean_add)
        editor.put(self.top, "C", {"M1": pya.Region(pya.Box(-5000, -1000, -2000, 1000))})
        before = self.state()
        with patch.object(stock_click, "assess", return_value=None), \
                patch.object(stock_draw, "assess", wraps=stock_draw.assess) as replay:
            self.key(qt.Key_Return)
            replay.assert_called_once()
        self.assertIn("Short: A, C", panel.status.text)
        self.assertEqual(self.state()[0], before[0])
        self.assertEqual(self.witness.starts, before[-1][0])

    def late_short(self, *, retry=False):
        """Another validator changes the destination after the first DB check."""
        before = self.state()

        class Late(pya.EditorCheck):
            def validate(check, description):
                editor.put(self.top, "C", {"M1": pya.Region(pya.Box(-5000, -1000, -2000, 1000))})
                return True

        late = Late()
        late.watch(self.top.layout())
        try:
            with patch.object(stock_draw, "assess", wraps=stock_draw.assess) as replay:
                self.key(qt.Key_Return)
                if retry:
                    replay.assert_called_once()  # The previous rollback made the extraction dirty.
                else:
                    replay.assert_not_called()
        finally:
            late.detach()
        self.assertFalse(self.view.is_transacting())
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state()[:3] + self.state()[4:6], before[:3] + before[4:6])

    def test_return_final_check_and_retry(self):
        self.view.set_config("edit-connect-angle-mode", "ortho")
        points = [(-12, 0), (0, 0)]
        expected = self.reference("path", [*points, (0, 6)], "enter", "add")
        self.begin("path", points)
        self.late_short()
        panel.tick()
        self.assertIn("Short: A, C", panel.status.text)
        self.mouse(0, 6, click=False)
        self.assertEqual(list(hooks.placed), [pya.Point(-12000, 0), pya.Point()])
        self.key(qt.Key_Return)
        self.assertEqual(self.content(), expected)
        self.assertFalse(window.manager().has_redo())

    def pending_short(self):
        self.view.set_config("edit-connect-angle-mode", "ortho")
        expected = self.reference("path", [(-12, 0), (-4, 0)], "double", "add")
        self.begin("path", [(-12, 0), (0, 0)])
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        self.late_short()
        self.assertEqual(self.ed.rejected, "Short: A, C")
        self.assertEqual(self.ed.last_fault.nets, ("A", "C"))
        self.assertFalse(panel.focus)
        return expected

    def test_escape_before_rejection(self):
        """Cancel after the DB rollback but before the dock can display the reason."""
        original, listed = self.content(), list(panel.listed)
        self.assertTrue(listed)
        expected = self.pending_short()
        real_keys.press(qt.Key_Escape)
        self.assertEqual(self.view.mode_name(), "select")
        panel.tick()
        self.assertFalse(panel.focus or self.ed.last_fault or self.ed.rejected)
        self.assertNotIn("Short: A, C", panel.status.text)
        self.assertEqual(self.content(), original)
        self.assertEqual(list(panel.listed), listed)
        self.assertTrue(window.manager().has_redo())
        window.cm_redo()
        self.assertEqual(self.content(), expected)
        self.undo()
        self.assertEqual(self.content(), original)

    def test_escape_keeps_later_rejection(self):
        """The same nets elsewhere can be rejected before Escape reaches the drawing."""
        self.keep_later_rejection(lambda: real_keys.press(qt.Key_Escape))

    def test_cancel_command_keeps_later_rejection(self):
        self.keep_later_rejection(lambda: window.call_menu("cm_cancel"))

    def keep_later_rejection(self, cancel):
        self.pending_short()
        first = self.ed.last_fault
        self.view.transaction("Another edit")
        editor.put(self.top, "C", {"M1": pya.Region(pya.Box(-13000, 7000, -11000, 9000))})
        self.view.commit()
        second = self.ed.last_fault
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(first.message, second.message)
        self.assertNotEqual(first.box, second.box)
        cancel()
        panel.tick()
        marker, = panel.focus
        self.assertEqual(marker.fault, second)
        self.assertIn(second.message, panel.status.text)

    def watch_cancel(self, callback, *, earlier=False):
        class Observer(pya.EditorHooks):
            def cancelled(check, mode):
                callback(mode)

        Observer().register("test.drawing.cancel")
        self.addCleanup(pya.EditorHooks().register, "test.drawing.cancel")
        if earlier:
            hooks.register("penguin.stock-preview")

    def test_explicit_cancel(self):
        """One notification after leaving Path, even if a listener requests Cancel again."""
        original = self.content()

        def observe(mode):
            seen.append((mode, self.view.mode_name(), hooks.shape_cancelled(self.view, mode)))
            if source == "api" and len(seen) == 1:
                window.call_menu("cm_cancel")

        self.watch_cancel(observe)
        for source, cancel in (("key", lambda: real_keys.press(qt.Key_Escape)),
                               ("action", window.menu().action("edit_menu.cancel").trigger),
                               ("api", lambda: window.call_menu("cm_cancel"))):
            with self.subTest(source=source):
                expected = self.pending_short()
                seen = []
                cancel()
                self.assertEqual(seen, [("path", "select", True)])
                self.assertFalse(hooks.shape_cancelled(self.view, "path"))
                self.assertEqual(self.view.mode_name(), "select")
                panel.tick()
                self.assertFalse(panel.focus or self.ed.rejected or self.ed.last_fault)
                self.assertNotIn("Short: A, C", panel.status.text)
                self.assertEqual(self.content(), original)
                window.cm_redo()
                self.assertEqual(self.content(), expected)
                self.undo()
                self.assertEqual(self.content(), original)

    def test_cancel_listener_starts_box(self):
        """A new operation in this same view belongs to the next command."""
        original = self.content()
        expected = self.reference("box", [(-12, -1), (-4, 1)], "double", "add")
        self.pending_short()

        def start(mode):
            self.begin("box", [(-12, -1)])
            self.mouse(-4, 1, click=False)

        self.watch_cancel(start, earlier=True)
        window.call_menu("cm_cancel")
        self.assertEqual(self.view.mode_name(), "box")
        self.assertFalse(self.ed.rejected or panel.focus)
        self.mouse(-4, 1)
        self.assertEqual(self.content(), expected)
        self.assertFalse(self.view.is_transacting())
        self.undo()
        self.assertEqual(self.content(), original)
        window.cm_redo()
        self.assertEqual(self.content(), expected)

    def test_cancel_listener_pastes(self):
        gui.StockGui.select_left(self)
        window.call_menu("cm_copy")
        self.view.clear_object_selection()
        original = self.content()
        self.pending_short()
        self.watch_cancel(lambda mode: window.call_menu("cm_paste_interactive"))
        window.cm_cancel()
        self.assertEqual(self.view.mode_name(), "move")
        self.assertEqual(self.content(), original)
        self.mouse(0, 0)
        pasted = self.content()
        self.assertEqual(len(pasted), len(original) + 1)
        self.assertFalse(self.view.is_transacting())
        self.undo()
        self.assertEqual(self.content(), original)
        window.cm_redo()
        self.assertEqual(self.content(), pasted)

    def test_cancel_listener_rejects_same_path(self):
        self.pending_short()
        first = self.ed.last_fault
        seen = []

        def reject(mode):
            self.begin("path", [(-12, 0), (0, 0)])
            self.late_short(retry=True)
            seen.append(self.ed.last_fault)

        self.watch_cancel(reject, earlier=True)
        window.cm_cancel()
        self.assertEqual(seen, [first])
        self.assertIs(self.ed.last_fault, seen[0])
        self.assertIsNot(self.ed.last_fault, first)
        self.assertEqual(self.view.mode_name(), "path")
        panel.tick()
        self.assertEqual([m.fault for m in panel.focus], seen)
        self.assertIn(first.message, panel.status.text)

    def test_listener_cancels_its_own_drawing(self):
        """A second explicit Cancel ends the new tool, even after an identical rollback."""
        original = self.content()
        seen = []

        def restart(mode):
            if seen:
                seen.append("recursive")
                return
            seen.append(mode)
            if tool == "again":
                self.begin("path", [(-12, 0), (0, 0)])
                self.late_short(retry=True)
            elif tool == "switch":
                self.mode("box")  # The first Cancel still owns the Path rejection.
            else:
                self.begin(tool, [(-12, 0)])
            seen.append((self.view.mode_name(), self.ed.rejected))
            window.call_menu("cm_cancel")
            seen.append(self.view.mode_name())

        self.watch_cancel(restart, earlier=True)
        for tool in ("path", "box", "again", "switch"):
            with self.subTest(tool=tool):
                expected = self.pending_short()
                seen.clear()
                window.cm_cancel()
                second = {"again": ("path", "Short: A, C"), "switch": ("box", "Short: A, C")}.get(tool, (tool, ""))
                self.assertEqual(seen, ["path", second, "select"])
                self.assertFalse(self.ed.rejected or self.ed.last_fault or self.view.is_transacting())
                panel.tick()
                self.assertFalse(panel.focus)
                self.assertEqual(self.content(), original)
                window.cm_redo()
                self.assertEqual(self.content(), expected)
                self.undo()
                self.assertEqual(self.content(), original)

    def test_listener_owns_its_transaction(self):
        """Cancelling a new tool cannot commit the listener's unrelated transaction."""
        original = self.content()
        previous = self.reference("path", [(-12, 0), (-4, 0)], "double", "add")
        seen = []

        def edit(mode):
            seen.append(mode)
            if len(seen) != 1:
                return
            self.view.transaction("Listener edit")
            self.shapes.insert(pya.Box(-3500, -11000, 3500, -9000))
            self.mode("box")
            window.cm_cancel()
            seen.append((self.view.mode_name(), self.view.is_transacting()))

        self.watch_cancel(edit)
        for commit in (False, True):
            with self.subTest(commit=commit):
                seen.clear()
                try:
                    window.cm_cancel()
                    self.assertEqual(seen[-1], ("select", True))
                    self.assertEqual(len(seen), 2)
                    self.assertTrue(self.view.is_transacting())
                    changed = self.content()
                    self.assertNotIn(changed, (original, previous))
                    if commit:
                        self.view.commit()
                        self.assertEqual(self.content(), changed)
                        self.assertFalse(window.manager().has_redo())
                        self.undo()
                    else:
                        self.view.cancel_transaction()
                finally:
                    if self.view.is_transacting():
                        self.view.cancel_transaction()
                self.assertEqual(self.content(), original)
                self.assertFalse(window.manager().has_undo())
                window.cm_redo()
                self.assertEqual(self.content(), changed if commit else previous)
                self.undo()
                self.assertEqual(self.content(), original)

    def test_cancel_listener_failure(self):
        original = self.content()
        expected = self.pending_short()
        seen = []

        def fail(mode):
            seen.append(mode)
            raise ValueError("Intentional Cancel observer failure")

        self.watch_cancel(fail, earlier=True)
        window.cm_cancel()
        self.assertEqual(seen, ["path"])
        self.assertFalse(self.ed.rejected or self.ed.last_fault)
        panel.tick()
        self.assertFalse(panel.focus)
        self.assertEqual(self.content(), original)
        window.cm_redo()
        self.assertEqual(self.content(), expected)
        self.undo()
        self.assertEqual(self.content(), original)

    def test_cancel_listener_opens_transaction_before_notice(self):
        """Even an empty transaction replaces the drawing's check and fault."""
        original = self.content()
        seen = []

        def edit(mode):
            self.view.transaction("Listener edit")
            seen.append((mode, self.ed.rejected))
            if kind == "reject":
                editor.put(self.top, "C", {"M1": pya.Region(pya.Box(-13000, 7000, -11000, 9000))})
            elif kind != "empty":
                self.shapes.insert(pya.Box(-11000, -1000, -3000, 1000))
                self.mode("box")
                window.cm_cancel()

        self.watch_cancel(edit, earlier=True)
        for kind in ("empty", "discard", "commit", "reject"):
            with self.subTest(kind=kind):
                previous = self.pending_short()
                first = self.ed.last_fault
                seen.clear()
                try:
                    window.cm_cancel()
                    self.assertEqual(seen, [("path", "")])
                    self.assertTrue(self.view.is_transacting())
                    changed = self.content()
                    if kind == "discard":
                        self.view.cancel_transaction()
                    else:
                        self.view.commit()
                finally:
                    if self.view.is_transacting():
                        self.view.cancel_transaction()
                second = self.ed.last_fault
                panel.tick()
                if kind == "reject":
                    self.assertEqual(first.message, second.message)
                    self.assertNotEqual(first.box, second.box)
                    self.assertEqual([m.fault for m in panel.focus], [second])
                    self.assertIn(second.message, panel.status.text)
                else:
                    self.assertFalse(second or self.ed.rejected or panel.focus)
                    self.assertNotIn(first.message, panel.status.text)
                if kind == "commit":
                    self.assertNotIn(changed, (original, previous))
                    self.assertEqual(self.content(), changed)
                    self.undo()
                self.assertEqual(self.content(), original)
                self.assertFalse(window.manager().has_undo())
                window.cm_redo()
                self.assertEqual(self.content(), changed if kind == "commit" else previous)
                self.undo()
                self.assertEqual(self.content(), original)

    def test_cancel_listener_replays_history_before_notice(self):
        original = self.content()
        previous = self.pending_short()
        seen = []

        def replay(mode):
            for command in (window.cm_redo, window.cm_undo):
                command()
                seen.append((self.content(), self.ed.rejected))

        self.watch_cancel(replay, earlier=True)
        window.cm_cancel()
        self.assertEqual(seen, [(previous, ""), (original, "")])
        panel.tick()
        self.assertFalse(panel.focus or self.ed.last_fault or self.ed.rejected)
        self.assertNotIn("Short: A, C", panel.status.text)
        self.assertTrue(window.manager().has_redo())
        self.assertFalse(window.manager().has_undo())

    def test_cancel_listener_updates_panel(self):
        """An earlier callback can run the dock before our own callback."""
        seen = []

        def update(mode):
            if switch:
                cv = window.create_layout("TR-1um", 1)
                self.addCleanup(window.close_current_view)
                cv.cell = cv.layout().create_cell("OTHER")
            panel.tick()
            seen.append((self.ed.rejected, bool(panel.focus), panel.status.text))

        self.watch_cancel(update, earlier=True)
        for switch in (False, True):
            with self.subTest(switch=switch):
                self.pending_short()
                seen.clear()
                window.cm_cancel()
                if switch:
                    self.assertNotEqual(window.current_view(), self.view)
                (reason, focused, status), = seen
                self.assertFalse(reason or focused)
                self.assertNotIn("Short: A, C", status)
                panel.tick()
                self.assertFalse(panel.focus)
                self.assertNotIn("Short: A, C", panel.status.text)

    def test_switch_to_select_keeps_rejection(self):
        self.pending_short()
        fault = self.ed.last_fault
        self.mode("select")
        panel.tick()
        self.assertEqual([m.fault for m in panel.focus], [fault])
        self.assertIn(fault.message, panel.status.text)

    def test_cancel_command_in_another_view(self):
        self.pending_short()
        fault = self.ed.last_fault
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        cv.cell = cv.layout().create_cell("OTHER")
        gui.settle()
        self.assertNotEqual(self.view, window.current_view())
        window.call_menu("cm_cancel")
        self.assertEqual(self.ed.last_fault, fault)
        self.assertEqual(self.ed.rejected, fault.message)
        panel.tick()
        self.assertFalse(panel.focus)
        self.assertIn(fault.message, panel.status.text)

    def test_escape_before_first_commit(self):
        """Closing an unfinished Path must not claim an unrelated rollback."""
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        original = self.content()
        for switch in (False, True):
            with self.subTest(switch=switch):
                self.begin("path", [(-12, 0)])
                self.view.transaction("Independent edit")
                editor.put(self.top, "D", {"M1": pya.Region(pya.Box(-13000, 7000, -11000, 9000))})
                self.view.commit()
                fault = self.ed.last_fault
                self.assertTrue(self.ed.guard.vetoed)
                self.assertEqual(fault.nets, ("A", "D"))
                self.assertIs(hooks.ed, self.ed)
                if switch:
                    self.mode("box")
                else:
                    self.view.cancel()
                self.assertIsNone(hooks.ed)
                real_keys.press(qt.Key_Escape)
                panel.tick()
                self.assertEqual([marker.fault for marker in panel.focus], [fault])
                self.assertIn(fault.message, panel.status.text)
                self.assertEqual(self.content(), original)

    def test_escape_keeps_independent_identical_short(self):
        self.pending_short()
        first = self.ed.last_fault
        self.view.transaction("Independent edit")
        self.shapes.insert(pya.Path([pya.Point(-12000, 0), pya.Point(), pya.Point()], 2000))
        editor.put(self.top, "C", {"M1": pya.Region(pya.Box(-5000, -1000, -2000, 1000))})
        self.view.commit()
        second = self.ed.last_fault
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(first, second)
        real_keys.press(qt.Key_Escape)
        panel.tick()
        marker, = panel.focus
        self.assertEqual(marker.fault, second)
        self.assertIn(second.message, panel.status.text)

    def test_escape_after_another_hooks_veto(self):
        """Another hook can reject the drawing and an earlier one can edit on close."""
        veto = False
        events = []

        class Earlier(pya.EditorHooks):
            def end_create_shapes(check):
                if veto:
                    events.append(("end", hooks.ed is self.ed))
                    # Even the name and geometry match the original drawing.
                    self.view.transaction("Create path")
                    self.shapes.insert(pya.Path([pya.Point(-12000, 0), pya.Point(), pya.Point()], 2000))
                    editor.put(self.top, "C", {"M1": pya.Region(pya.Box(-5000, -1000, -2000, 1000))})
                    self.view.commit()

        class Later(pya.EditorHooks):
            def veto_shapes(check, cv, layer, removed, added):
                if veto:
                    events.append(("veto", hooks.ed is self.ed))
                return veto

        Earlier().register("test.drawing.earlier")
        self.addCleanup(pya.EditorHooks().register, "test.drawing.earlier")
        hooks.register("penguin.stock-preview")
        Later().register("test.drawing.later")
        self.addCleanup(pya.EditorHooks().register, "test.drawing.later")

        original = self.content()
        expected = self.pending_short()
        first = self.ed.last_fault
        real_keys.press(qt.Key_Escape)
        panel.tick()
        self.assertFalse(panel.focus or self.ed.last_fault or self.ed.rejected)

        self.begin("path", [(-12, 0), (0, 0)])
        veto = True
        self.key(qt.Key_Return)
        veto = False
        self.assertEqual(events, [("veto", True), ("end", True)])
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.ed.last_fault, first)
        real_keys.press(qt.Key_Escape)
        panel.tick()
        self.assertEqual([m.fault for m in panel.focus], [first])
        self.assertIn(first.message, panel.status.text)
        self.assertEqual(self.content(), original)
        self.assertFalse(self.view.is_transacting())
        window.cm_redo()
        self.assertEqual(self.content(), expected)

    def test_escape_after_retried_rejection(self):
        expected = self.pending_short()
        self.mouse(0, 6, click=False)
        self.assertEqual(list(hooks.placed), [pya.Point(-12000, 0), pya.Point()])
        self.late_short(retry=True)
        self.assertEqual(self.ed.rejected, "Short: A, C")
        real_keys.press(qt.Key_Escape)
        panel.tick()
        self.assertFalse(panel.focus or self.ed.last_fault or self.ed.rejected)
        self.assertNotIn("Short: A, C", panel.status.text)
        window.cm_redo()
        self.assertEqual(self.content(), expected)

    def test_escape_keeps_check_errors(self):
        """A disconnected or failed check still needs attention after the drawing ends."""
        self.keep_check_errors(lambda: real_keys.press(qt.Key_Escape))

    def test_cancel_command_keeps_check_errors(self):
        self.keep_check_errors(lambda: window.call_menu("cm_cancel"))

    def keep_check_errors(self, cancel):
        expected = self.reference("path", [(-12, 0), (-4, 0)], "double", "add")
        original = self.content()
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        for reason in ("Edit check disconnected", "Cannot read layout"):
            with self.subTest(reason=reason), ExitStack() as restore:
                self.begin("path", [(-12, 0), (0, 0)])
                if reason == "Edit check disconnected":
                    self.ed.guard.detach()
                    restore.callback(self.ed.guard.watch, self.top.layout())
                else:
                    restore.enter_context(patch.object(self.ed, "read", side_effect=ValueError(reason)))
                self.key(qt.Key_Return)
                self.assertFalse(self.view.is_transacting())
                self.assertTrue(self.ed.guard.vetoed)
                self.assertEqual(self.content(), original)
                self.assertIsNone(self.ed.last_fault)
                self.assertIn(reason, self.ed.rejected)
                cancel()
                self.assertEqual(self.view.mode_name(), "select")
                self.assertIn(reason, self.ed.rejected)
                panel.tick()
                self.assertIn("Rejected · " + reason, panel.status.text)
                self.assertFalse(panel.focus)
                self.assertTrue(window.manager().has_redo())
        window.cm_redo()
        self.assertEqual(self.content(), expected)

    def test_layers_after_rejection(self):
        """Wait for input after either veto, then recompute the live segment from the kept vertices."""
        co = self.top.layout().layer(*editor.LAYERS["CO"])
        self.top.shapes(co).insert(pya.Box(3500, 4600, 4500, 5600))
        self.view.add_missing_layers()
        self.ed.refresh()
        gui.settle()
        panel.net_focus.tick(force=True)
        node = next(n for n in self.view.each_layer() if n.layer_index() == co)
        points, bad, _ = DRAWINGS["path"]
        panel.snap.checked = True
        self.addCleanup(gui.pressed.__setitem__, 0, qt.NoModifier)
        for early in (True, False):
            with self.subTest(early=early):
                node.visible = True
                self.begin("path", points)
                gui.ctrl(self.canvas, True)  # Intentionally cross the other pad.
                before = self.state()
                if early:
                    self.rejected("path", bad, "double", before)
                else:
                    with patch.object(stock_draw, "assess", side_effect=ValueError("injected")), \
                            patch.object(stock_click, "assess", return_value=None):
                        self.rejected("path", bad, "enter", before)
                    panel.tick()
                self.assertIn("Rejected", panel.status.text)
                for visible in (False, True):
                    node.visible = visible
                    gui.settle()
                    hooks.start.follow()  # The width indicator's timer can run between the two changes.
                    self.assertIsNone(hooks.ed)
                    self.assertFalse(self.view.is_transacting())
                    self.assertEqual(self.state()[0], before[0])
                gui.ctrl(self.canvas, False)
                self.mouse(0, 4.4, click=False)
                for visible in (True, False, True, False):
                    node.visible = visible
                    gui.settle()
                    expected = [pya.Point(-12000, 0), pya.Point(0, 0), pya.Point(0, 4600 if visible else 4400)]
                    trial = hooks.steer.result.path
                    self.assertEqual(list(trial.each_point()), expected, (visible, str(trial)))
                self.key(qt.Key_Return)
                path, = [s.path for s in self.shapes.each() if s.is_path()]
                self.assertEqual(list(path.each_point()), expected)
                self.undo()
                self.assertEqual(self.state()[0], before[0])

    def test_continue_boolean(self):
        for tool in DRAWINGS:
            for early in (True, False):
                with self.subTest(tool=tool, early=early):
                    self.attempt(tool, combine="merge", early=early)

    def test_angle_modes(self):
        for mode in ("ortho", "diagonal"):
            self.view.set_config("edit-connect-angle-mode", mode)
            for tool in ("path", "polygon"):
                for how in ("double", "enter"):
                    with self.subTest(mode=mode, tool=tool, how=how):
                        self.attempt(tool, how)

    def keeps_previous_point(self, tool, points, bad, good, modifier=None):
        """The rejected click must not have moved the point before it."""
        expected = self.reference(tool, [*points, good], "double", "add")
        for how in ("double", "enter"):
            with self.subTest(tool=tool, how=how):
                self.begin(tool, points)
                before = self.state()
                self.mouse(*bad, click=how == "double", double=how == "double",
                           mods=modifier or qt.NoModifier)
                if how == "enter":
                    self.key(qt.Key_Return)
                self.assertEqual(self.state()[:3], before[:3])
                self.assertIn("Rejected", panel.status.text)
                self.finish(tool, good, "double")
                self.assertEqual(self.content(), expected, panel.status.text)
                self.undo()

    def test_crossing_fixed_polygon_edges(self):
        """Reject the crossing click, then continue from the original corners."""
        corners = [(-5, -6), (5, -6), (5, 6), (0, 6)]
        for smart in (False, True):
            with self.subTest(smart=smart):
                panel.snap.checked = smart
                self.begin("polygon", corners)
                before, refused = self.state(), hooks.refusals
                self.mouse(0, -8)
                self.assertEqual(hooks.refusals, refused + 1, panel.status.text)
                self.assertEqual(self.state(), before)
                self.assertIn("crosses itself", panel.status.text)
                self.mouse(0, -2)
                self.finish("polygon", (-5, -2), "enter")
                poly, = [s.polygon for s in self.shapes.each() if s.is_polygon() and not s.polygon.is_box()]
                expected = pya.Polygon([pya.Point(x * 1000, y * 1000) for x, y in corners + [(0, -2), (-5, -2)]])
                self.assertEqual(poly, expected)
                self.undo()

    def test_crossing_temporary_closure(self):
        """The return from (0, 3) crosses the edge on y=0. A later click replaces that return."""
        corners = [(-5, -6), (5, -6), (5, 6), (-5, 6), (-5, 0), (0, 0), (0, 3), (2, 3), (2, -3), (-5, -3)]
        before, refused = self.content(), hooks.refusals
        self.begin("polygon", corners)
        self.assertEqual(hooks.refusals, refused)
        self.assertEqual(hooks.area.points, [pya.Point(x * 1000, y * 1000) for x, y in corners])
        self.key(qt.Key_Return)
        self.assertNotEqual(self.content(), before, panel.status.text)
        self.undo()
        self.assertEqual(self.content(), before)

    def test_orthogonal_rejection(self):
        """An orthogonal segment brings its own corner along."""
        editor.put(self.top, "B", {"M1": pya.Region(pya.Box(-13000, -9000, -11000, -6000))})
        gui.settle()
        panel.tick()
        self.view.set_config("edit-connect-angle-mode", "ortho")
        self.keeps_previous_point("path", [(-12, 0), (0, 0)], (-12, -8), (0, 6))

    def test_shift_rejection(self):
        """Shift for the rejected click only."""
        self.keeps_previous_point("path", [(-12, 0), (0, 0)], (12, 1), (0, 6), qt.ShiftModifier)
        self.keeps_previous_point("polygon", [(-12, -1), (-12, 1), (0, 1)], (12, -1.5), (0, -1), qt.ShiftModifier)

    def test_released_snap(self):
        """Holding Ctrl goes on for the kept drawing. Letting go ends it."""
        points, bad, good = DRAWINGS["path"]
        tracking = panel.tracking
        self.addCleanup(setattr, panel.snap, "checked", panel.snap.checked)
        self.begin("path", points)
        panel.snap.checked = True
        self.mouse(*bad, click=False)
        self.addCleanup(gui.ctrl, self.canvas, False)
        gui.ctrl(self.canvas, True)
        self.assertTrue(tracking.released)
        self.mouse(*bad, double=True)
        self.assertIn("Rejected", panel.status.text)
        self.assertTrue(tracking.released)
        self.mouse(*good, click=False)
        self.assertTrue(tracking.released)
        self.finish("path", bad, "double")
        self.assertTrue(tracking.released)
        gui.ctrl(self.canvas, False)
        self.assertFalse(tracking.released)
        self.key(qt.Key_Escape)

    def test_repeated_rejection(self):
        for tool, (points, bad, good) in DRAWINGS.items():
            with self.subTest(tool=tool):
                expected = self.reference(tool, [*points, good], "double", "add")
                self.begin(tool, points)
                before = self.state()
                for how in ("double", "enter", "double"):
                    self.rejected(tool, bad, how, before)
                self.finish(tool, good, "double")
                self.assertEqual(self.content(), expected)
                self.undo()

    def test_backspace_and_escape(self):
        points, bad, _ = DRAWINGS["path"]
        expected = self.reference("path", [(-12, 0), (-12, 8)], "double", "add")
        self.begin("path", points)
        before = self.state()
        self.rejected("path", bad, "double", before)
        self.key(qt.Key_Backspace)
        self.finish("path", (-12, 8), "double")
        self.assertEqual(self.content(), expected)
        self.undo()
        for tool, (points, bad, _) in DRAWINGS.items():
            with self.subTest(tool=tool):
                self.begin(tool, points)
                before = self.state()
                self.rejected(tool, bad, "double", before)
                window.call_menu("cm_cancel")
                gui.settle()
                self.mouse(*bad, click=False)
                self.assertIsNone(hooks.ed)
                self.assertEqual(self.state(), before)

    def test_double_click_after_backspace(self):
        """Backspace between the two halves of a double click also takes back the first one."""
        for tool, points, rest in (("path", [(-12, 0), (12, 0), (12, 5)], [(-12, 8)]),
                                   ("polygon", [(-12, -1), (-12, 1), (12, 1), (12, 5)], [(0, 1), (0, -1)])):
            with self.subTest(tool=tool):
                expected = self.reference(tool, [*points[:-2], *rest], "double", "add")
                # The click check gives up. Finishing has to reject.
                with patch.object(stock_click, "assess", return_value=None):
                    self.begin(tool, points)
                    self.key(qt.Key_Backspace)
                    pixel = self.view.viewport_trans() * pya.DPoint(*points[-1])
                    scale = self.view.viewport_width() / self.canvas.width
                    at = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
                    gui.app.sendEvent(self.canvas, pya.QMouseEvent(pya.QEvent.MouseButtonDblClick, at, qt.LeftButton,
                                                                   qt.LeftButton, qt.NoModifier))
                    gui.settle()
                self.assertIn("Rejected", panel.status.text)
                for point in rest[:-1]:
                    self.mouse(*point)
                self.finish(tool, rest[-1], "double")
                self.assertEqual(self.content(), expected, panel.status.text)
                self.undo()

    def test_undo_drops_the_drawing(self):
        """Undo takes the drawing back point by point, and only then what was there before."""
        expected = self.content()
        self.reference("box", [(-12, -1), (0, 1)], "double", "add")
        self.begin("box", [(-12, -1)])
        self.finish("box", (0, 1), "double")
        points, bad, _ = DRAWINGS["path"]
        before = self.content()
        self.begin("path", points)
        self.rejected("path", bad, "double", self.state())
        for _ in points:
            self.mouse(0, 6, click=False)
            self.assertIsNotNone(hooks.ed)  # Still drawing.
            self.undo()
            self.assertEqual(self.content(), before)
        self.mouse(0, 6, click=False)
        self.assertIsNone(hooks.ed)
        self.undo()
        self.assertEqual(self.content(), expected)
        self.mouse(0, 6, click=False)
        self.assertIsNone(hooks.ed)

    def test_empty_boolean_finishes(self):
        """An operation that changes nothing is not a rejection."""
        self.view.set_config("combine-mode", "erase")
        before = self.content()
        self.begin("box", [(-2, 5)])
        self.finish("box", (2, 9), "double")
        self.assertEqual(self.content(), before)
        self.mouse(4, 9, click=False)
        self.assertIsNone(hooks.ed)

    def test_unprotected(self):
        """Without protection the same clicks add the shape at once."""
        panel.protected.checked = False
        self.addCleanup(setattr, panel.protected, "checked", True)
        for tool, (points, bad, _) in DRAWINGS.items():
            with self.subTest(tool=tool):
                before = self.shapes.size()
                self.begin(tool, points)
                self.finish(tool, bad, "double")
                self.assertEqual(self.shapes.size(), before + 1)
                self.mouse(0, 6, click=False)
                self.assertEqual(self.shapes.size(), before + 1)
                self.undo()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(KeepDrawing)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Continuing a rejected drawing failed")
