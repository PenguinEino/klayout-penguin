# SPDX-License-Identifier: GPL-3.0-or-later
"""Issue #78: a failure in a later cell must not publish earlier cells.

Copy Layer (cell by cell) and Flatten Cell visit cells in index order. The
editable cell A_EDIT comes first and the locked cell B_LOCKED second, so the
exception is raised after A_EDIT has already changed. The command must roll
the whole operation back. A script edit that leaves its transaction open when
the exception reaches the UI handler must be rolled back as well. A shape
insert into a locked cell must fail before it queues an undo entry, or the
rollback itself fails and the manager discards the whole history.

All layouts here are synthetic. The object selection is cleared by the stock
commands before they edit, on success as well as on failure.
"""
import os
import tempfile
import unittest
from pathlib import Path

import pya
from penguin import editor, ui

app = pya.QApplication.instance()
panel = ui.panel
window = panel.window
B, R, T = pya.Box, pya.Region, pya.Trans
LOCKED = "B_LOCKED' cannot be modified as it is locked"
TOP_LOCKED = "TOP78' cannot be modified as it is locked"


def settle():
    for _ in range(4):
        app.processEvents()
    panel.tick()


def canonical(layout, indices=True):
    """Cell contents independent of the order of the cell list.

    Undoing a pruned cell puts it back with its old index but at the end of
    Layout.each_cell, so the GDS byte order can change while the layout
    content is identical. Stock Undo of a successful flatten does the same.
    """
    cells = []
    for cell in layout.each_cell():
        shapes = sorted((str(layout.get_info(li)), str(s), str(s.properties()))
                        for li in layout.layer_indexes() for s in cell.each_shape(li))
        insts = sorted((layout.cell(i.cell_index).name, str(i.cplx_trans), str(i.a), str(i.b),
                        i.na, i.nb, str(i.properties())) for i in cell.each_inst())
        cells.append((cell.name, cell.cell_index() if indices else None, tuple(shapes), tuple(insts)))
    return tuple(sorted(cells))


def reloaded(layout, folder, name):
    """Write GDS and OASIS, reopen both and return bytes and the reopened layouts."""
    result = {}
    for suffix in ("gds", "oas"):
        path = Path(folder) / f"{name}.{suffix}"
        options = pya.SaveLayoutOptions()
        options.set_format_from_filename(str(path))
        options.gds2_write_timestamps = False
        layout.write(str(path), options)
        copy = pya.Layout()
        copy.read(str(path))
        result[suffix] = (path.read_bytes(), copy)
    return result


class ScriptEdit(pya.Action):
    """Reimplemented trigger: exceptions reach the UI exception handler."""
    edit = None

    def triggered(self):
        self.edit()


