# SPDX-License-Identifier: GPL-3.0-or-later
"""Transaction-local before-images. Count distinct live copies, not elapsed time."""
import unittest
from unittest.mock import patch

import pya
from penguin import editor

window = pya.MainWindow.instance()


class Capture(pya.EditorCheck):
    def __init__(self, layout):
        super().__init__()
        self.source = layout
        self.watch(layout)

    def before_edit(self):
        self.capture_layout(self.source)

    def validate(self, description):
        return True


class GuardSnapshots(unittest.TestCase):
    def test_roots_and_rollback(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        layout, view = cv.layout(), window.current_view()
        roots = [layout.create_cell("ROOT_" + k) for k in "ABCD"]
        cv.cell = roots[0]
        child = layout.create_cell("UNIT")
        placement = pya.CellInstArray(child.cell_index(), pya.Trans())
        roots[0].insert(placement)
        pad = pya.Region(pya.Box(-4000, -4000, 4000, 4000))
        editor.put(child, "A", {"M1": pad})
        editor.put(roots[1], "Y", {"M2": pad})
        landing = editor.snapshot(child, None).via(pya.Point())
        guards = []
        for root in roots:
            ed = editor.Editor(view, root)
            self.addCleanup(ed.close)
            guards.append(ed.guard)

        def start():
            with patch.object(editor, "_trial_layout", side_effect=AssertionError("extra Python copy")):
                view.transaction("same description")
            copies = [guard.before_layout() for guard in guards]
            self.assertEqual(len({id(copy) for copy in copies}), 1)
            self.assertTrue(copies[0]._is_const_object())
            self.assertIsNot(copies[0], layout)
            return copies[0]

        def released(copy):
            self.assertTrue(copy._destroyed())
            self.assertTrue(all(g.before_layout() is None for g in guards))

        for finish in (view.commit, view.cancel_transaction):
            before = start()
            finish()
            released(before)

        before = start()
        roots[1].insert(placement)
        editor.put(child, "A", landing)
        self.assertEqual(before.cell(roots[1].cell_index()).child_cells(), 0)
        view.commit()
        released(before)
        self.assertTrue(all(g.vetoed for g in guards))
        self.assertFalse(list(roots[1].each_inst()))
        self.assertEqual(editor.snapshot(roots[1], None).probe("M2", pya.Point()), {"Y"})

        # Neither endpoint has a shared edge if the definition moves entirely
        # to B. A simultaneous edit must still be rejected by A.
        before = start()
        roots[0].clear_insts()
        roots[1].insert(placement)
        editor.put(child, "A", landing)
        view.commit()
        released(before)
        self.assertTrue(guards[0].rejected)
        self.assertEqual(roots[0].child_cells(), 1)
        self.assertEqual(roots[1].child_cells(), 0)

        before = start()
        editor.put(child, "A", landing)
        with patch.object(editor, "_check_callers", wraps=editor._check_callers) as check:
            view.commit()
        self.assertEqual([call.args[0] for call in check.call_args_list], roots)
        released(before)
        self.assertFalse(any(g.vetoed for g in guards))
        before = start()
        layer = layout.find_layer(*editor.LAYERS["M2"])
        self.assertFalse(before.cell(child.cell_index()).shapes(layer).is_empty())
        view.cancel_transaction()
        released(before)

    def test_reentrant_prepare(self):
        manager = pya.Manager()
        layout = pya.Layout(True, manager)
        top = layout.create_cell("TOP")
        shapes = top.shapes(layout.layer(1, 0))

        class Nested(Capture):
            error = ""

            def before_edit(self):
                super().before_edit()
                if not self.error:
                    self.borrowed = self.before_layout()
                    try:
                        manager.transaction("recursive")
                    except RuntimeError as exc:
                        self.error = str(exc)

        nested = Nested(layout)
        self.addCleanup(nested.detach)
        peer = Capture(layout)
        self.addCleanup(peer.detach)
        manager.transaction("outer")
        self.assertIn("while preparing an edit", nested.error)
        self.assertIsNone(nested.before_layout())
        self.assertIsNone(peer.before_layout())
        shapes.insert(pya.Box(0, 0, 40, 40))
        manager.commit()
        self.assertTrue(shapes.is_empty())
        self.assertFalse(manager.has_undo())
        self.assertTrue(nested.borrowed._destroyed())
        manager.transaction("retry")
        copy = nested.before_layout()
        self.assertIs(copy, peer.before_layout())
        shapes.insert(pya.Box(0, 0, 40, 40))
        manager.commit()
        self.assertTrue(copy._destroyed())
        self.assertFalse(shapes.is_empty())
        manager.undo()
        self.assertTrue(shapes.is_empty())

    def test_detach_and_throw(self):
        manager = pya.Manager()
        layout = pya.Layout(True, manager)
        top = layout.create_cell("TOP")
        shapes = top.shapes(layout.layer(1, 0))

        class Throwing(Capture):
            fail = True

            def before_edit(self):
                super().before_edit()
                if self.fail:
                    self.borrowed = self.before_layout()
                    self.detach()
                    raise RuntimeError("detached during preparation")

        first, observer = Capture(layout), Throwing(layout)
        self.addCleanup(first.detach)
        self.addCleanup(observer.detach)
        with self.assertRaisesRegex(RuntimeError, "detached during preparation"):
            manager.transaction("abort")
        self.assertTrue(observer.borrowed._destroyed())
        self.assertIsNone(first.before_layout())
        self.assertIsNone(observer.before_layout())
        observer.watch(layout)
        observer.fail = False
        with self.assertRaises(RuntimeError):
            observer.capture_layout(layout)
        manager.transaction("retry")
        copy = first.before_layout()
        self.assertIs(copy, observer.before_layout())
        shapes.insert(pya.Box(0, 0, 40, 40))
        manager.commit()
        self.assertTrue(copy._destroyed())
        self.assertFalse(shapes.is_empty())

    def test_history_snapshot_lifetime(self):
        manager = pya.Manager()
        layout = pya.Layout(True, manager)
        top = layout.create_cell("TOP")
        layer = layout.layer(1, 0)
        shapes = top.shapes(layer)
        events = []

        class Observer(Capture):
            inject = None

            def history(self, before, undo):
                if before:
                    self.capture_layout(layout)
                copy = self.before_layout()
                events.append((copy, before, undo, copy.cell(0).shapes(layer).size(), shapes.size()))
                if self.inject == before:
                    shapes.insert(pya.Box(100, 0, 140, 40))
                return True

        first, last = Observer(layout), Observer(layout)
        self.addCleanup(first.detach)
        self.addCleanup(last.detach)
        manager.transaction("original")
        shapes.insert(pya.Box(0, 0, 40, 40))
        manager.commit()
        for undo in (True, False):
            replay = manager.undo if undo else manager.redo
            for phase in (True, False, None):
                events.clear()
                last.inject = phase
                replay()
                copy = events[0][0]
                self.assertTrue(all(e[0] is copy and e[2] == undo and e[3] == int(undo) for e in events))
                self.assertEqual(len(events), 2 if phase is True else 4)
                self.assertTrue(copy._destroyed())
                self.assertIsNone(first.before_layout())
                self.assertIsNone(last.before_layout())
                accepted = phase is None
                self.assertEqual(shapes.size(), int(undo != accepted))
                self.assertEqual(manager.has_undo(), undo != accepted)
                self.assertEqual(manager.has_redo(), undo == accepted)

    def test_manager_teardown(self):
        manager = pya.Manager()
        layout = pya.Layout(True, manager)
        guard = Capture(layout)
        self.addCleanup(guard.detach)
        manager.transaction("abandoned")
        copy = guard.before_layout()
        manager._destroy()
        self.assertTrue(copy._destroyed())
        self.assertIsNone(guard.before_layout())

    def test_manager_and_layout_isolation(self):
        first, second = pya.Manager(), pya.Manager()
        a, b, c = (pya.Layout(True, m) for m in (first, first, second))
        for layout, name in zip((a, b, c), "ABC"):
            layout.create_cell(name)
        guards = [Capture(layout) for layout in (a, a, b, c)]
        for guard in guards:
            self.addCleanup(guard.detach)
        first.transaction("outer")
        x, y, z, inactive = [g.before_layout() for g in guards]
        self.assertIsNone(inactive)
        self.assertIs(x, y)
        self.assertIsNot(x, z)
        self.assertEqual((x.cell(0).name, z.cell(0).name), ("A", "B"))
        second.transaction("independent")
        other = guards[3].before_layout()
        self.assertEqual(other.cell(0).name, "C")
        guards[0].detach()
        self.assertIsNone(guards[0].before_layout())
        self.assertFalse(y._destroyed())
        second.commit()
        self.assertTrue(other._destroyed())
        self.assertFalse(y._destroyed())
        first.commit()
        self.assertTrue(y._destroyed() and z._destroyed())
        with self.assertRaises(RuntimeError):
            guards[1].capture_layout(a)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GuardSnapshots)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Transaction snapshot isolation failed")
