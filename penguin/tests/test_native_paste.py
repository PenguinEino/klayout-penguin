# SPDX-License-Identifier: GPL-3.0-or-later
"""Native clipboard placement with real offscreen gestures and an opt-in hook."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from test_move_veto import Witness
from test_native_preflight import NativePreflight
from test_stock_gui import app, qt, settle, window


def value(shape):
    return str(shape), shape.prop_id, dict(shape.properties())


class Predicate(pya.EditorHooks):
    def can_defer_paste(self, cv):
        self.begins += 1
        return self.enabled and cv == window.current_view().active_cellview()

    def veto_paste(self, cv, layer_indices, shapes):
        self.bounds = [shape.bbox().dup() for shape in shapes]
        self.batches.append((window.current_view().is_transacting(), list(layer_indices), list(map(value, shapes))))
        return self.reject


class NativePaste(unittest.TestCase):
    state, mouse, key = gui.StockGui.state, gui.StockGui.mouse, gui.StockGui.key
    mode, command = gui.StockGui.mode, gui.StockGui.command
    select_left, begin_interactive = gui.StockGui.select_left, gui.StockGui.begin_interactive
    add = NativePreflight.add

    @classmethod
    def setUpClass(cls):
        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="native-paste-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()
        cls.hook = Predicate()
        cls.hook.register("test.native.paste")

    def setUp(self):
        self.hook.enabled = self.hook.reject = True
        self.hook.batches, self.hook.begins = [], 0
        gui.StockGui.setUp(self)
        self.watch = Witness()
        self.watch.watch(self.top.layout())
        self.addCleanup(self.watch.detach)
        self.view.on_geometry_changed += self.watch.changed
        self.addCleanup(self.stop_observing)
        self.source = [value(s) for s in self.shapes.each()]

    def stop_observing(self):
        self.view.on_geometry_changed -= self.watch.changed

    def unchanged(self):
        self.assertFalse(self.view.is_transacting())
        self.assertEqual(self.watch.counts(), (0, 0, 0))
        self.assertEqual(self.source, list(map(value, self.shapes.each())))

    def stage(self, duplicate=True):
        self.begin_interactive(duplicate)
        self.unchanged()
        self.assertFalse(self.view.has_selection())
        self.assertEqual(self.view.mode_name(), "move")
        self.assertTrue(self.hook.begins)

    def test_duplicate(self):
        self.stage()
        self.mouse(0, 6, click=False)
        self.unchanged()
        self.assertFalse(self.hook.batches)
        self.mouse(12, 0)
        self.unchanged()
        self.assertEqual(self.view.selection_size(), 1)
        selected = self.view.object_selection[0]
        self.assertEqual(selected.shape.bbox().center(), pya.Point(-12000, 0))
        transacting, layers, shapes = self.hook.batches[0]
        self.assertFalse(transacting)
        self.assertEqual(layers, [selected.layer])
        self.assertEqual(shapes[0][1:], value(selected.shape)[1:])
        self.assertEqual(self.hook.bounds, [pya.Box(9000, -2000, 15000, 2000)])

    def test_accept(self):
        self.stage(False)
        self.hook.reject = False
        self.mouse(0, 6)
        self.assertEqual(self.watch.starts, 1)
        self.assertEqual(self.watch.checks, 1)
        self.assertEqual(self.view.selection_size(), 1)
        selected = self.view.object_selection[0]
        self.assertEqual(selected.shape.bbox().center(), pya.Point(0, 6000))
        self.assertEqual(self.hook.batches, [(False, [selected.layer], [value(selected.shape)])])
        after = self.state()
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)
        self.command("cm_redo")
        self.assertEqual(self.state(), after)

    def test_plain(self):
        self.select_left()
        self.command("cm_copy")
        self.mouse(12, 0)
        before = value(self.view.object_selection[0].shape)
        self.command("cm_paste")
        self.unchanged()
        self.assertEqual(value(self.view.object_selection[0].shape), before)
        self.assertEqual(len(self.hook.batches), 1)
        self.assertNotEqual(self.hook.batches[0][2][0], before)

    def test_cancel(self):
        for action in ("cm_delete", "cm_cut", "cm_undo", "cm_duplicate", "escape", "tool"):
            with self.subTest(action=action):
                self.stage()
                self.mouse(0, 6, click=False)
                if action == "escape":
                    self.key(qt.Key_Escape)
                elif action == "tool":
                    self.mode("box")
                else:
                    self.command(action)
                self.unchanged()
                self.assertFalse(self.view.has_selection())
                self.assertFalse(self.hook.batches)

    def test_disabled_during_drag(self):
        self.stage()
        self.hook.enabled = False
        self.mouse(0, 6)
        self.unchanged()
        self.assertFalse(self.hook.batches)

    def test_no_opt_in(self):
        self.hook.enabled = False
        self.begin_interactive(True)
        self.assertTrue(self.view.is_transacting())
        self.assertEqual(self.shapes.size(), 3)
        self.command("cm_cancel")
        self.assertEqual(self.state(), self.original)

    def test_plain_duplicate_and_clipboard(self):
        self.mode("select")
        self.mouse(12, 0)
        sentinel = value(self.view.object_selection[0].shape)
        self.command("cm_copy")
        self.select_left()
        source = value(self.view.object_selection[0].shape)
        self.command("cm_duplicate")
        self.unchanged()
        self.assertEqual(value(self.view.object_selection[0].shape), source)
        self.command("cm_duplicate_interactive")
        self.mouse(12, 0)
        self.unchanged()
        self.assertEqual(value(self.view.object_selection[0].shape), source)
        self.command("cm_paste")
        self.assertEqual(self.hook.batches[-1][2], [sentinel])
        self.unchanged()

    def test_keyboard_undo_and_redo_branch(self):
        self.hook.reject = False
        self.stage()
        self.mouse(0, 6)
        after = self.state()
        self.command("cm_undo")
        self.hook.reject = True
        before = self.watch.counts()
        self.begin_interactive(True)
        self.mouse(0, 6, click=False)
        import time
        time.sleep(.25)
        settle()
        self.command("cm_redo")
        self.assertEqual(self.state(), self.original)
        self.key(qt.Key_Z, qt.ControlModifier)
        self.assertFalse(self.view.has_selection())
        self.assertEqual(self.watch.counts(), before)
        self.assertTrue(window.manager().has_redo())
        self.begin_interactive(True)
        self.mouse(12, 0)
        self.assertEqual(self.watch.counts(), before)
        self.command("cm_redo")
        self.assertEqual(self.state(), after)

    def test_toolbar(self):
        self.stage()
        self.mouse(-13, 1, click=False)
        fields = {w.text.rstrip("0").rstrip("."): w for w in app.allWidgets()
                  if w.isVisible() and w.inherits("QLineEdit") and not w.objectName and w.text}
        dx, dy = fields["-1"], fields["1"]
        dx.text, dy.text = "24", "0"
        app.sendEvent(dx.parentWidget(), pya.QKeyEvent(pya.QEvent.KeyPress, int(qt.Key_Return), qt.NoModifier))
        settle()
        self.unchanged()
        self.assertEqual(self.hook.bounds, [pya.Box(9000, -2000, 15000, 2000)])
        self.assertEqual(self.view.selection_size(), 1)

    def test_menu_transform(self):
        from test_selection_preflight import Selection
        for name, values in [("cm_sel_move", dict(disp_x_le="24", disp_y_le="0")),
                             ("cm_sel_move_to", dict(x_le="12", y_le="0"))]:
            with self.subTest(name=name):
                self.view.cancel()
                self.stage(False)
                self.mouse(0, 6, click=False)
                Selection.fill_dialog(self, name, values)
                self.unchanged()
                self.assertEqual(self.hook.bounds, [pya.Box(9000, -2000, 15000, 2000)])

    def apply_dialog(self, name, values, *, accepted=False, cancel=False):
        visible, errors = [], []

        def apply():
            dialog = app.activeModalWidget()
            try:
                widgets = [w for w in app.allWidgets() if w.isVisible() and w.window() == dialog]
                fields = {w.objectName: w for w in widgets}
                for key, value in values.items():
                    fields[key].text = value
                next(w for w in widgets if w.inherits("QPushButton") and "Apply" in w.text).click()
                visible.append(dialog.isVisible())
                if visible[-1]:
                    if cancel:
                        dialog.reject()
                        return
                    if name == "cm_sel_move":
                        fields["disp_x_le"].text, fields["disp_y_le"].text = "2", "0"
                    dialog.accept()
            except Exception as exc:
                errors.append(exc)
                if dialog:
                    dialog.reject()

        timer = pya.QTimer(self.canvas)
        timer.singleShot = True
        timer.timeout += apply
        timer.start(40)
        self.command(name)
        if errors:
            raise errors[0]
        self.assertEqual(visible, [accepted])

    def test_rejected_apply_closes_dialog(self):
        for name, values in [("cm_sel_move", dict(disp_x_le="0", disp_y_le="6")),
                             ("cm_sel_free_rot", dict(edit="90")),
                             ("cm_sel_scale", dict(edit="0.5"))]:
            with self.subTest(name=name):
                self.view.cancel()
                self.stage()
                self.hook.batches.clear()
                self.apply_dialog(name, values)
                self.assertEqual(len(self.hook.batches), 1)
                self.unchanged()
                self.assertEqual(self.view.object_selection[0].shape.bbox().center(), pya.Point(-12000, 0))

    def test_accepted_apply_then_ok_moves_copy(self):
        self.stage()
        self.hook.reject = False
        self.apply_dialog("cm_sel_move", dict(disp_x_le="0", disp_y_le="6"), accepted=True)
        self.assertEqual(len(self.hook.batches), 1)
        self.assertEqual((self.watch.starts, self.watch.checks), (2, 2))
        self.assertEqual(self.view.object_selection[0].shape.bbox().center(), pya.Point(-10000, 6000))
        self.command("cm_undo")
        self.assertIn(pya.Point(-12000, 6000), [s.bbox().center() for s in self.shapes.each()])
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)

    def test_right_click_enter(self):
        self.stage()
        self.mouse(0, 6, click=False)
        scale = self.view.viewport_width() / self.canvas.width
        point = self.view.viewport_trans() * pya.DPoint(0, 6)
        pos = pya.QPointF(round(point.x / scale), self.canvas.height - 1 - round(point.y / scale))
        for kind, held in [(pya.QEvent.MouseButtonPress, qt.RightButton),
                           (pya.QEvent.MouseButtonRelease, qt.NoButton)]:
            app.sendEvent(self.canvas, pya.QMouseEvent(kind, pos, qt.RightButton, held, qt.NoModifier))
            settle()
        self.hook.reject = False
        self.key(qt.Key_Return)
        shape = self.view.object_selection[0].shape
        self.assertEqual(shape.bbox(), pya.Box(-2000, 3000, 2000, 9000))
        self.assertEqual(self.hook.batches[0][2], [value(shape)])

    def test_cell_switch(self):
        other = self.top.layout().create_cell("OTHER")
        settle()
        self.stage()
        self.cv.cell = other
        settle()
        self.cv.cell = self.top
        settle()
        self.key(qt.Key_Return)
        self.assertFalse(self.hook.batches)
        self.assertFalse(self.view.is_transacting())
        self.assertEqual(self.state(), self.original)
        self.assertTrue(other.is_empty())

    def test_tab_switch(self):
        self.stage()
        other = window.create_layout("TR-1um", 1)
        try:
            other.cell = other.layout().create_cell("EMPTY")
            settle()
        finally:
            window.close_current_view()
            settle()
        self.key(qt.Key_Return)
        self.assertFalse(self.hook.batches)
        self.assertEqual(self.state(), self.original)
        self.assertEqual(self.watch.starts, 0)

    def test_layout_change(self):
        self.stage()
        self.mouse(0, 6, click=False)
        self.shapes.insert(pya.Box(-10000, 9000, -8000, 11000))
        settle()
        self.key(qt.Key_Return)
        self.assertFalse(self.hook.batches)
        self.assertEqual(self.watch.starts, 0)
        self.assertEqual(self.shapes.size(), 3)

    def test_close_pending_view(self):
        self.select_left()
        self.command("cm_copy")
        other = window.create_layout("TR-1um", 1)
        try:
            top = other.layout().create_cell("DEST")
            other.cell = top
            metal = other.layout().layer(*gui.editor.LAYERS["M1"])
            view = window.current_view()
            view.add_missing_layers()
            settle()
            self.command("cm_paste_interactive")
            self.assertTrue(self.hook.begins)
            self.assertFalse(view.is_transacting())
            self.assertTrue(top.shapes(metal).is_empty())
        finally:
            window.close_current_view()
            settle()
        self.assertFalse(self.hook.batches)
        self.assertEqual(self.state(), self.original)
        self.assertEqual(self.watch.starts, 0)

    def test_nested_clipboard_keeps_native_paste(self):
        layer = self.top.layout().find_layer(*gui.editor.LAYERS["M1"])
        child = self.top.layout().create_cell("CHILD")
        shape = child.shapes(layer).insert(pya.Box(-2000, -2000, 2000, 2000))
        inst = self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(0, 6000)))
        settle()
        obj = pya.ObjectInstPath()
        obj.cv_index, obj.top = self.view.active_cellview_index, self.top.cell_index()
        obj.append_path(pya.InstElement.new_i(inst))
        obj.layer, obj.shape = layer, shape
        self.view.object_selection = [obj]
        self.assertEqual(self.view.selection_size(), 1)
        self.command("cm_copy")
        self.command("cm_paste_interactive")
        self.assertTrue(self.view.is_transacting())
        self.assertEqual(self.shapes.size(), 3)
        self.assertEqual(self.hook.begins, 0)
        self.command("cm_cancel")
        self.assertEqual(self.state(), self.original)

    def instance_copy(self, deep=True, clone=False, duplicate=True):
        layout = self.top.layout()
        child = layout.create_cell("MARK")
        child.shapes(layout.layer(255, 0)).insert(pya.Box(-1000, -1000, 1000, 1000))
        inst = self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(0, 8000)))
        inst.set_property(81, "custom")
        self.ed.refresh()
        self.view.add_missing_layers()
        self.view.max_hier()
        self.view.set_config("edit-hier-copy-mode", "1" if deep else "0")
        settle()
        if clone:
            index = window.current_view_index
            window.clone_current_view()
            self.other = window.current_view()
            self.addCleanup(self.close_clone)
            window.current_view_index = index
            settle()
            self.assertEqual(self.view, window.current_view())
        # Inspect both cell trees, including a hidden clone, without changing tabs.
        self.trees = [w for w in app.allWidgets() if w.objectName == "tree" and
                      w.inherits("QTreeView") and w.model and w.model.rowCount() == 1 and
                      w.model.index(0, 0).data().strip() == "STOCK"]
        self.assertEqual(len(self.trees), 2 if clone else 1)
        self.assert_tree(1)
        window.activateWindow()
        self.canvas.setFocus()
        settle()
        obj = pya.ObjectInstPath()
        obj.cv_index, obj.top = self.view.active_cellview_index, self.top.cell_index()
        obj.append_path(pya.InstElement.new_i(inst))
        self.view.object_selection = [obj]
        if not duplicate:
            self.command("cm_copy")
        # Qt can catch a failed model reset and still let the command succeed.
        with tempfile.TemporaryFile() as log:
            saved = os.dup(2)
            try:
                os.dup2(log.fileno(), 2)
                self.command("cm_duplicate_interactive" if duplicate else "cm_paste_interactive")
                self.assertTrue(self.view.is_transacting())
                self.mouse(9, 8, click=False)
            finally:
                os.dup2(saved, 2)
                os.close(saved)
            log.seek(0)
            diagnostic = log.read().decode()
        self.assertNotIn("ERROR:", diagnostic, diagnostic)

    def close_clone(self):
        if not self.other._destroyed():
            self.other.close()

    def assert_tree(self, count):
        self.assertFalse(self.view.is_transacting())
        instances = list(self.top.each_inst())
        self.assertEqual([i.property(81) for i in instances], ["custom"] * count)
        expected = sorted({i.cell.name for i in instances})
        for tree in self.trees:
            model = tree.model
            self.assertEqual(model.rowCount(), 1)
            root = model.index(0, 0)
            self.assertEqual(root.data().strip(), "STOCK")
            self.assertEqual(sorted(model.index(i, 0, root).data().strip()
                                    for i in range(model.rowCount(root))), expected)

    def test_reference_duplicate(self):
        self.instance_copy(deep=False)
        self.mouse(9, 8)
        self.assert_tree(2)

    def test_instance_copy_history(self):
        self.instance_copy(clone=True)
        self.mouse(9, 8)
        self.assert_tree(2)
        self.assertEqual(len({i.cell.name for i in self.top.each_inst()}), 2)
        self.command("cm_undo")
        self.assert_tree(1)
        self.command("cm_redo")
        self.assert_tree(2)

    def test_instance_paste_escape(self):
        self.instance_copy(clone=True, duplicate=False)
        self.key(qt.Key_Escape)
        self.assert_tree(1)
        self.assertFalse(window.manager().has_undo())

    def interrupt_duplicate(self, command):
        self.instance_copy(deep=False)
        self.command(command)
        self.assert_tree(1)
        self.assertFalse(self.view.has_selection())
        self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
        self.assertEqual((self.watch.starts, self.watch.checks), (1, 0))

    def test_delete_pending_duplicate(self):
        self.interrupt_duplicate("cm_delete")

    def test_cut_pending_duplicate(self):
        self.interrupt_duplicate("cm_cut")

    def test_duplicate_pending_duplicate(self):
        self.interrupt_duplicate("cm_duplicate")

    def test_interactive_duplicate_pending_duplicate(self):
        self.interrupt_duplicate("cm_duplicate_interactive")

    def detach_during_duplicate(self, *, apply):
        self.instance_copy(deep=False)
        self.ed.guard.detach()
        self.watch.detach()
        if apply:
            self.apply_dialog("cm_sel_move", dict(disp_x_le="0", disp_y_le="4"))
        else:
            self.mouse(9, 8)
        self.assert_tree(1)
        self.assertFalse(self.view.has_selection())
        self.assertFalse(window.manager().has_undo() or window.manager().has_redo())

    def test_detach_before_apply(self):
        self.detach_during_duplicate(apply=True)

    def test_detach_before_click(self):
        self.detach_during_duplicate(apply=False)

    def test_end_hook_transaction(self):
        class Interrupt(pya.EditorHooks):
            armed = False

            def end_edit(hook):
                if hook.armed:
                    hook.armed = False
                    view = window.current_view()
                    view.transaction("Separate")
                    top = view.active_cellview().cell
                    top.shapes(top.layout().layer(254, 0)).insert(pya.Box(-1000, -1000, 1000, 1000))

        hook = Interrupt()
        hook.register("test.native.paste.interrupt")
        self.instance_copy(deep=False)
        hook.armed = True
        try:
            self.apply_dialog("cm_sel_move", dict(disp_x_le="0", disp_y_le="4"))
            self.assertFalse(hook.armed)
            self.assertTrue(self.view.is_transacting())
        finally:
            hook.armed = False
            if self.view.is_transacting():
                self.view.commit()
        marker = self.top.shapes(self.top.layout().layer(254, 0))
        self.assertEqual(marker.size(), 1)
        self.command("cm_undo")
        self.assertEqual(marker.size(), 0)
        self.assert_tree(2)
        self.assertCountEqual([i.trans for i in self.top.each_inst()], [pya.Trans(0, 8000), pya.Trans(0, 12000)])
        self.command("cm_undo")
        self.assert_tree(1)
        self.assertFalse(window.manager().has_undo())

    def overlay_duplicate(self, kind, *, mixed=False, handle=False, reject=False):
        if kind == "image":
            self.view.insert_image(pya.Image(2, 2, pya.DCplxTrans(1, 0, False, 3, 5), [0., 1., 0., 1.]))
        else:
            ruler = pya.Annotation()
            ruler.p1, ruler.p2 = pya.DPoint(3, 5), pya.DPoint(6, 7)
            self.view.insert_annotation(ruler)

        def check(copied):
            ys = [5, 11] if copied else [5]
            if kind == "image":
                self.assertEqual(sorted((i.trans.disp.x, i.trans.disp.y) for i in self.view.each_image()),
                                 [(3, y) for y in ys])
            else:
                self.assertEqual(sorted((r.p1.x, r.p1.y, r.p2.x, r.p2.y) for r in self.view.each_annotation()),
                                 [(3, y, 6, y + 2) for y in ys])
            if mixed and copied:
                self.assertEqual(sorted(s.bbox().center().y for s in self.shapes.each()), [0, 0, 6000, 6000])
            else:
                self.assertEqual(self.state(), self.original)

        self.mode("select")
        self.command("cm_select_all")
        if not mixed:
            self.view.clear_object_selection()
        self.view.clear_transactions()
        self.mouse(*((3, 5) if handle else (0, 0)), click=False)
        self.command("cm_duplicate_interactive")
        self.assertEqual(self.view.selection_size(), 3 if mixed else 1)
        self.mouse(2, 9, click=False)
        dx, dy = ("24", "0") if reject else ("0", "6")
        self.apply_dialog("cm_sel_move", dict(disp_x_le=dx, disp_y_le=dy))
        self.assertFalse(self.view.is_transacting() or self.view.has_selection())
        self.assertEqual(self.ed.guard.vetoed, reject)
        check(not reject)
        if reject:
            self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
            return
        self.command("cm_undo")
        check(False)
        self.assertFalse(window.manager().has_undo())
        self.command("cm_redo")
        check(True)

    def test_ruler_duplicate(self):
        self.overlay_duplicate("ruler")

    def test_image_duplicate(self):
        self.overlay_duplicate("image")

    def test_mixed_ruler_duplicate(self):
        self.overlay_duplicate("ruler", mixed=True)

    def test_mixed_image_duplicate(self):
        self.overlay_duplicate("image", mixed=True)

    def test_mixed_ruler_endpoint(self):
        self.overlay_duplicate("ruler", mixed=True, handle=True)

    def test_mixed_image_corner(self):
        self.overlay_duplicate("image", mixed=True, handle=True)

    def test_mixed_ruler_short(self):
        self.overlay_duplicate("ruler", mixed=True, reject=True)

    def test_mixed_image_short(self):
        self.overlay_duplicate("image", mixed=True, reject=True)

    def transformed_duplicate(self, command, expected):
        self.instance_copy(deep=False)
        self.command(command)
        self.assert_tree(2)
        self.assertEqual(self.view.object_selection[0].inst().trans, expected)
        self.assertEqual((self.watch.starts, self.watch.checks), (1, 1))
        self.command("cm_undo")
        self.assert_tree(1)
        self.assertFalse(window.manager().has_undo())
        self.command("cm_redo")
        self.assert_tree(2)
        self.assertCountEqual([i.trans for i in self.top.each_inst()], [pya.Trans(0, 8000), expected])

    def test_rotate_duplicate(self):
        self.transformed_duplicate("cm_sel_rot_cw", pya.Trans(3, False, 0, 8000))

    def test_flip_duplicate(self):
        self.transformed_duplicate("cm_sel_flip_x", pya.Trans(2, True, 0, 8000))

    def test_apply_then_cancel_duplicate(self):
        self.instance_copy()
        self.apply_dialog("cm_sel_move", dict(disp_x_le="0", disp_y_le="4"), accepted=True, cancel=True)
        self.assert_tree(2)
        self.assertEqual(self.view.object_selection[0].inst().trans, pya.Trans(0, 12000))
        self.assertEqual((self.watch.starts, self.watch.checks), (1, 1))
        self.command("cm_undo")
        self.assert_tree(1)
        self.assertFalse(window.manager().has_undo())

    def test_close_clone_during_placement(self):
        self.instance_copy(clone=True, duplicate=False)
        # Closing a tab cancels the drag, then destroys its panel before
        # the queued refresh can run.
        self.trees = [t for t in self.trees if t.isVisible()]
        self.assertEqual(len(self.trees), 1)
        self.other.close()
        settle()
        self.assertTrue(self.other._destroyed())
        self.assert_tree(1)
        self.assertFalse(window.manager().has_undo())
        self.command("cm_paste")
        self.assert_tree(2)

    def reject_instance_copy(self, command=None, **values):
        class Reject(pya.EditorCheck):
            rejected = False

            def validate(self, description):
                self.rejected = True
                return False

        veto = Reject()
        veto.watch(self.top.layout())
        self.addCleanup(veto.detach)
        self.instance_copy()
        if command:
            self.apply_dialog(command, values)
            self.assertFalse(self.view.has_selection())
        else:
            self.mouse(9, 8)
        self.assertTrue(veto.rejected)
        self.assert_tree(1)
        self.assertFalse(window.manager().has_undo())

    def test_instance_copy_rejected(self):
        self.reject_instance_copy()

    def test_instance_apply_rejected(self):
        self.reject_instance_copy("cm_sel_move", disp_x_le="0", disp_y_le="4")

    def test_instance_free_rotate_rejected(self):
        self.reject_instance_copy("cm_sel_free_rot", edit="90")

    def test_instance_scale_rejected(self):
        self.reject_instance_copy("cm_sel_scale", edit="0.5")

    def test_late_guard(self):
        self.stage()
        self.hook.reject = False
        self.mouse(12, 0)
        self.assertEqual(len(self.hook.batches), 1)
        self.assertEqual(self.watch.starts, 1)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.view.is_transacting())

    def test_unguarded(self):
        self.ed.guard.detach()
        self.watch.detach()
        self.begin_interactive(False)
        self.assertFalse(self.hook.begins)
        self.assertEqual(self.shapes.size(), 3)
        self.mouse(0, 6)
        self.assertFalse(self.hook.batches)
        self.assertEqual(self.shapes.size(), 3)

    def test_two_layers(self):
        metal = self.top.layout().layer(*gui.editor.LAYERS["M2"])
        extra = self.top.shapes(metal).insert(pya.Path([pya.Point(-9000, 7000), pya.Point(0, 7000)], 2000))
        extra.set_property(123, "retained")
        self.view.add_missing_layers()
        settle()
        self.watch.starts = self.watch.changes = self.watch.checks = 0
        self.select_left()
        self.add(-6, 7)
        self.assertEqual(self.view.selection_size(), 2)
        self.command("cm_duplicate_interactive")
        self.mouse(-6, 8)
        self.unchanged()
        self.assertEqual(self.view.selection_size(), 2)
        self.assertEqual(len(self.hook.batches), 1)
        _, layers, shapes = self.hook.batches[0]
        self.assertEqual(len(set(layers)), 2)
        self.assertEqual(shapes[layers.index(metal)][1:], value(extra)[1:])

    def test_pair(self):
        self.select_left()
        self.add(12, 0)
        self.command("cm_duplicate_interactive")
        self.mouse(12, 6)
        self.unchanged()
        self.assertEqual(self.view.selection_size(), 2)
        self.assertEqual(len(self.hook.batches), 1)
        self.assertEqual(len(self.hook.batches[0][2]), 2)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativePaste)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native Paste failed")