class ExceptionRollback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise RuntimeError("Requires Qt offscreen")
        window.resize(1400, 960)
        window.show()
        settle()

    def setUp(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(settle)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.layout = ly = cv.layout()
        # Index order decides the processing order of both commands.
        self.a = ly.create_cell("A_EDIT")
        self.b = ly.create_cell("B_LOCKED")
        self.la = ly.create_cell("LEAF_A")
        self.lb = ly.create_cell("LEAF_B")
        self.top = ly.create_cell("TOP78")
        self.assertLess(self.a.cell_index(), self.b.cell_index())
        cv.cell = self.top
        self.m1 = ly.layer(*editor.LAYERS["M1"])
        self.m2 = ly.layer(*editor.LAYERS["M2"])
        self.folder = tempfile.mkdtemp(prefix="exception-rollback-",
                                       dir=os.environ.get("PENGUIN_RESULTS"))

    def prepare(self, attach=True):
        top = self.top
        # A via stack under each M1 keeps a copy of M1 to M2 connected (legal).
        for cell, net, y in ((self.la, "LA", 0), (self.lb, "LB", 0), (self.a, "A", 8000), (self.b, "B", 8000)):
            metal = editor.snapshot(cell, None).via(pya.Point(2000, y + 2000))
            metal["M1"] += R(B(0, y, 8000, y + 4000))
            editor.put(cell, net, metal)
        self.a.insert(pya.CellInstArray(self.la.cell_index(), T()))
        self.b.insert(pya.CellInstArray(self.lb.cell_index(), T()))
        top.insert(pya.CellInstArray(self.a.cell_index(), T()))
        top.insert(pya.CellInstArray(self.b.cell_index(), T(20000, 0)))
        # Existing Undo and Redo branches must both survive the failure.
        self.view.clear_transactions()
        for name, x in (("C", 60000), ("D", 80000)):
            self.view.transaction("Seed " + name)
            editor.put(top, name, {"M2": R(B(x, 0, x + 4000, 4000))})
            self.view.commit()
        self.future = canonical(self.layout)
        window.call_menu("cm_undo")
        self.before = canonical(self.layout)
        self.attached = attach
        if attach:
            self.ed = panel.add_editor(self.view, top)
            panel.protected.checked = True
            panel.mode.currentText = "Enforce"
        self.view.add_missing_layers()
        self.view.zoom_fit()
        settle()
        if attach:
            self.assertTrue(self.ed.protect)
        self.assertTrue(window.manager().has_undo())
        self.assertTrue(window.manager().has_redo())
        self.assertEqual(editor.snapshot(top, None).report(drc=True), [])
        self.select_children()
        self.select_shape()
        self.b.locked = True
        self.pre_m2 = {c.name: self.m2_of(c) for c in (self.a, self.b)}
        self.pre = self.state()
        self.pre_files = reloaded(self.layout, self.folder, "before")

    def tree(self):
        for tree in app.allWidgets():
            if tree.isVisible() and tree.inherits("QTreeView"):
                root = tree.model.index(0, 0)
                if str(root.data()).strip() == self.top.name:
                    return tree, root
        self.fail("Cell tree not found")

    def select_children(self):
        tree, root = self.tree()
        tree.expand(root)
        tree.selectionModel.clearSelection()
        model = tree.model
        rows = {str(model.index(r, 0, root).data()).strip(): model.index(r, 0, root)
                for r in range(model.rowCount(root))}
        for name in ("A_EDIT", "B_LOCKED"):
            tree.selectionModel.select(rows[name], pya.QItemSelectionModel.Select)
        settle()
        top = self.top.cell_index()
        self.assertEqual(sorted(self.view.selected_cells_paths(0)),
                         [[top, self.a.cell_index()], [top, self.b.cell_index()]])

    def select_shape(self):
        shape = next(s for s in self.top.shapes(self.m2).each())
        path = pya.ObjectInstPath()
        path.cv_index = 0
        path.top = self.top.cell_index()
        path.layer = self.m2
        path.shape = shape
        self.view.object_selection = [path]
        settle()
        self.assertEqual(len(self.view.object_selection), 1)

    def m2_of(self, cell):
        return sorted(str(s) for s in cell.shapes(self.m2).each())

    def unchanged(self, cell, message):
        self.assertEqual(self.m2_of(cell), self.pre_m2[cell.name], message)

    def selection(self):
        return [(p.cv_index, p.top, p.layer, str(p.shape)) for p in self.view.object_selection]

    def state(self):
        return {
            "layout": canonical(self.layout),
            "undo": window.manager().has_undo(),
            "redo": window.manager().has_redo(),
            "transacting": self.view.is_transacting(),
            "cell_paths": sorted(self.view.selected_cells_paths(0)),
            "current_cell": self.view.active_cellview().cell_index,
            "locked": self.b.is_locked(),
        }

    def execute(self, flatten=False, mode=2):
        seen, errors = [], []

        def answer():
            dialog = app.activeModalWidget()
            if not dialog:
                return
            try:
                f = {w.objectName: w for w in app.allWidgets() if w.isVisible() and w.window() == dialog}
                if "yes_button" in f:
                    seen.append("undo")
                    f["yes_button"].click()
                    return
                if flatten:
                    f["all_levels_rb"].checked = True
                    f["prune_cb"].checked = True
                else:
                    for field, layer in (("layer_cbx", "M1"), ("layerr_cbx", "M2")):
                        box = f[field]
                        box.currentIndex = next(i for i in range(box.count) if box.itemText(i).startswith(layer + " "))
                    f["hier_mode_cbx"].currentIndex = mode
                    f["clear_cb"].checked = False
                seen.append("options")
                dialog.accept()
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        timer = pya.QTimer(panel.widget)
        timer.timeout += answer
        timer.start(30)
        try:
            window.call_menu("cm_cell_flatten" if flatten else "cm_copy_layer")
        finally:
            timer.stop()
            timer.timeout -= answer
            settle()
            if errors:
                raise errors[0]
            self.assertEqual(seen, ["options"] if self.attached else ["options", "undo"])

    def check_files(self, tag):
        files = reloaded(self.layout, self.folder, tag)
        for suffix in ("gds", "oas"):
            data, copy = files[suffix]
            pre_data, pre_copy = self.pre_files[suffix]
            self.assertTrue(pya.LayoutDiff().compare(copy, pre_copy), f"{suffix} differs after {tag}")
            self.assertEqual(canonical(copy, False), canonical(pre_copy, False), suffix)
            print(f"{self._testMethodName} {tag}.{suffix} byte-identical={data == pre_data}", flush=True)

    def check_rejected(self, tag, replay=True):
        state = self.state()
        self.assertEqual(state, self.pre)
        self.assertEqual(self.selection(), [], "stock clears object selection before editing")
        self.check_files(tag)
        if self.attached and replay:
            self.check_replay()

    def check_replay(self):
        window.call_menu("cm_redo")
        self.assertEqual(canonical(self.layout), self.future)
        window.call_menu("cm_undo")
        self.assertEqual(canonical(self.layout), self.before)

    def check_accepted(self, changed):
        self.assertEqual(self.selection(), [])
        after = canonical(self.layout)
        self.assertNotEqual(after, self.before)
        changed()
        self.assertFalse(window.manager().has_redo())
        self.assertFalse(self.view.is_transacting())
        self.assertEqual(editor.snapshot(self.top, None).report(drc=True), [])
        # A single Undo returns to the exact pre-edit layout, including the cells.
        window.call_menu("cm_undo")
        self.assertEqual(canonical(self.layout), self.before)
        self.check_files("undone")
        window.call_menu("cm_redo")
        self.assertEqual(canonical(self.layout), after)
        changed()

    def copied(self):
        for cell in (self.a, self.b, self.la, self.lb):
            m1, m2 = R(cell.shapes(self.m1)), R(cell.shapes(self.m2))
            self.assertFalse(m2.is_empty(), cell.name)
            self.assertTrue((m1 ^ m2).is_empty(), cell.name)

    def flattened(self):
        for cell in (self.a, self.b):
            self.assertFalse(list(cell.each_inst()), cell.name)
        names = {c.name for c in self.layout.each_cell()}
        self.assertFalse({"LEAF_A", "LEAF_B"} & names)

    def test_copy_layer_locked_second(self):
        self.prepare()
        with self.assertRaisesRegex(RuntimeError, LOCKED):
            self.execute()
        self.unchanged(self.a, "A_EDIT copied before failure")
        self.check_rejected("copy")
        self.b.locked = False
        self.execute()
        self.check_accepted(self.copied)

    def test_flatten_locked_second(self):
        self.prepare()
        with self.assertRaisesRegex(RuntimeError, LOCKED):
            self.execute(flatten=True)
        self.assertEqual(len(list(self.a.each_inst())), 1, "A_EDIT flattened before failure")
        self.assertIsNotNone(self.layout.cell("LEAF_A"), "LEAF_A pruned before failure")
        self.check_rejected("flatten")
        self.b.locked = False
        self.select_children()
        self.execute(flatten=True)
        self.check_accepted(self.flattened)

    def test_detached_copy_layer_locked_second(self):
        # Without a guard, opening the transaction drops Redo before the edit
        # starts (db::Manager). The failure must still leave no partial edit
        # and no extra Undo step.
        self.prepare(attach=False)
        with self.assertRaisesRegex(RuntimeError, LOCKED):
            self.execute()
        state = self.state()
        self.assertEqual(state, dict(self.pre, redo=False))
        self.unchanged(self.a, "A_EDIT copied before failure")
        self.check_files("detached")
        window.call_menu("cm_undo")
        self.assertTrue(self.top.shapes(self.m2).is_empty(), "Undo reached the seed edit")

    def test_copy_layer_flat_into_locked_cell(self):
        # The first insert fails. Its undo entry must not be queued, or the
        # rollback fails on the locked cell and the whole history is lost.
        self.prepare()
        self.b.locked = False
        self.top.locked = True
        self.pre = dict(self.state(), locked=False)
        for mode in (0, 1):
            with self.assertRaisesRegex(RuntimeError, TOP_LOCKED):
                self.execute(mode=mode)
            # Redo replays the seed into TOP78, so it waits for the unlock.
            self.check_rejected(f"flat{mode}", replay=False)
        self.top.locked = False
        self.check_replay()

    def run_script(self, edit):
        dialogs = []

        def close():
            dialog = app.activeModalWidget()
            if dialog:
                dialogs.append(dialog.windowTitle)
                dialog.reject()

        action = ScriptEdit()
        action.edit = edit
        timer = pya.QTimer(panel.widget)
        timer.timeout += close
        timer.start(30)
        try:
            # Qt dispatch: the exception ends in the UI handler, not in Python.
            action.trigger()
        finally:
            timer.stop()
            timer.timeout -= close
            settle()
        return dialogs

    def copy_script(self, fail=None):
        def edit():
            self.view.transaction("Script copy")
            for cell in (self.a, self.b, self.la, self.lb):
                # Shapes.insert(Shapes) defers the insert to a destructor in
                # the same layout, which aborts on a locked cell. Insert each.
                for shape in cell.shapes(self.m1).each():
                    cell.shapes(self.m2).insert(shape)
                if fail:
                    raise RuntimeError(fail)
            self.view.commit()
        return edit

    def test_script_exception_locked_second(self):
        # A script leaves its transaction open. close_transaction() must roll it
        # back rather than commit A_EDIT as an undoable step.
        self.prepare()
        self.assertEqual(self.run_script(self.copy_script()), ["Script Error"])
        self.unchanged(self.a, "A_EDIT committed by the handler")
        self.unchanged(self.b, "locked B_LOCKED changed")
        self.check_rejected("script")
        # Legal control: the same script succeeds once the cell is unlocked.
        self.b.locked = False
        self.assertEqual(self.run_script(self.copy_script()), [])
        self.check_accepted(self.copied)

    def test_script_exception_after_first_cell(self):
        # The same unwind without a locked cell: a plain script error.
        self.prepare()
        self.b.locked = False
        self.pre = dict(self.state(), locked=False)
        self.assertEqual(self.run_script(self.copy_script("script failed")), ["Script Error"])
        self.unchanged(self.a, "A_EDIT committed by the handler")
        self.check_rejected("plain")

    def locked_instances(self, attach):
        empty = self.layout.create_cell("EMPTY")
        self.top.insert(pya.CellInstArray(empty.cell_index(), T()))

        def insert():
            self.b.insert(pya.CellInstArray(empty.cell_index(), T(5000, 50000)))

        def replace():
            next(self.b.each_inst()).trans = T(1000, 0)

        def delete():
            next(self.b.each_inst()).delete()

        def edit(change):
            def run():
                self.view.transaction("Script instances")
                m2 = self.a.shapes(self.m2)
                m2.insert(next(m2.each()), T(1000, 0))
                change()
                self.view.commit()
            return run

        self.prepare(attach)
        for change in (insert, replace, delete, self.b.clear_insts):
            with self.subTest(change=change.__name__):
                # penguin/test fails on a line that starts with the expected "ERROR:".
                print(change.__name__, end=" ", flush=True)
                self.assertEqual(self.run_script(edit(change)), ["Script Error"])
                # Stock rollback drops Redo when no guard is attached.
                self.assertEqual(self.state(), dict(self.pre, redo=attach))
        if attach:
            self.check_replay()
        # Legal control: one Undo step once the cell is unlocked.
        self.b.locked = False
        self.assertEqual(self.run_script(edit(insert)), [])
        self.assertNotEqual(canonical(self.layout), self.before)
        window.call_menu("cm_undo")
        self.assertEqual(canonical(self.layout), self.before)

    def test_script_locked_instances(self):
        self.locked_instances(True)

    def test_detached_script_locked_instances(self):
        self.locked_instances(False)

    def test_flatten_instances_locked_second(self):
        # One level only, so the wrapper's child goes in as an instance.
        empty, wrapper = self.layout.create_cell("EMPTY"), self.layout.create_cell("WRAPPER")
        wrapper.insert(pya.CellInstArray(empty.cell_index(), T()))
        for cell in (self.a, self.b):
            cell.insert(pya.CellInstArray(wrapper.cell_index(), T(0, 100000)))
        self.prepare()

        def select():
            paths = []
            for cell in (self.a, self.b):
                path = pya.ObjectInstPath()
                path.cv_index, path.top = 0, self.top.cell_index()
                for parent, child in ((self.top, cell), (cell, wrapper)):
                    path.append_path(pya.InstElement(next(i for i in parent.each_inst()
                                                          if i.cell_index == child.cell_index())))
                paths.append(path)
            self.view.object_selection = paths

        def flatten():
            # Qt dispatch: the UI handler reports the error and closes the transaction.
            errors = []

            def answer():
                dialog = app.activeModalWidget()
                if dialog:
                    fields = {w.objectName: w for w in app.allWidgets() if w.isVisible() and w.window() == dialog}
                    if "first_level_rb" in fields:
                        fields["first_level_rb"].checked = True
                    else:
                        errors.append(dialog.text)
                    dialog.accept()

            timer = pya.QTimer(panel.widget)
            timer.timeout += answer
            timer.start(30)
            try:
                window.menu().action("edit_menu.selection_menu.flatten_insts").trigger()
            finally:
                timer.stop()
                timer.timeout -= answer
                settle()
            return errors

        select()
        self.assertRegex(" ".join(flatten()), LOCKED)
        self.assertEqual(self.state(), self.pre)
        self.check_replay()
        self.b.locked = False
        select()
        self.assertEqual(flatten(), [])
        self.assertEqual([c.name for c in (self.a, self.b) for i in c.each_inst()
                          if i.cell_index == wrapper.cell_index()], [])
        window.call_menu("cm_undo")
        self.assertEqual(canonical(self.layout), self.before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ExceptionRollback)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Exception rollback failed")
