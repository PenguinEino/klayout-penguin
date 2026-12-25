# SPDX-License-Identifier: GPL-3.0-or-later
"""Protected history, through native menu commands and direct db.Manager calls."""
import os
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stock_paste import Paste, B, P, editor, panel, verify, window
from penguin import wording

wording.language = "en"


class ManagerHistory(unittest.TestCase):
    def test_both_branches_and_unconditional_cancel(self):
        manager = pya.Manager()
        layout = pya.Layout(True, manager)
        top = layout.create_cell("DB")
        shapes = top.shapes(layout.layer(1, 0))
        events = []

        class Gate(pya.EditorCheck):
            def validate(self, description):
                return description != "cancel"

            def history(self, before, undo):
                events.append((before, undo, shapes.size()))
                return before or self.allow

        gate = Gate()
        gate.watch(layout)
        try:
            for x, name in enumerate(("one", "two", "three")):
                manager.transaction(name)
                shapes.insert(B(x*100, 0, x*100+50, 50))
                manager.commit()
            gate.allow = True
            manager.undo()
            events.clear()
            gate.allow = False
            manager.transaction("cancel")
            shapes.insert(B(500, 0, 550, 50))
            manager.commit()
            self.assertEqual(events, [])
            manager.undo()
            manager.redo()
            self.assertEqual(events, [(True, True, 2), (False, True, 1),
                                      (True, False, 2), (False, False, 3)])
            self.assertEqual((manager.transaction_for_undo(), manager.transaction_for_redo()),
                             ("two", "three"))
            self.assertEqual(shapes.size(), 2)
            gate.allow = True
            manager.redo()
            self.assertEqual(shapes.size(), 3)
            for count in (2, 1, 0):
                manager.undo()
                self.assertEqual(shapes.size(), count)
        finally:
            gate.detach()

    def test_independent_manager_during_validation(self):
        first, second = pya.Manager(), pya.Manager()
        a, b = pya.Layout(True, first), pya.Layout(True, second)
        one = a.create_cell("ONE").shapes(a.layer(1, 0))
        two = b.create_cell("TWO").shapes(b.layer(1, 0))
        box = B(0, 0, 100, 100)

        class Other(pya.EditorCheck):
            def validate(self, description):
                second.transaction("separate")
                two.insert(box)
                second.commit()
                return True

            def history(self, before, undo):
                if not before:
                    (second.undo if undo else second.redo)()
                return True

        other = Other()
        other.watch(a)
        try:
            first.transaction("outer")
            one.insert(box)
            first.commit()
            self.assertEqual((one.size(), two.size()), (1, 1))
            first.undo()
            self.assertEqual((one.size(), two.size()), (0, 0))
            first.redo()
            self.assertEqual((one.size(), two.size()), (1, 1))
        finally:
            other.detach()


