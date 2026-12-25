# SPDX-License-Identifier: GPL-3.0-or-later
"""Guarded Copy Layer and Flatten Cell must not offer an undo-free path."""
import os
import unittest

import pya
from penguin import editor, ui, verify

app = pya.QApplication.instance()
panel = ui.panel
window = panel.window
B, R = pya.Box, pya.Region


def settle():
    for _ in range(4):
        app.processEvents()
    panel.tick()


class RejectFlatten(pya.EditorCheck):
    """Prove even a structurally legal flatten can be rolled back."""
    rejected = False

    def before_edit(self):
        pass

    def validate(self, description):
        self.rejected = True
        return False


class LayerProtection(unittest.TestCase):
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
        self.top = cv.layout().create_cell("LAYER_TEST")
        cv.cell = self.top

    def prepare(self, flatten=False, via=False, attach=True):
        top = self.top
        if flatten:
            sub = top.layout().create_cell("SUB")
            top.insert(pya.CellInstArray(sub.cell_index(), pya.Trans()))
            editor.put(sub, "A", {"M1": R(B(0, 0, 4000, 4000))})
        elif via:
            metal = editor.snapshot(top, None).via(pya.Point(2000, 2000))
            metal["M1"] += R(B(0, 0, 8000, 4000))
            editor.put(top, "A", metal)
        else:
            editor.put(top, "A", {"M1": R(B(0, 0, 4000, 4000))})
            editor.put(top, "B", {"M2": R(B(2000, 0, 6000, 4000))})
        # Existing Undo and Redo branches must both survive rejection.
        self.view.clear_transactions()
        for name, x in (("C", 20000), ("D", 40000)):
            self.view.transaction("Seed " + name)
            editor.put(top, name, {"M2": R(B(x, 0, x + 4000, 4000))})
            self.view.commit()
        self.future = verify.revision(top)
        window.call_menu("cm_undo")
        self.before = verify.revision(top)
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
        if flatten:
            for tree in app.allWidgets():
                if tree.isVisible() and tree.inherits("QTreeView"):
                    idx = tree.model.index(0, 0)
                    if str(idx.data()).strip() == top.name:
                        tree.currentIndex = idx
            settle()
            self.assertEqual(self.view.selected_cells_paths(0), [[top.cell_index()]])

    def execute(self, flatten=False, attached=True):
        seen, errors = [], []

        def answer():
            dialog = app.activeModalWidget()
            if not dialog:
                return
            try:
                f = {w.objectName: w for w in app.allWidgets() if w.isVisible() and w.window() == dialog}
                if "no_button" in f:
                    seen.append("undo")
                    f["no_button"].click()
                    return
                if flatten:
                    f["all_levels_rb"].checked = True
                    f["prune_cb"].checked = True
                else:
                    for field, layer in (("layer_cbx", "M1"), ("layerr_cbx", "M2")):
                        box = f[field]
                        box.currentIndex = next(i for i in range(box.count) if box.itemText(i).startswith(layer + " "))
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
        self.assertEqual(seen, ["options"] if attached else ["options", "undo"])

    def check_rejected(self):
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertTrue(window.manager().has_undo())
        self.assertTrue(window.manager().has_redo())
        window.call_menu("cm_redo")
        self.assertEqual(verify.revision(self.top), self.future)
        window.call_menu("cm_undo")
        self.assertEqual(verify.revision(self.top), self.before)

    def check_accepted(self):
        after = verify.revision(self.top)
        self.assertNotEqual(after, self.before)
        self.assertFalse(window.manager().has_redo())
        self.assertEqual(editor.snapshot(self.top, None).report(drc=True), [])
        window.call_menu("cm_undo")
        self.assertEqual(verify.revision(self.top), self.before)
        window.call_menu("cm_redo")
        self.assertEqual(verify.revision(self.top), after)

    def test_copy_short(self):
        self.prepare()
        self.execute()
        self.assertIn("Short: A, B", panel.status.text)
        self.check_rejected()

    def test_copy_protection_off(self):
        self.prepare()
        panel.protected.checked = False
        self.assertFalse(self.ed.protect)
        # The check remains attached, but the user has opted out of its veto.
        self.execute()
        self.assertIn("SHORT", [e.rule for e in editor.snapshot(self.top, None).report()])
        window.call_menu("cm_undo")
        self.assertEqual(verify.revision(self.top), self.before)

    def test_copy_legal(self):
        self.prepare(via=True)
        self.execute()
        self.check_accepted()

    def test_flatten(self):
        self.prepare(flatten=True)
        check = RejectFlatten()
        check.watch(self.top.layout())
        try:
            self.execute(flatten=True)
            self.assertTrue(check.rejected)
        finally:
            check.detach()
        self.check_rejected()
        self.execute(flatten=True)
        self.assertFalse(list(self.top.each_inst()))
        self.check_accepted()

    def test_detached_copy(self):
        self.prepare(via=True, attach=False)
        self.execute(attached=False)
        self.assertNotEqual(verify.revision(self.top), self.before)
        self.assertFalse(window.manager().has_undo())

    def test_detached_flatten(self):
        self.prepare(flatten=True, attach=False)
        self.execute(flatten=True, attached=False)
        self.assertFalse(list(self.top.each_inst()))
        self.assertFalse(window.manager().has_undo())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(LayerProtection)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Layer protection failed")
