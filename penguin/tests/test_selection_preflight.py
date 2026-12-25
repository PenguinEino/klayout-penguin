# SPDX-License-Identifier: GPL-3.0-or-later
"""Standalone selection commands only notify opted-in hooks before mutation."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_move_veto import Witness, gui, hooks, panel, window, B, P, R


class Observer(pya.EditorHooks):
    def begin_edit(self, cv):
        self.events.append("begin")

    def begin_edits(self):
        self.events.append("batch")

    def transformed(self, obj, applied, view_trans):
        self.events.append("transform")
        self.target = obj.shape.polygon.transformed(applied)

    def end_edits(self):
        self.events.append("complete")

    def commit_edit(self):
        self.events.append("commit")

    def end_edit(self):
        self.events.append("end")


class Predicate(Observer):
    reject = False
    throw = False

    def veto_move(self, tool):
        self.events.append(tool)
        return self.reject

    def veto_delete(self, objects):
        self.events.append("remove")
        if self.throw:
            raise ValueError("injected delete failure")
        self.deleted = [(o.layer, str(o.shape)) for o in objects]
        return self.reject


class Selection(unittest.TestCase):
    mode, command, mouse = gui.StockGui.mode, gui.StockGui.command, gui.StockGui.mouse

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="selection-", dir=os.environ["PENGUIN_RESULTS"]))
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        gui.StockGui.setUpClass()
        cls.check, cls.observer = Predicate(), Observer()
        cls.check.register("test.selection.predicate")
        cls.observer.register("test.selection.observer")

    def setUp(self):
        self.check.events, self.observer.events = [], []
        self.check.reject = False
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        self.top = cv.layout().create_cell("SELECTION")
        cv.cell = self.top
        left = pya.Polygon([P(-16000, -6000), P(-16000, 6000), P(-12000, 6000),
                            P(-12000, -2000), P(-4000, -2000), P(-4000, -6000)])
        editor.put(self.top, "A", {"M1": R(left)})
        editor.put(self.top, "B", {"M1": R(B(-8000, 2000, -4000, 6000))})
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(-20, -14, 20, 14))
        self.mode("select")
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.protected.checked = True
        panel.snap.checked = False
        panel.mode.currentText = "Enforce"
        gui.settle()
        panel.tick()
        self.canvas, = (w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.view.save_as(self.view.active_cellview_index, str(self.folder / (self._testMethodName + ".gds")), pya.SaveLayoutOptions())
        self.view.clear_transactions()
        gui.settle()
        self.assertFalse(self.view.is_dirty())
        self.witness = Witness()
        self.witness.watch(self.top.layout())
        self.addCleanup(self.witness.detach)
        self.view.on_geometry_changed += self.witness.changed
        self.addCleanup(self.detach)
        self.mouse(-14, 0)
        self.assertEqual(self.view.selection_size(), 1)

    def detach(self):
        self.view.on_geometry_changed -= self.witness.changed

    def state(self):
        mgr = window.manager()
        return (verify.revision(self.top), self.view.is_dirty(), self.view.active_cellview().is_dirty(),
                self.witness.counts(), mgr.has_undo(), mgr.has_redo(),
                [(o.layer, hash(o.shape), str(o.shape)) for o in self.view.object_selection])

    def geometry(self):
        return sorted((str(shape.polygon), shape.prop_id) for shape in
                      self.top.shapes(self.top.layout().find_layer(*editor.LAYERS["M1"])).each())

    def test_vector(self):
        self.mode("move")
        self.mouse(-14, 0)
        self.mouse(-15, 1, click=False)
        self.assertFalse(hooks.faults)
        before = self.state()
        # The toolbar must commit its explicit displacement, not the last hover.
        fields = {}
        for e in gui.app.allWidgets():
            if e.isVisible() and e.inherits("QLineEdit") and not e.objectName and e.text:
                fields[e.text.rstrip("0").rstrip(".")] = e
        dx, dy = fields["-1"], fields["1"]
        self.assertLess(dx.x, dy.x)
        dx.text, dy.text = "8", "0"
        gui.app.sendEvent(dx.parentWidget(), pya.QKeyEvent(pya.QEvent.KeyPress, int(gui.qt.Key_Return), gui.qt.NoModifier))
        gui.settle()
        self.assertIsNone(hooks.ed)
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertIn("Short", panel.status.text)
        self.assertEqual(self.state(), before)

    def fill_dialog(self, name, values):
        done, errors = [], []
        def enter():
            dialog = gui.app.activeModalWidget()
            try:
                fields = {w.objectName:w for w in gui.app.allWidgets()
                          if w.isVisible() and w.window() == dialog}
                if name == "cm_sel_move_to":
                    fields["cc"].click()
                for k, v in values.items():
                    fields[k].text = v
                dialog.accept()
                done.append(True)
            except Exception as exc:
                errors.append(exc)
                if dialog:
                    dialog.reject()
        timer = pya.QTimer(panel.widget)
        timer.singleShot = True
        timer.timeout += enter
        timer.start(40)
        self.command(name)
        if errors:
            raise errors[0]
        self.assertTrue(done)

    def test_transform_dialogs(self):
        for name, values in [("cm_sel_move", dict(disp_x_le="8", disp_y_le="0")),
                             ("cm_sel_move_to", dict(x_le="-2", y_le="0")),
                             ("cm_sel_free_rot", dict(edit="90")),
                             ("cm_sel_free_rot", dict(edit="75")),
                             ("cm_sel_scale", dict(edit="0.25"))]:
            with self.subTest(name=name):
                before = self.state()
                self.ed.guard.vetoed = False
                self.fill_dialog(name, values)
                self.assertEqual(self.state(), before)
                self.assertTrue(self.ed.guard.vetoed, panel.status.text)
                self.assertIn("M1.W1" if name == "cm_sel_scale" else "Short", panel.status.text)
                self.assertEqual(self.observer.events, [])
                self.assertIsNone(hooks.ed)

    def test_scale_legal(self):
        original = self.geometry()
        source = self.view.object_selection[0].shape.polygon.dup()
        expected = source.transformed(pya.ICplxTrans(2, 0, False, 10000, 0))
        self.fill_dialog("cm_sel_scale", dict(edit="2"))
        self.assertEqual(self.check.target, expected)
        self.assertEqual(self.view.object_selection[0].shape.polygon, expected)
        self.assertEqual(self.observer.events, [])
        self.assertEqual(self.witness.starts, 1)
        self.assertEqual(self.witness.checks, 1)
        self.command("cm_undo")
        self.assertEqual(self.geometry(), original)

    def test_transform_menu(self):
        for mode in editor.MODES:
            panel.mode.currentText = mode
            for name in ("cm_sel_flip_x", "cm_sel_flip_y", "cm_sel_rot_cw", "cm_sel_rot_ccw"):
                with self.subTest(mode=mode, name=name):
                    before = self.state()
                    self.command(name)
                    self.assertEqual(self.state(), before)
                    self.assertTrue(self.ed.guard.vetoed, panel.status.text)
                    self.assertIn("Short", panel.status.text)
                    self.assertIsNone(hooks.ed)
                    self.assertEqual(self.observer.events, [])
        self.view.clear_selection()
        self.mode("move")
        self.mouse(-6, 4)
        self.mouse(12, 4)
        self.mode("select")
        self.mouse(-14, 0)
        self.assertEqual(self.view.selection_size(), 1)
        self.check.events, self.observer.events = [], []
        before = self.state()
        original = self.geometry()
        self.command("cm_sel_flip_x")
        self.assertEqual(self.check.events, ["begin", "batch", "transform", "complete", "move", "end"])
        self.assertEqual(self.observer.events, [])
        self.assertEqual(self.view.object_selection[0].shape.polygon, self.check.target)
        self.assertEqual(self.witness.starts, before[3][0]+1)
        self.assertEqual(self.witness.checks, before[3][2]+1)
        self.assertFalse(self.ed.guard.vetoed)
        self.command("cm_undo")
        self.assertEqual(self.geometry(), original)
        self.command("cm_redo")
        self.assertEqual(self.view.selection_size(), 0)
        self.assertIn(str(self.check.target), [shape for shape, _ in self.geometry()])
        self.assertEqual(self.check.events, ["begin", "batch", "transform", "complete", "move", "end"])

    def test_delete_exception(self):
        self.check.throw = True
        with tempfile.TemporaryFile() as log:
            saved = os.dup(2)
            try:
                os.dup2(log.fileno(), 2)
                self.command("cm_delete")
            finally:
                self.check.throw = False
                os.dup2(saved, 2)
                os.close(saved)
            log.seek(0)
            errors = [s for s in log.read().decode().splitlines() if s.startswith("ERROR:")]
        self.assertEqual(errors, ["ERROR: ValueError: injected delete failure in EditorHooks.veto_delete"])
        self.assertEqual(self.check.events, ["begin", "remove", "end"])
        self.assertEqual(self.observer.events, [])
        self.assertEqual(self.witness.starts, 1)
        self.assertEqual(self.witness.checks, 1)
        self.assertTrue(window.manager().has_undo())
        self.assertFalse(self.view.is_transacting())

    def test_delete_callbacks(self):
        original = self.geometry()
        for name in ("cm_delete", "cm_cut"):
            self.check.events = []
            self.check.reject = True
            before = self.state()
            self.command(name)
            self.assertEqual(self.check.events, ["begin", "remove", "end"])
            self.assertEqual(self.check.deleted, [(o.layer, str(o.shape)) for o in self.view.object_selection])
            self.assertEqual(self.state(), before)
            self.assertEqual(self.observer.events, [])
        self.check.events = []
        self.check.reject = False
        self.command("cm_delete")
        self.assertFalse(self.view.has_selection())
        self.assertEqual(self.check.events, ["begin", "remove", "end"])
        self.assertEqual(self.observer.events, [])
        self.assertEqual(self.witness.starts, 1)
        self.assertEqual(self.witness.checks, 1)
        self.command("cm_undo")
        self.assertEqual(self.geometry(), original)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Selection)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Selection preflight tests failed")