class History(unittest.TestCase):
    setUpClass = classmethod(Paste.setUpClass.__func__)
    wire_paste, stop_observing = Paste.wire_paste, Paste.stop_observing
    mode, command, mouse, select_left = Paste.mode, Paste.command, Paste.mouse, Paste.select_left

    def setUp(self):
        self.wire_paste(occupied=True, immediate=True)
        self.manager = window.manager()
        self.layer = self.top.layout().find_layer(*editor.LAYERS["M1"])
        self.shapes = self.top.shapes(self.layer)

    def save_clean(self, view):
        path = self.folder / (self._testMethodName + ".gds")
        view.save_as(view.active_cellview_index, str(path), pya.SaveLayoutOptions())
        self.assertFalse(view.active_cellview().is_dirty())
        self.assertFalse(view.is_dirty())

    def saved(self, nets):
        folder = Path(os.environ.get("PENGUIN_RESULTS", self.folder))
        path = folder / (self._testMethodName + "-" + str(len(nets)) + ".gds")
        self.top.write(str(path))
        layout = pya.Layout()
        layout.read(str(path))
        restored = layout.cell(self.top.name)
        self.assertEqual(verify.revision(restored), verify.revision(self.top))
        for top in (self.top, restored):
            self.assertEqual(editor.snapshot(top, None).probe("M1", P(0, 8000)), nets)

    def state(self):
        return (verify.revision(self.top), self.manager.transaction_for_undo(),
                self.manager.transaction_for_redo(), self.view.is_transacting(),
                [str(o.shape) for o in self.view.object_selection])

    def test_history_callbacks(self):
        self.view.transaction("legal")
        self.shapes.insert(B(-12000, 7000, 0, 9000))
        self.view.commit()
        legal = verify.revision(self.top)
        self.assertNotEqual(legal, self.before)
        attempted, caught = [], []
        actions = {
            "undo": self.manager.undo, "redo": self.manager.redo,
            "commit": self.view.commit, "cancel": self.view.cancel_transaction,
            "clear": self.view.clear_transactions,
            "transaction": lambda: self.view.transaction("nested"),
            "paste": lambda: window.call_menu("cm_paste"),
        }

        class Callback(pya.EditorCheck):
            def history(check, before, undo):
                if before != phase:
                    return True
                attempted.append((before, undo))
                if kind in actions:
                    try:
                        actions[kind]()
                    except RuntimeError as exc:
                        caught.append(str(exc))
                elif kind == "destroy":
                    victim._destroy()
                elif kind == "detach":
                    check.detach()
                    check.watch(self.top.layout())
                else:
                    self.shapes.insert(B(-12000, 7000, 12000, 9000))
                    if kind == "raise":
                        raise ValueError("write then abort")
                return True

        for undo in (True, False):
            replay = self.manager.undo if undo else self.manager.redo
            for phase in (True, False):
                for kind in (*actions, "write", "raise", "detach", "destroy"):
                    with self.subTest(undo=undo, before=phase, kind=kind):
                        attempted.clear()
                        caught.clear()
                        state = self.state()
                        guard = Callback()
                        guard.watch(self.top.layout())
                        if kind == "destroy":
                            victim = pya.EditorCheck()
                            victim.watch(self.top.layout())
                        try:
                            replay()
                        finally:
                            guard.detach()
                        if kind == "destroy":
                            self.assertTrue(victim._destroyed())
                        self.assertEqual(attempted, [(phase, undo)])
                        if kind in actions:
                            self.assertEqual(len(caught), 1)
                            self.assertIn("while validating an edit", caught[0])
                        self.assertEqual(self.state(), state)
                        self.assertNotIn("B", editor.snapshot(self.top, None).probe("M1", P(0, 8000)))
            replay()
            self.assertEqual(verify.revision(self.top), self.before if undo else legal)
        self.saved({"A"})

    def test_commit_callback_cannot_replay(self):
        self.view.transaction("legal")
        self.shapes.insert(B(-12000, 7000, 0, 9000))
        self.view.commit()
        self.manager.undo()
        state = self.state()
        caught = []

        class Reenter(pya.EditorCheck):
            def attempt(check):
                try:
                    replay()
                except RuntimeError as exc:
                    caught.append(str(exc))

            def before_edit(check):
                if stage == "prepare":
                    check.attempt()

            def validate(check, description):
                if stage == "validate":
                    check.attempt()
                return True

            def validate_final(check, description, changed):
                if stage == "final":
                    check.attempt()
                return True

        for stage in ("prepare", "validate", "final"):
            for replay in (self.manager.undo, self.manager.redo):
                with self.subTest(stage=stage, replay=replay):
                    caught.clear()
                    guard = Reenter()
                    guard.watch(self.top.layout())
                    try:
                        self.view.transaction("branch")
                        self.shapes.insert(B(-19000, 0, -12000, 2000))
                        self.view.commit()
                    finally:
                        guard.detach()
                    self.assertEqual(len(caught), 1)
                    self.assertIn("while preparing" if stage == "prepare" else "while validating", caught[0])
                    self.assertEqual(self.state(), state)
        self.manager.redo()
        self.saved({"A"})

    def test_redo_after_veto(self):
        panel.protected.checked = False
        self.command("cm_paste")
        self.saved({"A", "B"})
        self.command("cm_undo")
        panel.protected.checked = True
        self.command("cm_paste")
        panel.tick()
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertTrue(self.manager.has_redo())
        self.select_left()
        state = self.state()
        for _ in range(2):
            self.command("cm_redo")
            panel.tick()
            self.assertIn("Redo · Short", panel.status.text)
            self.assertEqual(self.state(), state)
        self.saved(set())
        panel.protected.checked = False
        self.command("cm_redo")
        self.saved({"A", "B"})
        panel.protected.checked = True
        self.command("cm_undo")
        self.saved(set())

    def test_selected_shape_is_the_rejected_move(self):
        panel.protected.checked = False
        self.view.transaction("move A onto B")
        left = next(s for s in self.shapes.each() if editor.tag(s, editor.NET) == "A")
        left.transform(pya.Trans(22000, 0))
        self.view.commit()
        self.manager.undo()
        panel.protected.checked = True
        self.save_clean(self.view)
        self.select_left()
        state = self.state()
        self.command("cm_redo")
        panel.tick()
        self.assertIn("Redo · Short", panel.status.text)
        self.assertEqual(self.state(), state)
        self.assertFalse(self.view.active_cellview().is_dirty())
        self.assertFalse(self.view.is_dirty())
        self.assertEqual(editor.tag(self.view.object_selection[0].shape, editor.NET), "A")
        self.saved(set())

    def test_undo_reopens_short(self):
        panel.protected.checked = False
        self.view.transaction("bridge")
        bridge = self.shapes.insert(B(-12000, 7000, 12000, 9000))
        self.view.commit()
        self.view.transaction("repair")
        self.shapes.erase(bridge)
        self.view.commit()
        panel.protected.checked = True
        self.save_clean(self.view)
        self.select_left()
        state = self.state()
        self.manager.undo()
        self.assertEqual(self.state(), state)
        self.assertFalse(self.view.active_cellview().is_dirty())
        self.assertFalse(self.view.is_dirty())
        self.assertIn("Undo · Short", self.ed.rejected)
        self.saved(set())
        panel.protected.checked = False
        self.manager.undo()
        self.saved({"A", "B"})
        panel.protected.checked = True
        panel.report = {"drc_count": 0, "lvs_match": True, "port_error": ""}  # Old.
        self.manager.redo()
        panel.tick()
        self.assertIsNone(panel.report)
        self.assertFalse([v for v in self.ed.issues if v.rule == "SHORT"])
        self.saved(set())

    def test_observer_cannot_save_speculative_history(self):
        self.view.transaction("legal wire")
        self.shapes.insert(B(-12000, 7000, 0, 9000))
        self.view.commit()
        cv = self.view.active_cellview()
        handle = cv.layout_handle()
        second = pya.Manager()
        independent = pya.LayoutHandle(pya.Layout(True, second))
        independent.layout().create_cell("OTHER")
        existing = self.folder / "existing.gds"
        existing.write_bytes(b"original contents")
        new = self.folder / "speculative.gds"
        options = pya.SaveLayoutOptions()

        class Observer(pya.EditorCheck):
            def history(check, before, undo):
                if before:
                    return True
                for save in (lambda: self.view.save_as(self.view.active_cellview_index,
                                                       str(new), options),
                             lambda: handle.save_as(str(existing), options)):
                    try:
                        save()
                    except RuntimeError as exc:
                        refused.append(str(exc))
                independent.save_as(str(other), options)
                return False

        for undo, replay in ((True, self.manager.undo), (False, self.manager.redo)):
            for dirty in (True, False):
                with self.subTest(undo=undo, dirty=dirty):
                    if not dirty:
                        self.save_clean(self.view)
                    self.assertEqual(self.view.is_dirty(), dirty)
                    state = self.state(), handle.filename(), handle.name
                    other = self.folder / f"independent-{undo}-{dirty}.gds"
                    refused = []
                    guard = Observer()
                    guard.watch(self.top.layout())
                    try:
                        replay()
                    finally:
                        guard.detach()
                    self.assertEqual(len(refused), 2)
                    for message in refused:
                        self.assertIn("Cannot save a layout", message)
                    self.assertFalse(new.exists())
                    self.assertEqual(existing.read_bytes(), b"original contents")
                    self.assertEqual((self.state(), handle.filename(), handle.name), state)
                    self.assertEqual(cv.is_dirty(), dirty)
                    self.assertEqual(self.view.is_dirty(), dirty)
                    restored = pya.Layout()
                    restored.read(str(other))
                    self.assertIsNotNone(restored.cell("OTHER"))
            replay()
            self.assertTrue(self.view.is_dirty())
            self.saved(set() if undo else {"A"})
        self.save_clean(self.view)

    def test_observer_write_preserves_each_save_state(self):
        # Two layouts share the window manager. Keep one dirty and save the
        # other, then touch both from the private observer transaction.
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        other = window.current_view()
        cv.cell = cv.layout().create_cell("OTHER")
        notes = cv.cell.shapes(cv.layout().layer(997, 0))
        notes.insert(B(0, 0, 100, 100))
        self.view.transaction("legal wire")
        self.shapes.insert(B(-12000, 7000, 0, 9000))
        self.view.commit()
        self.save_clean(self.view)
        self.assertTrue(other.is_dirty())

        class Observer(pya.EditorCheck):
            def history(check, before, undo):
                if before == phase:
                    seen.append(undo)
                    notes.insert(B(200, 200, 400, 400))
                    layer = self.top.layout().layer(998, 0)
                    self.top.shapes(layer).insert(B(0, 0, 200, 200)).set_property(73, "note")
                    if not before:
                        raise ValueError("abort after annotation")
                return True

        for undo, replay in ((True, self.manager.undo), (False, self.manager.redo)):
            if not undo:
                self.save_clean(self.view)
            for phase in (True, False):
                with self.subTest(undo=undo, before=phase):
                    state = self.state()
                    seen = []
                    guard = Observer()
                    guard.watch(self.top.layout())
                    try:
                        replay()
                    finally:
                        guard.detach()
                    self.assertEqual(seen, [undo])
                    self.assertEqual(self.state(), state)
                    self.assertEqual(notes.size(), 1)
                    self.assertIsNone(self.top.layout().find_layer(998, 0))
                    self.assertFalse(self.view.active_cellview().is_dirty())
                    self.assertFalse(self.view.is_dirty())
                    self.assertTrue(cv.is_dirty())
                    self.assertTrue(other.is_dirty())
            replay()
            self.assertTrue(self.view.is_dirty())
            self.saved(set() if undo else {"A"})

    def test_shared_definition(self):
        layout = self.top.layout()
        child = layout.create_cell("UNIT")
        other = layout.create_cell("OUTSIDE")
        for top in (self.top, other):
            top.insert(pya.CellInstArray(child.cell_index(), pya.Trans()))
        panel.protected.checked = False
        self.view.transaction("outside")
        child.shapes(self.layer).insert(B(-12000, 7000, 0, 9000))
        self.view.commit()
        self.manager.undo()
        panel.protected.checked = True
        state = self.state()
        self.manager.redo()
        self.assertEqual(self.state(), state)
        self.assertIn("OUTSIDE", self.ed.rejected)
        self.saved(set())
        other.clear_insts()
        self.manager.redo()
        self.saved({"A"})

    def test_reconnect_and_background(self):
        target = window.current_view_index
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        cv.cell = cv.layout().create_cell("OTHER")
        other = panel.add_editor(window.current_view(), cv.cell)
        panel.mode.currentText = "Notify"
        panel.protected.checked = False
        background = window.current_view_index
        window.current_view_index = target
        panel.tick()
        self.assertEqual((self.ed.mode, self.ed.protect), ("Enforce", True))
        panel.protected.checked = False
        self.command("cm_paste")
        self.manager.undo()
        self.ed.guard.detach()
        panel.protected.checked = True
        self.ed = panel.add_editor(self.view, self.top)
        window.current_view_index = background
        panel.tick()
        self.assertFalse(other.protect)
        self.assertTrue(self.ed.protect)
        self.assertTrue(self.manager.has_redo())
        state = self.state()
        self.command("cm_redo")
        self.assertEqual(self.state(), state)
        panel.tick()
        self.assertIn("DEST · Redo · Short", panel.status.text)
        self.saved(set())
        # A legal edit in the other view must still round-trip.
        other.view.transaction("other legal")
        shapes = other.top.shapes(other.top.layout().layer(*editor.LAYERS["M1"]))
        shapes.insert(B(0, 0, 2000, 2000))
        other.view.commit()
        self.command("cm_undo")
        self.assertTrue(shapes.is_empty())
        self.command("cm_redo")
        self.assertEqual(shapes.size(), 1)
        self.saved(set())

    def test_enforcement_and_disconnect(self):
        panel.mode.currentText = "Notify"
        self.view.transaction("narrow")
        self.shapes.insert(B(-12000, 7000, 0, 7100))
        self.view.commit()
        self.assertTrue(self.manager.has_undo())
        self.manager.undo()
        self.assertTrue(self.manager.has_redo())
        panel.mode.currentText = "Enforce"
        self.ed.guard.detach()
        state = self.state()
        self.manager.redo()
        self.assertIn("disconnected", self.ed.rejected)
        self.assertEqual(self.state(), state)
        panel.protected.checked = False
        panel.protected.checked = True
        self.manager.redo()
        self.assertEqual(self.state(), state)
        self.assertIn("Redo", self.ed.rejected)
        self.saved(set())
        panel.mode.currentText = "Notify"
        self.manager.redo()
        self.assertFalse(self.manager.has_redo())
        self.assertTrue(self.manager.has_undo())
        self.assertEqual(editor.snapshot(self.top, None).probe("M1", P(-1000, 7050)), {"A"})

    def test_late_history_veto(self):
        class Late(pya.EditorCheck):
            def history(self, before, undo):
                return before
        self.view.transaction("legal")
        self.shapes.insert(B(-12000, 7000, 0, 9000))
        self.view.commit()
        late = Late()
        late.watch(self.top.layout())
        self.addCleanup(late.detach)
        self.assertTrue(self.view.is_dirty())
        state = self.state()
        self.manager.undo()
        self.assertEqual(self.state(), state)
        self.assertTrue(self.view.is_dirty())
        self.saved({"A"})
        late.detach()
        self.manager.undo()
        self.saved(set())

    def test_legal_history_across_reconnect(self):
        panel.mode.currentText = "Notify"
        panel.protected.checked = False
        self.view.transaction("legal")
        self.shapes.insert(B(-12000, 7000, 0, 9000))
        self.view.commit()
        self.manager.undo()
        self.ed = panel.add_editor(self.view, self.top)
        self.assertEqual((self.ed.mode, self.ed.protect), ("Notify", False))
        panel.protected.checked = True
        panel.mode.currentText = "Enforce"
        self.command("cm_redo")
        self.saved({"A"})
        self.command("cm_undo")
        self.saved(set())


if __name__ == "__main__":
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(case)
                               for case in (ManagerHistory, History))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("History validation failed")
