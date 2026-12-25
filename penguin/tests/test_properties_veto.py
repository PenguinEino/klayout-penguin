# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic Qt Object Properties edits through the native TR-1um commit guard."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stock_gui import StockGui, app, qt, settle, window


class PropertiesVeto(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise RuntimeError("Requires Qt offscreen")
        ui.panel.timer.stop()
        StockGui.setUpClass()

    def open_properties(self, mirror=False, duplicate=False, legal_gap=False, redo=False):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.manager = window.manager()
        ly = cv.layout()
        self.top = ly.create_cell("TOP")
        cv.cell = self.top
        self.layer = ly.layer(*editor.LAYERS["M1"])
        self.other = ly.layer(255, 0)
        shapes = self.top.shapes(self.layer)
        left = shapes.insert(pya.Box(-15000, -2000, -9000, 2000))
        x = 14000 if legal_gap else 9000
        right = shapes.insert(pya.Box(x, -2000, x + 6000, 2000))
        left.set_property(editor.NET, editor.PREFIX + "A")
        right.set_property(editor.NET, editor.PREFIX + "B")

        def path():
            obj = pya.ObjectInstPath()
            obj.cv_index, obj.top = self.view.active_cellview_index, self.top.cell_index()
            return obj

        if not mirror:
            if duplicate:
                shapes.insert(left)
            selected = [path(), path()]
            for obj, shape in zip(selected, (left, right)):
                obj.layer, obj.shape = self.layer, shape
        else:
            child = ly.create_cell("BRIDGE")
            child.shapes(self.layer).insert(pya.Box(-12000, 3000, 12000, 5000))
            array = pya.CellInstArray(child.cell_index(), pya.Trans(0, 4000))
            inst = self.top.insert(array)
            if duplicate:
                self.top.insert(array)
            selected = [path()]
            selected[0].append_path(pya.InstElement.new_i(inst))

        self.ed = editor.Editor(self.view, self.top)
        self.addCleanup(self.ed.close)
        self.assertTrue(self.ed.protect and self.ed.mode == "Enforce")
        self.view.add_missing_layers()
        self.view.zoom_box(pya.DBox(-22, -14, 22, 14))
        self.view.switch_mode("select")
        self.view.clear_transactions()
        if redo:
            self.insert_marker()
            window.cm_undo()
            self.assertTrue(self.manager.has_redo())
        self.view.object_selection = selected
        settle()
        self.original = self.state()
        self.show_properties()
        self.addCleanup(self.close_dialog)

    def show_properties(self):
        window.call_menu("cm_show_properties")
        settle()
        self.dialog, = (w for w in app.topLevelWidgets()
                        if w.isVisible() and w.objectName == "properties_dialog")
        self.dialog.activateWindow()
        self.fields = {w.objectName: w for w in app.allWidgets()
                       if w.isVisible() and w.window() == self.dialog}
        if self.fields["apply_to_all_cbx"].checked:
            self.fields["apply_to_all_cbx"].click()
        settle()

    def close_dialog(self):
        if self.dialog.isVisible():
            self.fields["cancel_button"].click()
            settle()

    def state(self, top=None):
        top = self.top if top is None else top
        m1 = top.layout().find_layer(*editor.LAYERS["M1"])
        return (sorted(str(s) for s in top.shapes(m1).each()),
                sorted((i.cell.name, str(i.trans)) for i in top.each_inst()))

    def check_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            file = str(Path(directory) / "properties.gds")
            self.top.write(file)
            restored = pya.Layout()
            restored.read(file)
            self.assertEqual(self.state(restored.cell("TOP")), self.state())

    def x2(self, value):
        field = self.fields["x2_le_1"]
        field.setFocus()
        settle()
        self.assertTrue(field.hasFocus())
        field.selectAll()
        field.insert(str(value))
        for event in (pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
            app.sendEvent(field, pya.QKeyEvent(event, int(qt.Key_Tab), qt.NoModifier))
        settle()
        if self.dialog.isVisible():
            self.dialog.repaint()
            settle()
        self.assertFalse(self.view.is_transacting())

    def check_boxes(self, a, b, current):
        self.assertEqual(float(self.fields["x2_le_1"].text), current)
        selected = [o.shape for o in self.view.object_selection]
        self.assertEqual(sorted(str(s) for s in selected), self.state()[0])
        self.assertEqual({s.property(editor.NET): s.box.right for s in selected},
                         {editor.PREFIX + "A": a * 1000, editor.PREFIX + "B": b * 1000})

    def finish(self, cancel=False):
        edited = self.state()
        self.assertNotEqual(edited, self.original)
        self.fields["cancel_button" if cancel else "ok_button"].click()
        settle()
        self.assertFalse(self.dialog.isVisible())
        if not cancel:
            self.assertEqual(self.state(), edited)
            self.check_reload()
            window.cm_undo()
            settle()
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.manager.has_undo())
        self.assertTrue(self.manager.has_redo())
        self.check_reload()
        window.cm_redo()
        settle()
        self.assertEqual(self.state(), edited)
        self.assertFalse(self.manager.has_redo())

    def test_veto_repaint_next_retry_and_undo(self):
        self.open_properties()
        self.x2(10)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertIn("Short", self.ed.rejected)
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.manager.has_undo() or self.manager.has_redo())
        self.check_boxes(-9, 15, -9)
        self.fields["next_button"].click()
        settle()
        self.check_boxes(-9, 15, 15)
        self.fields["prev_button"].click()
        self.x2(-7)
        self.check_boxes(-7, 15, -7)
        self.x2(10)
        self.assertTrue(self.ed.guard.vetoed)
        self.check_boxes(-7, 15, -7)
        self.fields["next_button"].click()
        self.x2(17)
        self.check_boxes(-7, 17, 17)
        self.finish()

    def test_ok_after_veto(self):
        self.open_properties()
        self.x2(10)
        self.check_boxes(-9, 15, -9)
        self.fields["ok_button"].click()
        settle()
        self.assertFalse(self.dialog.isVisible())
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.manager.has_undo() or self.manager.has_redo())
        self.check_reload()

    def test_cancel_both_changes(self):
        self.open_properties()
        self.x2(-7)
        self.fields["next_button"].click()
        self.x2(17)
        self.check_boxes(-7, 17, 17)
        self.finish(cancel=True)

    def insert_marker(self):
        self.view.transaction("Independent marker")
        self.top.shapes(self.other).insert(pya.Box(0, 0, 1000, 1000))
        self.view.commit()

    def test_pending_ok_and_next_preserve_redo(self):
        self.open_properties(redo=True)
        for button in ("ok_button", "next_button"):
            # Exercise final apply directly, without editingFinished on Tab.
            self.fields["x2_le_1"].text = "10"
            self.fields[button].click()
            settle()
            self.assertTrue(self.dialog.isVisible())
            self.assertTrue(self.ed.guard.vetoed)
            self.check_boxes(-9, 15, -9)
        self.close_dialog()
        self.assertFalse(self.manager.has_undo())
        window.cm_redo()
        self.assertEqual(self.top.shapes(self.other).size(), 1)

    def test_intervening_history_is_separate(self):
        self.open_properties()
        self.x2(-7)
        first = self.state()
        self.insert_marker()
        self.x2(-6)
        self.check_boxes(-6, 15, -6)
        self.close_dialog()
        self.assertEqual(self.state(), first)
        self.assertEqual(self.top.shapes(self.other).size(), 1)
        window.cm_undo()
        self.assertEqual(self.top.shapes(self.other).size(), 0)
        self.assertEqual(self.state(), first)
        window.cm_undo()
        self.assertEqual(self.state(), self.original)

    def test_external_short_closes_before_repaint_and_next(self):
        self.open_properties()
        self.x2(-7)
        first = self.state()
        self.view.transaction("Independent short")
        self.top.shapes(self.layer).insert(pya.Box(-12000, -1000, 12000, 1000))
        self.view.commit()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertIn("Short", self.ed.rejected)
        self.assertFalse(self.view.has_selection())
        # Exercise a synchronous paint and button dispatch, before queued events.
        self.dialog.repaint()
        self.fields["next_button"].click()
        settle()
        self.assertFalse(self.dialog.isVisible())
        self.assertEqual(self.state(), first)
        self.assertFalse(self.manager.has_redo())
        window.cm_undo()
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.manager.has_undo())
        window.cm_redo()
        self.assertEqual(self.state(), first)

    def check_selection_callback(self, replace):
        self.open_properties()
        restored = []

        def change_selection():
            if restored or not self.ed.guard.vetoed or self.view.selection_size() != 2:
                return
            restored.extend(self.view.object_selection)
            self.view.object_selection = []
            if replace:
                self.view.object_selection = restored

        self.view.on_selection_changed += change_selection
        try:
            self.x2(10)
        finally:
            self.view.on_selection_changed -= change_selection
        self.assertEqual(len(restored), 2)
        self.assertIn("Short", self.ed.rejected)
        self.assertFalse(self.dialog.isVisible())
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.manager.has_undo() or self.manager.has_redo())
        self.assertEqual(self.view.selection_size(), 2 if replace else 0)
        if not replace:
            self.view.object_selection = restored
        self.show_properties()
        # Rollback can change the order of the two shapes on reopening.
        first = float(self.fields["x2_le_1"].text)
        self.assertIn(first, (-9, 15))
        self.check_boxes(-9, 15, first)
        self.x2(first + 2)
        self.fields["next_button"].click()
        settle()
        if first == -9:
            self.check_boxes(-7, 15, 15)
        else:
            self.check_boxes(-9, 17, -9)
        self.finish(cancel=True)

    def test_clear_on_restored_selection(self):
        self.check_selection_callback(False)

    def test_replace_on_restored_selection(self):
        self.check_selection_callback(True)

    def test_external_unselect_then_reopen(self):
        self.open_properties()
        left, right = sorted(self.view.object_selection, key=lambda o: o.shape.box.left)
        self.view.unselect_object(left)
        self.assertFalse(self.dialog.isVisible())
        settle()
        self.assertEqual([o.shape for o in self.view.object_selection], [right.shape])
        self.show_properties()
        self.assertEqual(float(self.fields["x2_le_1"].text), 15)
        self.x2(17)
        self.assertEqual(sorted(s.box.right for s in self.top.shapes(self.layer).each()),
                         [-9000, 17000])
        self.finish()

    def test_external_reselection_same_count(self):
        self.open_properties()
        self.x2(-7)
        first = self.state()
        self.view.transaction("Two independent markers")
        markers = self.top.shapes(self.other)
        replacement = []
        for x in (0, 3000):
            obj = pya.ObjectInstPath()
            obj.cv_index, obj.top = self.view.active_cellview_index, self.top.cell_index()
            obj.layer = self.other
            obj.shape = markers.insert(pya.Box(x, 0, x + 1000, 1000))
            replacement.append(obj)
        self.view.commit()
        self.assertFalse(self.ed.guard.vetoed)
        self.assertTrue(self.dialog.isVisible())
        self.fields["x2_le_1"].text = "-6"
        expected = sorted(str(o.shape) for o in replacement)
        self.view.object_selection = replacement
        self.fields["next_button"].click()
        self.dialog.repaint()
        settle()
        self.assertFalse(self.dialog.isVisible())
        self.assertEqual(self.state(), first)
        self.assertEqual(sorted(str(o.shape) for o in self.view.object_selection), expected)
        self.assertEqual(sorted(str(s) for s in markers.each()), expected)
        window.cm_undo()
        self.assertEqual(markers.size(), 0)
        self.assertEqual(self.state(), first)
        window.cm_undo()
        self.assertEqual(self.state(), self.original)

    def test_mirror_veto(self):
        self.open_properties(mirror=True)
        self.fields["mirror_cbx"].click()
        settle()
        self.dialog.repaint()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertIn("Short", self.ed.rejected)
        self.assertFalse(self.fields["mirror_cbx"].checked)
        self.assertEqual(self.view.selection_size(), 1)
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.manager.has_undo() or self.manager.has_redo())
        self.close_dialog()
        self.check_reload()

    def test_mirror_legal(self):
        self.open_properties(mirror=True, legal_gap=True)
        self.fields["mirror_cbx"].click()
        settle()
        self.assertTrue(self.fields["mirror_cbx"].checked, self.ed.rejected)
        self.assertTrue(next(self.top.each_inst()).trans.is_mirror())
        self.finish()

    def test_mirror_history_veto(self):
        self.open_properties(mirror=True, legal_gap=True)
        self.fields["mirror_cbx"].click()
        settle()
        self.fields["ok_button"].click()
        settle()
        edited = self.state()
        self.assertNotEqual(edited, self.original)

        class Reject(pya.EditorCheck):
            def history(self, before, undo):
                return before

        guard = Reject()
        guard.watch(self.top.layout())
        try:
            self.manager.undo()
            self.assertEqual(self.state(), edited)
            self.assertTrue(self.manager.has_undo())
            selected, = self.view.object_selection
            self.assertTrue(selected.inst().trans.is_mirror())
        finally:
            guard.detach()
        window.cm_undo()
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.view.has_selection())
        window.cm_redo()
        self.assertEqual(self.state(), edited)

    def check_ambiguous(self):
        settle()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertFalse(self.dialog.isVisible())
        self.assertFalse(self.view.has_selection())
        self.assertEqual(self.state(), self.original)
        self.assertFalse(self.manager.has_undo() or self.manager.has_redo())

    def test_unselected_identical_shape(self):
        self.open_properties(duplicate=True)
        self.x2(10)
        self.check_ambiguous()

    def test_unselected_identical_instance(self):
        self.open_properties(mirror=True, duplicate=True)
        self.fields["mirror_cbx"].click()
        self.check_ambiguous()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PropertiesVeto)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Object Properties veto regression")
