# SPDX-License-Identifier: GPL-3.0-or-later
"""Make Array must validate even when it normally drops the undo buffer."""
import os
import unittest

import pya
from penguin import editor, ui

app = pya.QApplication.instance()
panel = ui.panel
window = panel.window


def snapshot(top):
    # Native Undo can reorder the original M1 polygons. Check all layers,
    # geometry, multiplicity and properties independently of storage order.
    return sorted((layer, str(shape), sorted(shape.properties().items()))
                  for layer in top.layout().layer_indices() for shape in top.shapes(layer).each())


def settle():
    for _ in range(4):
        app.processEvents()
    panel.tick()


class ArrayProtection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise RuntimeError("Requires Qt offscreen")
        window.resize(1400, 960)
        window.show()
        settle()

    def exercise(self, count, *, short=False, attached=True):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(settle)
        self.addCleanup(window.close_current_view)
        view = window.current_view()
        top = cv.layout().create_cell("ARRAY_TEST")
        cv.cell = top
        # Adjacent 4 um copies form a continuous A wire. Only the very last
        # copy can overlap B, so the guard must validate the entire array.
        editor.put(top, "A", {"M1": pya.Region(pya.Box(0, 0, 4000, 4000))})
        x = count * 4000 + (-2000 if short else 4000)
        editor.put(top, "B", {"M1": pya.Region(pya.Box(x, 0, x + 4000, 4000))})
        view.clear_transactions()
        for name, y in (("C", 20000), ("D", 40000)):
            view.transaction("Seed " + name)
            editor.put(top, name, {"M2": pya.Region(pya.Box(0, y, 4000, y + 4000))})
            view.commit()
        future = snapshot(top)
        window.call_menu("cm_undo")
        before = snapshot(top)
        if attached:
            panel.add_editor(view, top)
            panel.protected.checked = True
            panel.mode.currentText = "Enforce"
        view.add_missing_layers()
        view.zoom_fit()
        settle()
        manager = window.manager()
        self.assertTrue(manager.has_undo() and manager.has_redo())
        self.assertEqual(editor.snapshot(top, None).report(drc=True), [])
        sel = pya.ObjectInstPath()
        sel.cv_index, sel.top = view.active_cellview_index, top.cell_index()
        sel.layer = top.layout().find_layer(*editor.LAYERS["M1"])
        shapes = top.shapes(sel.layer)
        sel.shape = next(s for s in shapes.each() if s.bbox().left == 0)
        view.object_selection = [sel]
        self.assertEqual(view.selection_size(), 1)
        self.make_array(count)
        self.assertFalse(view.is_transacting())
        after = snapshot(top)
        if short:
            self.assertEqual(shapes.size(), 2, panel.status.text)
            self.assertIn("Short: A, B", panel.status.text)
            self.assertEqual(editor.snapshot(top, None).report(drc=True), [])
            self.assertEqual(after, before)
            self.assertTrue(manager.has_undo() and manager.has_redo())
            window.call_menu("cm_redo")
            self.assertEqual(snapshot(top), future)
            window.call_menu("cm_undo")
            self.assertEqual(snapshot(top), before)
        else:
            self.assertEqual(shapes.size(), count + 1, panel.status.text)
            copies = [s.bbox().left for s in shapes.each() if editor.tag(s, editor.NET) == "A"]
            self.assertEqual(sorted(copies), list(range(0, count * 4000, 4000)))
            self.assertEqual(editor.snapshot(top, None).report(drc=True), [])
            self.assertFalse(manager.has_redo())
            if attached or count < 1000:
                self.assertTrue(manager.has_undo())
                window.call_menu("cm_undo")
                self.assertEqual(snapshot(top), before)
                window.call_menu("cm_redo")
                self.assertEqual(snapshot(top), after)
            else:
                self.assertFalse(manager.has_undo())

    def make_array(self, count):
        done, errors = [], []

        def answer():
            dialog = app.activeModalWidget()
            if not dialog:
                return
            try:
                fields = {w.objectName: w for w in app.allWidgets() if w.window() == dialog}
                fields["mode_tab"].currentIndex = 0
                fields["rows_le"].text = "1"
                fields["columns_le"].text = str(count)
                fields["column_x_le"].text = "4"
                fields["column_y_le"].text = "0"
                dialog.accept()
                done.append(True)
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        timer = pya.QTimer(panel.widget)
        timer.timeout += answer
        timer.start(30)
        try:
            window.call_menu("edt::sel_make_array")
        finally:
            timer.stop()
            timer.timeout -= answer
        settle()
        if errors:
            raise errors[0]
        self.assertEqual(done, [True])

    def test_999_short(self):
        self.exercise(999, short=True)

    def test_1000_short(self):
        self.exercise(1000, short=True)

    def test_999_legal(self):
        self.exercise(999)

    def test_1000_legal(self):
        self.exercise(1000)

    def test_999_detached(self):
        self.exercise(999, attached=False)

    def test_1000_detached(self):
        self.exercise(1000, attached=False)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ArrayProtection)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Make Array protection failed")
