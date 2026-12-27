# SPDX-License-Identifier: GPL-3.0-or-later
"""Issue #77: large operations must not erase Undo history of a guarded view.

KLayout's Clip Tool, stream import, net export, Boolean/Merge/Size and XOR
tools drop the whole history instead of recording a transaction. A guard only
sees transactions, so such an edit is neither validated nor reversible.

Penguin ships the Clip Tool. The other tools are separate lay plugins, which
this overlay does not load. Set PENGUIN_HISTORY_PLUGINS=1 and put the plugins
in a KLAYOUT_PATH directory to run their cases as well. All input is synthetic.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

import pya
from penguin import editor, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples

app = pya.QApplication.instance()
panel = ui.panel
window = panel.window
B, R, T = pya.Box, pya.Region, pya.Trans
PLUGINS = os.environ.get("PENGUIN_HISTORY_PLUGINS") == "1"
MENUS = ("file_menu.import_menu.import_stream", "edit_menu.layer_menu.boolean", "edit_menu.layer_menu.merge",
         "edit_menu.layer_menu.size", "tools_menu.net_trace", "tools_menu.xor_tool")


def press_ok(dialog):
    """Click the real button. The dialogs override QDialog.accept."""
    next(w for w in app.allWidgets() if w.window() == dialog and w.isVisible() and w.inherits("QPushButton")
         and w.text.replace("&", "") in ("OK", "Ok", "Import")).click()


def settle():
    for _ in range(4):
        app.processEvents()
    panel.tick()


class History(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise RuntimeError("Requires Qt offscreen")
        window.resize(1400, 960)
        window.show()
        settle()

    def prepare(self, attach=True, other=False, child=()):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(settle)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.layout = cv.layout()
        self.top = self.layout.create_cell("HISTORY")
        cv.cell = self.top
        editor.put(self.top, "A", {"M1": R(B(0, 0, 4000, 4000))})
        editor.put(self.top, "B", {"M1": R(B(10000, 0, 14000, 4000)), "M2": R(B(2000, 10000, 6000, 14000))})
        if child:
            self.child = self.layout.create_cell("CHILD")
            for x in child:
                self.top.insert(pya.CellInstArray(self.child.cell_index(), pya.Trans(x, 0)))
        if other:  # Adding a layout clears the history, so do it first.
            second = window.create_layout("TR-1um", 2)
            second.cell = second.layout().create_cell("OTHER")
            self.view.active_cellview_index = 0
        # Existing Undo and Redo branches must both survive a rejection.
        self.view.clear_transactions()
        for name, x in (("C", 40000), ("D", 60000)):
            self.view.transaction("Seed " + name)
            editor.put(self.top, name, {"M2": R(B(x, 0, x + 4000, 4000))})
            self.view.commit()
        self.future = self.state()
        window.call_menu("cm_undo")
        self.before = self.state()
        if attach:
            self.ed = panel.add_editor(self.view, self.top)
            self.addCleanup(setattr, panel.protected, "checked", True)
            panel.protected.checked = True
            panel.mode.currentText = "Enforce"
        self.view.add_missing_layers()
        self.view.zoom_fit()
        settle()
        self.history(True, True)

    def state(self, layout=None):
        layout, cells = layout or self.layout, []
        for cell in layout.each_cell():
            shapes = sorted((str(layout.get_info(i)), str(s)) for i in layout.layer_indexes()
                            for s in cell.each_shape(i))
            insts = sorted((layout.cell(i.cell_index).name, str(i.cplx_trans)) for i in cell.each_inst())
            cells.append((cell.name, tuple(shapes), tuple(insts)))
        return tuple(sorted(cells))

    def geometry(self, layout):
        """Flat regions by layer: formats may turn boxes into polygons and drop empty layers."""
        top = layout.cell("HISTORY")
        found = {str(layout.get_info(i)): str(R(top.begin_shapes_rec(i)).merged()) for i in layout.layer_indexes()}
        return sorted(c.name for c in layout.each_cell()), {k: v for k, v in found.items() if v}

    def history(self, undo, redo):
        manager = window.manager()
        self.assertEqual((manager.has_undo(), manager.has_redo()), (undo, redo))
        self.assertFalse(self.view.is_transacting())

    def rejected(self):
        self.assertEqual(self.state(), self.before)
        self.history(True, True)
        window.call_menu("cm_redo")
        self.assertEqual(self.state(), self.future)
        window.call_menu("cm_undo")
        self.assertEqual(self.state(), self.before)

    def accepted(self):
        """The edit is one Undo step, and the older step is still there."""
        after = self.state()
        self.assertNotEqual(after, self.before)
        self.history(True, False)
        window.call_menu("cm_undo")
        self.assertEqual(self.state(), self.before)
        self.history(True, True)
        window.call_menu("cm_redo")
        self.assertEqual(self.state(), after)
        with tempfile.TemporaryDirectory() as folder:
            for suffix in ("gds", "oas"):
                path, saved = str(Path(folder) / ("saved." + suffix)), pya.Layout()
                self.layout.write(path)
                saved.read(path)
                self.assertEqual(self.geometry(saved), self.geometry(self.layout))
        window.call_menu("cm_undo")
        window.call_menu("cm_undo")
        self.assertNotIn("40000", str(self.state()))
        settle()

    def run_dialogs(self, command, *answers):
        """Run a menu command or a callable and answer its modal dialogs in order."""
        left, seen, errors = list(answers), [], []

        def answer():
            dialog = app.activeModalWidget()
            if not dialog:
                return
            fields = {w.objectName: w for w in app.allWidgets() if w.isVisible() and w.window() == dialog}
            seen.append(dialog.windowTitle)
            try:
                if not left:
                    raise AssertionError("Unexpected dialog " + dialog.windowTitle)
                left.pop(0)(dialog, fields)
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        timer = pya.QTimer(panel.widget)
        timer.timeout += answer
        timer.start(30)
        try:
            window.call_menu(command) if isinstance(command, str) else command()
        finally:
            timer.stop()
            timer.timeout -= answer
            settle()
        if errors:
            raise errors[0]
        self.assertFalse(left, seen)

    # Clip Tool, part of the shipped application library

    def clip(self, box="0,0,2,2"):
        window.call_menu("clip_tool::show")
        settle()
        dialog = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "ClipDialog")
        fields = {w.objectName: w for w in app.allWidgets() if w.window() == dialog}
        for name in ("rb_box1", "rb_box2", "rb_shapes", "rb_rulers"):
            fields[name].checked = name == "rb_box1"
        for name, value in zip(("le_x1", "le_y1", "le_x2", "le_y2"), box.split(",")):
            fields[name].text = value
        fields["le_cell_name"].text = "CLIPPED"
        try:
            press_ok(dialog)
        finally:
            dialog.hide()
            settle()

    def test_clip(self):
        self.prepare()
        self.clip()
        self.assertIsNotNone(self.layout.cell("CLIPPED"))
        self.assertEqual(self.layout.cell("CLIPPED").bbox(), B(0, 0, 2000, 2000))
        self.accepted()

    def test_clip_protection_off(self):
        self.prepare()
        panel.protected.checked = False
        self.clip()
        self.accepted()

    def test_clip_unguarded(self):
        # Unchanged stock behavior without a guard.
        self.prepare(attach=False)
        self.clip()
        self.assertIsNotNone(self.layout.cell("CLIPPED"))
        self.history(False, False)

    def test_empty_selection_preserves_redo(self):
        """Without a guard even opening an empty transaction discards the next edit."""
        for command in ("cm_cut", "cm_delete"):
            with self.subTest(command=command):
                self.prepare(attach=False)
                self.assertFalse(self.view.has_selection() or self.view.has_transient_object_selection())
                window.call_menu(command)
                self.rejected()  # Redo restores the exact shapes of Seed D, then Undo removes them.

                self.view.select_all()
                self.assertTrue(self.view.has_selection())
                window.call_menu(command)
                self.assertTrue(self.top.is_empty())
                self.accepted()  # A real removal replaces Seed D in the history.
                self.doCleanups()

    def test_selection_cleared_on_open(self):
        """Starting an edit may itself remove all targets before the first operation."""
        self.prepare(attach=False)
        opened, checked = [], []

        class Clear(pya.EditorCheck):
            def before_edit(check):
                opened.append(self.view.selection_size())
                self.view.clear_selection()

            def validate(check, description):
                checked.append(description)
                return True

        guard = Clear()
        manager = window.manager()
        for command in ("cm_cut", "cm_delete"):
            with self.subTest(command=command):
                self.view.select_all()
                count = self.view.selection_size()
                self.assertGreater(count, 0)
                guard.watch(self.layout)
                try:
                    window.call_menu(command)
                finally:
                    guard.detach()
                self.assertEqual(opened, [count])
                opened.clear()
                self.assertFalse(self.view.has_selection())
                self.assertEqual(checked, [])
                self.assertEqual((manager.transaction_for_undo(), manager.transaction_for_redo()), ("Seed C", "Seed D"))
                self.rejected()

    def test_undo_deletes_shown_cell(self):
        """The timer must not read the deleted cell of a linked design (crash)."""
        def named(dialog, fields):
            fields["name_le"].text = "CLIPPED"
            press_ok(dialog)
        for create in (self.clip, lambda: self.run_dialogs("cm_new_cell", named)):
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            ed = panel.generate(Path(examples.make(folder.name)["inv"]))
            self.addCleanup(settle)
            self.addCleanup(window.close_current_view)
            self.view, self.layout = ed.view, ed.top.layout()
            panel.call(channels.place_and_route, panel)
            settle()
            before, top = verify.revision(ed.top), ed.top.name
            create()
            shown = self.view.active_cellview()
            self.assertEqual(shown.cell.name, "CLIPPED")
            settle()
            window.call_menu("cm_undo")
            settle()
            self.assertIsNone(self.layout.cell("CLIPPED"))
            self.assertIsNone(panel.active_editor(self.view))
            self.assertEqual(verify.revision(ed.top), before)
            window.call_menu("cm_redo")
            settle()
            self.assertIsNotNone(self.layout.cell("CLIPPED"))
            window.call_menu("cm_undo")
            shown.cell = self.layout.cell(top)
            settle()
            self.assertEqual(panel.active_editor(self.view), ed)

    def test_plugins_not_loaded(self):
        # The overlay has no lay_plugins. Enabling one makes its cases below
        # part of the shipped surface, so this must be a deliberate change.
        self.assertEqual([m for m in MENUS if window.menu().is_valid(m)], list(MENUS) if PLUGINS else [])


class Plugins(History):
    """Run only on request, with the plugins loaded."""
    test_clip = test_clip_protection_off = test_clip_unguarded = None
    test_undo_deletes_shown_cell = test_plugins_not_loaded = None

    def importing(self, box, mode="simple", layer="M1"):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "source.gds"
        source = pya.Layout()
        cell = source.create_cell("SOURCE")
        cell.shapes(source.layer(*editor.LAYERS[layer])).insert(box)
        source.write(str(path))

        def fill(dialog, fields):
            fields["files_te"].plainText = str(path)
            fields["topcell_le"].text = "SOURCE"
            fields[f"import_{mode}_rb"].checked = True
            press_ok(dialog)
        self.run_dialogs("lay::import_stream", fill)

    def test_import_short(self):
        self.prepare()
        self.importing(B(2000, 1000, 12000, 3000))
        self.rejected()

    def test_import_legal(self):
        self.prepare()
        panel.protected.checked = False
        self.importing(B(20000, 20000, 24000, 24000))
        self.accepted()

    def test_import_extra_cell(self):
        self.prepare()
        self.importing(B(0, 0, 4000, 4000), "extra")
        self.assertIsNotNone(self.layout.cell("SOURCE"))
        self.accepted()

    def options(self, target):
        def fill(dialog, fields):
            for name, layer in (("layera_cbx", "M1"), ("layer_cbx", "M1"), ("layerb_cbx", "M1"), ("layerr_cbx", target)):
                if name in fields:
                    box = fields[name]
                    box.currentIndex = next(i for i in range(box.count) if box.itemText(i).startswith(layer + " "))
            press_ok(dialog)
        return fill

    def test_boolean(self):
        # No "without undo" question for a guarded view. M2 output is
        # untagged and shorts nothing, but A and B lose their own M2.
        for symbol in ("lay::boolean", "lay::merge", "lay::size"):
            with self.subTest(symbol):
                self.prepare()
                panel.protected.checked = False
                self.run_dialogs(symbol, self.options("M2"))
                self.accepted()

    def test_boolean_short(self):
        # Merged M1 replaces the tagged M2 stubs, which the guard rejects.
        self.prepare()
        self.run_dialogs("lay::merge", self.options("M2"))
        self.assertIn("Rejected", panel.status.text)
        self.rejected()

    def export(self, cell):
        window.call_menu("lay::net_trace")
        settle()
        dialog = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "export_pb").window()
        self.addCleanup(dialog.close)
        fields = {w.objectName: w for w in app.allWidgets() if w.window() == dialog}
        canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        fields["add_pb"].click()
        pixel = self.view.viewport_trans() * pya.DPoint(2, 2)
        scale = self.view.viewport_width() / canvas.width
        pos = pya.QPointF(round(pixel.x / scale), canvas.height - 1 - round(pixel.y / scale))
        left, none = pya.Qt.LeftButton, pya.Qt.NoButton
        for event, button, held in ((pya.QEvent.MouseMove, none, none), (pya.QEvent.MouseButtonPress, left, left),
                                    (pya.QEvent.MouseButtonRelease, left, none)):
            app.sendEvent(canvas, pya.QMouseEvent(event, pos, button, held, pya.Qt.NoModifier))
            settle()
        self.assertEqual(fields["net_list"].count, 1)
        fields["net_list"].setCurrentRow(0)

        def name(prompt, inputs):
            prompt.textValue = cell
            press_ok(prompt)
        self.run_dialogs(fields["export_pb"].click, name)

    def test_net_export(self):
        self.prepare()
        self.export("NET_COPY")
        self.assertEqual(self.view.active_cellview().cell_name, "NET_COPY")
        self.assertEqual(self.layout.cell("NET_COPY").bbox(), B(0, 0, 4000, 4000))
        self.accepted()

    def test_net_export_existing_legal(self):
        self.prepare(child=(20000,))
        panel.protected.checked = False
        self.export("CHILD")
        self.assertEqual(self.child.bbox(), B(0, 0, 4000, 4000))
        self.accepted()

    def test_net_export_existing_short(self):
        # The copy of A lands in an existing child whose two instances bridge A and B.
        self.prepare(child=(3000, 6500))
        self.export("CHILD")
        self.assertIn("Rejected", panel.status.text)
        self.assertEqual(self.view.active_cellview().cell_name, "HISTORY")
        self.rejected()

    def test_xor_layers(self):
        self.prepare(other=True)

        def fill(dialog, fields):
            fields["layoutb"].currentIndex = 1
            fields["output_cbx"].currentIndex = output
            fields["layer_offset_le"].text = "1000/0"
            press_ok(dialog)
        for output in (1, 2, 3):
            with self.subTest(output=output):
                with self.assertRaisesRegex(RuntimeError, "marker database"):
                    self.run_dialogs("lay::xor_tool", fill)
                self.assertEqual(self.view.cellviews(), 2)
                self.rejected()
        output = 0  # A marker database leaves the layout alone.
        self.run_dialogs("lay::xor_tool", fill)
        self.assertEqual(self.view.num_rdbs(), 1)
        self.rejected()


if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in ((History, Plugins) if PLUGINS else (History,)))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("History guard failed")
