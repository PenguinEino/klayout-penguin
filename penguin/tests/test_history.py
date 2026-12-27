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

    def test_rejected_edit_keeps_save_state_and_redo(self):
        self.view.transaction("legal wire")
        self.shapes.insert(B(-12000, 7000, 0, 9000))
        self.view.commit()
        legal = verify.revision(self.top)
        self.assertNotEqual(legal, self.before)
        cv = self.view.active_cellview()
        for dirty in (True, False):
            if not dirty:
                self.manager.undo()
                self.save_clean(self.view)
            state = self.state()
            for _ in range(2):
                self.view.transaction("bridge")
                self.shapes.insert(B(-12000, 7000, 12000, 9000))
                self.view.commit()
                self.assertTrue(self.ed.guard.vetoed)
                self.assertEqual(self.state(), state)
                self.assertEqual((cv.is_dirty(), self.view.is_dirty()), (dirty, dirty))
        self.manager.redo()
        self.assertEqual(verify.revision(self.top), legal)
        self.assertTrue(cv.is_dirty() and self.view.is_dirty())

    def test_save_during_rejected_edit(self):
        """A saved bridge is on disk even when the guard subsequently removes it."""
        window.cm_clone()
        self.addCleanup(window.close_current_view)
        clone = window.current_view()
        cv = self.view.active_cellview()
        other = clone.active_cellview()
        self.assertEqual(other.layout(), cv.layout())

        def dirty(value):
            self.assertEqual([v.is_dirty() for v in (self.view, cv, clone, other)], [value]*4)

        for cancel in (False, True):
            for append in (False, True):
                with self.subTest(cancel=cancel, append=append):
                    self.save_clean(self.view)
                    dirty(False)
                    state = self.state()
                    path = self.folder / f"pending-{cancel}-{append}.gds"
                    self.view.transaction("bridge")
                    self.shapes.insert(B(-12000, 7000, 12000, 9000))
                    dirty(True)
                    clone.save_as(clone.active_cellview_index, str(path), pya.SaveLayoutOptions())
                    dirty(False)
                    if append:
                        self.shapes.insert(B(-12000, 9000, -9000, 11000))
                        dirty(True)
                    if cancel:
                        self.view.cancel_transaction()
                    else:
                        self.view.commit()
                        self.assertTrue(self.ed.guard.vetoed)
                    self.assertEqual(self.state(), state)
                    dirty(True)
                    saved = pya.Layout()
                    saved.read(str(path))
                    self.assertEqual(editor.snapshot(saved.cell(self.top.name), None).probe("M1", P(0, 8000)), {"A", "B"})
                    self.assertEqual(editor.snapshot(self.top, None).probe("M1", P(0, 8000)), set())

    def rollback_observer(self, action):
        """Run a real observer between undoing two pending shape insertions."""
        layout = self.top.layout()
        notes = self.top.shapes(layout.layer(997, 0))
        self.save_clean(self.view)
        calls = []

        def changed(*_):
            if not self.view.is_transacting() and not calls:
                calls.append(True)
                action()

        self.view.on_geometry_changed += changed
        try:
            self.view.transaction("bridge and note")
            self.shapes.insert(B(-12000, 7000, 12000, 9000))
            notes.insert(B(100, 200, 300, 400))
            layout.update()
            self.view.commit()
        finally:
            self.view.on_geometry_changed -= changed
        self.assertEqual(calls, [True])
        self.assertTrue(self.ed.guard.vetoed)
        self.assertFalse(self.view.is_transacting() or self.manager.has_undo() or self.manager.has_redo())
        self.assertEqual(notes.size(), 0)
        self.assertEqual(editor.snapshot(self.top, None).probe("M1", P(0, 8000)), set())
        self.assertTrue(self.view.active_cellview().is_dirty() and self.view.is_dirty())

    def test_property_during_rollback(self):
        self.rollback_observer(lambda: self.top.set_property(981, "Note"))
        self.assertEqual(self.top.property(981), "Note")

    def test_persisted_values_during_rollback(self):
        for owner in (self.top.layout(), self.top):
            for old, new in ((10**14, 10**14+1), (1, 1.0), (1.0, 1.00000000000005)):
                with self.subTest(owner=type(owner), old=old, new=new):
                    def store(value):
                        owner.add_meta_info(pya.LayoutMetaInfo("counter", value, "Saved", True))

                    store(old)
                    self.rollback_observer(lambda: store(new))
                    saved = pya.Layout()
                    saved.read(str(self.folder / (self._testMethodName + ".gds")))
                    disk = saved if isinstance(owner, pya.Layout) else saved.cell(self.top.name)
                    self.assertEqual(repr(disk.meta_info_value("counter")), repr(old))
                    self.assertEqual(repr(owner.meta_info_value("counter")), repr(new))

    def test_complex_transform_during_rollback(self):
        layout = self.top.layout()
        child = layout.create_cell("NOTE")
        child.shapes(layout.layer(997, 0)).insert(B(0, 0, 1300, 1500))
        for array in ([], [pya.Vector(4000, 500), pya.Vector(250, 4000), 2, 2]):
            for mag, angle in ((1.25000000005, 15), (1.25, 15.000000005)):
                with self.subTest(array=bool(array), mag=mag, angle=angle):
                    def placement(m, a):
                        trans = pya.ICplxTrans(m, a, True, 10000, 40000)
                        return pya.CellInstArray(child.cell_index(), trans, *array)

                    def change():
                        inst.delete()
                        self.top.insert(placement(mag, angle))

                    inst = self.top.insert(placement(1.25, 15))
                    self.rollback_observer(change)
                    saved = pya.Layout()
                    saved.read(str(self.folder / (self._testMethodName + ".gds")))
                    old, = saved.cell(self.top.name).each_inst()
                    new, = self.top.each_inst()
                    self.assertNotEqual((old.cplx_trans.mag, old.cplx_trans.angle),
                                        (new.cplx_trans.mag, new.cplx_trans.angle))
                    new.delete()

    def test_same_layer_during_rollback(self):
        note = B(-12000, -12000, -9000, -9000)
        self.rollback_observer(lambda: self.shapes.insert(note))
        self.assertEqual([s.bbox() for s in self.shapes.each() if s.bbox() == note], [note])

    def test_save_during_rollback(self):
        path = self.folder / "during.gds"
        self.rollback_observer(lambda: self.view.save_as(self.view.active_cellview_index, str(path), pya.SaveLayoutOptions()))
        saved = pya.Layout()
        saved.read(str(path))
        self.assertEqual(editor.snapshot(saved.cell(self.top.name), None).probe("M1", P(0, 8000)), {"A", "B"})

    def test_shared_edit_has_separate_save_points(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        other = window.current_view()
        cv.cell = cv.layout().create_cell("OTHER")
        notes = cv.cell.shapes(cv.layout().layer(997, 0))
        notes.insert(B(0, 0, 100, 100))
        self.save_clean(self.view)
        for save in (False, True):
            self.assertTrue(other.is_dirty())
            self.view.transaction("bridge and notes")
            self.shapes.insert(B(-12000, 7000, 12000, 9000))
            if save:
                # The manager already has a change, but this tab does not.
                other.save_as(other.active_cellview_index, str(self.folder / "notes.gds"), pya.SaveLayoutOptions())
            notes.insert(B(200, 200, 400, 400))
            self.view.commit()
            self.assertTrue(self.ed.guard.vetoed)
            self.assertEqual(verify.revision(self.top), self.before)
            self.assertEqual(notes.size(), 1)
            self.assertFalse(self.view.is_dirty() or self.view.active_cellview().is_dirty())
            self.assertEqual((other.is_dirty(), cv.is_dirty()), (not save, not save))

    def test_partial_save_and_rollback(self):
        """Only the last save determines whether the rollback can restore a clean indicator."""
        layout, cv = self.top.layout(), self.view.active_cellview()
        m2 = layout.layer(*editor.LAYERS["M2"])
        extra = layout.create_cell("EXTRA")
        self.save_clean(self.view)
        self.view.transaction("prior M2")
        self.top.shapes(m2).insert(B(20000, 7000, 25100, 11000))
        extra.shapes(self.layer).insert(B(0, 0, 4000, 4000))
        self.top.add_meta_info(pya.LayoutMetaInfo("counter", 42, "Saved", True))
        self.view.commit()
        self.assertTrue(cv.is_dirty() and self.view.is_dirty())
        state = self.state()

        def contents(db):
            layer = db.find_layer(*editor.LAYERS["M2"])
            top = db.cell(self.top.name)
            boxes = [] if layer is None else [str(s.bbox().to_dtype(db.dbu)) for s in top.shapes(layer).each()]
            return db.cell("EXTRA") is not None, boxes, top.meta_info_value("counter")

        def save(kind):
            options = pya.SaveLayoutOptions()
            if kind in ("layer", "mapped"):
                options.add_layer(self.layer, pya.LayerInfo())
                if kind == "mapped":
                    options.add_layer(m2, pya.LayerInfo(700, 2))
            elif kind == "cell":
                options.select_cell(self.top.cell_index())
            elif kind == "scale":
                options.scale_factor = 0.5
            elif kind == "dbu":
                options.dbu = 3 * layout.dbu
            elif kind == "metadata":
                options.write_context_info = False
            path = self.folder / f"selected-{kind}.gds"
            self.view.save_as(self.view.active_cellview_index, str(path), options)
            self.assertFalse(cv.is_dirty() or self.view.is_dirty())
            disk = pya.Layout()
            disk.read(str(path))
            self.assertEqual(contents(disk) == original, kind == "full")

        original = contents(layout)
        for order in (("layer",), ("cell",), ("mapped",), ("scale",), ("dbu",), ("metadata",),
                      ("full", "layer"), ("cell", "full")):
            for inside in (False, True):
                for cancel in (False, True):
                    with self.subTest(order=order, inside=inside, cancel=cancel):
                        if inside:
                            self.view.transaction("bridge")
                        for kind in order:
                            save(kind)
                        if not inside:
                            self.view.transaction("bridge")
                        self.shapes.insert(B(-12000, 7000, 12000, 9000))
                        if cancel:
                            self.view.cancel_transaction()
                        else:
                            self.view.commit()
                            self.assertTrue(self.ed.guard.vetoed)
                        self.assertEqual(self.state(), state)
                        self.assertEqual(contents(layout), original)
                        warn = order[-1] != "full"
                        self.assertEqual((cv.is_dirty(), self.view.is_dirty()), (warn, warn))

    def test_writer_omissions_and_rollback(self):
        """The selected cells can still lose a name or a property in the stream."""
        layout, cv = self.top.layout(), self.view.active_cellview()
        cell = layout.create_cell("AUX")
        note = cell.shapes(layout.layer(997, 0)).insert(B(0, 0, 400, 400))
        layout.set_property(77, "file")
        cell.set_property(81, "cell")
        note.set_property(88, "shape")

        def contents(db):
            layer = db.find_layer(997, 0)
            aux, = [c for c in db.each_cell() if not c.shapes(layer).is_empty()]
            item, = list(aux.shapes(layer).each())
            return db.property(77), aux.name, aux.property(81), item.property(88), item.property("note")

        for kind, name, warn in (("default", "AUX", True), ("file", "AUX", True), ("cell", "AUX", True),
                                 ("full", "AUX", False), ("limit", "LONGNAME1", True), ("limit", "LONGNAME", False),
                                 ("full", "A B", True), ("full", "回路", True), ("oas", "A B", True),
                                 ("oas", "回路", True), ("oas", "AUX", False), ("key", "AUX", True)):
            cell.name = name
            options = pya.SaveLayoutOptions()
            if kind == "oas":
                options.format = "OASIS"
            elif kind != "default":
                options.gds2_write_file_properties = kind != "file"
                options.gds2_write_cell_properties = kind != "cell"
                if kind == "limit":
                    options.gds2_max_cellname_length = 4  # The writer keeps at least eight bytes.
                if kind == "key":
                    note.set_property("note", "named")
            path = self.folder / ("writer.oas" if kind == "oas" else "writer.gds")
            state, original = self.state(), contents(layout)
            for cancel in (False, True):
                with self.subTest(kind=kind, name=name, cancel=cancel):
                    if cancel:
                        self.view.transaction("bridge")
                    self.view.save_as(self.view.active_cellview_index, str(path), options)
                    self.assertFalse(cv.is_dirty() or self.view.is_dirty())
                    disk = pya.Layout()
                    disk.read(str(path))
                    self.assertEqual(contents(disk) != original, warn)
                    if not cancel:
                        self.view.transaction("bridge")
                    self.shapes.insert(B(-12000, 7000, 12000, 9000))
                    if cancel:
                        self.view.cancel_transaction()
                    else:
                        self.view.commit()
                        self.assertTrue(self.ed.guard.vetoed)
                    self.assertEqual(self.state(), state)
                    self.assertEqual(contents(layout), original)
                    self.assertEqual((cv.is_dirty(), self.view.is_dirty()), (warn, warn))

    def test_partial_save_of_unchanged_tab(self):
        other = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        view = window.current_view()
        other.cell = other.layout().create_cell("OTHER")
        notes = other.cell.shapes(other.layout().layer(997, 0))
        notes.insert(B(100, 100, 200, 200)).set_property("note", "omitted in GDS")
        selected = pya.SaveLayoutOptions()
        selected.add_layer(other.layout().layer(998, 0), pya.LayerInfo())
        self.save_clean(self.view)
        for options in (selected, pya.SaveLayoutOptions()):
            self.view.transaction("bridge")
            view.save_as(view.active_cellview_index, str(self.folder / "other.gds"), options)
            self.assertFalse(view.is_dirty() or other.is_dirty())
            self.shapes.insert(B(-12000, 7000, 12000, 9000))
            self.view.commit()
            self.assertTrue(self.ed.guard.vetoed)
            self.assertEqual(verify.revision(self.top), self.before)
            self.assertFalse(self.view.is_dirty() or view.is_dirty() or other.is_dirty())
        notes.insert(B(300, 300, 400, 400))
        self.assertTrue(view.is_dirty() and other.is_dirty())

    def discard_bridge(self, cancel, state):
        if cancel:
            self.view.cancel_transaction()
        else:
            self.view.commit()
            self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), state)

    def test_oasis_property_keys_after_rollback(self):
        """A key collision keeps both values but prevents individual lookup."""
        layout, cv = self.top.layout(), self.view.active_cellview()
        aux = layout.create_cell("AUX")
        aux.shapes(layout.layer(997, 0)).insert(B(0, 0, 400, 400))
        layout.create_cell("PARENT").insert(pya.CellInstArray(aux.cell_index(), pya.Trans()))

        def owners(db):
            cell = db.cell("AUX")
            item, = list(cell.shapes(db.find_layer(997, 0)).each())
            instance, = list(db.cell("PARENT").each_inst())
            return {"file": db, "cell": cell, "shape": item, "instance": instance}

        for owner, obj in owners(layout).items():
            for n, (key, other, converted, subst) in enumerate((
                    (32768, "32768", "32768", "*"), (32767, "32767", 32767, "*"),
                    ("A B", "A*B", "A*B", "*"), ("A B", "A*B", "A#B", "#"),
                    ("A B", "A#B", "A#B", "#"), ("A B", "A#B", "A*B", "*"),
                    ("回路", "**", "**", "*"), (32768, None, "32768", "*"))):
                expected = {key: "left"}
                if other is not None:
                    expected[other] = "right"
                obj.set_properties(expected)
                options = pya.SaveLayoutOptions()
                options.format = "OASIS"
                options.oasis_substitution_char = subst
                path = self.folder / f"{owner}-{n}.oas"
                state = self.state()
                for cancel in (False, True):
                    with self.subTest(owner=owner, key=key, other=other, subst=subst, cancel=cancel):
                        if cancel:
                            self.view.transaction("bridge")
                        self.view.save_as(self.view.active_cellview_index, str(path), options)
                        self.assertFalse(cv.is_dirty() or self.view.is_dirty())
                        disk = pya.Layout()
                        disk.read(str(path))
                        saved = owners(disk)[owner]
                        pairs = pya.Layout.properties_array(saved.prop_id)
                        self.assertCountEqual([v for _, v in pairs], expected.values())
                        collision = converted == other
                        if collision:
                            self.assertEqual([k for k, _ in pairs], [other, other])
                            self.assertEqual(len(saved.properties()), 1)
                            self.assertIsNone(saved.property(key))
                        else:
                            self.assertEqual(saved.property(converted), "left")
                            if other is not None:
                                self.assertEqual(saved.property(other), "right")
                        if not cancel:
                            self.view.transaction("bridge")
                        self.shapes.insert(B(-12000, 7000, 12000, 9000))
                        self.discard_bridge(cancel, state)
                        self.assertEqual(obj.properties(), expected)
                        self.assertEqual((cv.is_dirty(), self.view.is_dirty()), (collision, collision))
            obj.clear_properties()

    def test_failed_save_and_rollback(self):
        """A failed Save As leaves the new filename, even though it has no file."""
        cv = self.view.active_cellview()
        missing = self.folder / "absent" / "never.gds"
        self.view.transaction("legal wire")
        self.shapes.insert(B(-12000, 7000, 0, 9000))
        self.view.commit()
        self.manager.undo()
        self.assertTrue(self.manager.has_redo())
        state = self.state()
        for cancel in (False, True):
            self.save_clean(self.view)
            original = cv.layout_handle().filename()
            self.view.transaction("bridge")
            self.shapes.insert(B(-12000, 7000, 12000, 9000))
            with self.assertRaises(RuntimeError):
                self.view.save_as(self.view.active_cellview_index, str(missing), pya.SaveLayoutOptions())
            self.discard_bridge(cancel, state)
            self.assertEqual(cv.layout_handle().filename(), str(missing))
            self.assertFalse(missing.exists())
            self.assertTrue(cv.is_dirty() and self.view.is_dirty())
            disk = pya.Layout()
            disk.read(original)
            self.assertEqual(verify.revision(disk.cell(self.top.name)), self.before)

            self.save_clean(self.view)
            self.view.transaction("bridge")
            self.shapes.insert(B(-12000, 7000, 12000, 9000))
            self.discard_bridge(cancel, state)
            self.assertFalse(cv.is_dirty() or self.view.is_dirty())

    def test_overwritten_save_and_rollback(self):
        """An independent handle can supersede this tab's file even during the edit."""
        cv = self.view.active_cellview()
        other = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        view = window.current_view()
        other.cell = other.layout().create_cell("REPLACEMENT")
        other.cell.shapes(other.layout().layer(997, 0)).insert(B(100, 100, 400, 400))
        path = self.folder / "original.gds"
        separate = self.folder / "separate" / path.name
        separate.parent.mkdir()
        options = pya.SaveLayoutOptions()
        for target in (path, separate):
            for during in (False, True):
                for cancel in (False, True):
                    with self.subTest(target=target, during=during, cancel=cancel):
                        self.view.save_as(self.view.active_cellview_index, str(path), options)
                        state = self.state()
                        if during:
                            self.view.transaction("bridge")
                            self.shapes.insert(B(-12000, 7000, 12000, 9000))
                        view.save_as(view.active_cellview_index, str(target), options)
                        if not during:
                            self.assertFalse(cv.is_dirty() or self.view.is_dirty())
                            self.view.transaction("bridge")
                            self.shapes.insert(B(-12000, 7000, 12000, 9000))
                        self.discard_bridge(cancel, state)
                        disk = pya.Layout()
                        disk.read(str(path))
                        replaced = path == target
                        self.assertEqual(disk.top_cell().name, "REPLACEMENT" if replaced else self.top.name)
                        self.assertFalse(view.is_dirty() or other.is_dirty())
                        self.assertEqual((cv.is_dirty(), self.view.is_dirty()), (replaced, replaced))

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
