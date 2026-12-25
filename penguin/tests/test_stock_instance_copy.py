# SPDX-License-Identifier: GPL-3.0-or-later
"""Guarded hierarchy copies through the actual KLayout clipboard and menus."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, stock_bindings, ui

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package / "xschem"), str(package / "tests")]
import examples
from test_stock_delete import Delete, gui, hooks, window, B

panel = ui.panel


def path(view, inst):
    obj = pya.ObjectInstPath()
    obj.cv_index = view.active_cellview_index
    obj.top = view.active_cellview().cell.cell_index()
    obj.append_path(pya.InstElement.new_i(inst))
    return obj


class Clipboard(unittest.TestCase):
    fixture, state, observe = Delete.fixture, Delete.state, Delete.observe
    stop_observing, reject = Delete.stop_observing, Delete.reject
    mouse, mode, command = Delete.mouse, Delete.mode, Delete.command

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="instance-copy-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()
        panel.timer.stop()
        cls.addClassCleanup(panel.timer.start, 160)
        pya.Application.instance().set_config("edit-hier-copy-mode", "0")

    def linked(self):
        self.fixture(linked=True)
        self.units = schematic._instances(self.top, self.ed.project)
        self.uid, self.first = next(iter(self.units.items()))
        self.view.set_config("edit-hier-copy-mode", "0")

    def test_hierarchy(self):
        self.linked()
        for copy_mode in ("0", "1"):
            self.view.set_config("edit-hier-copy-mode", copy_mode)
            for selection in ("one", "both", "all"):
                if selection == "all":
                    self.command("cm_select_all")
                    self.assertGreater(self.view.selection_size(), len(self.units))
                else:
                    units = [self.first] if selection == "one" else self.units.values()
                    self.view.object_selection = [path(self.view, i) for i in units]
                    self.assertEqual(self.view.selection_size(), len(units))
                for interactive in ("", "_interactive"):
                    self.reject("cm_duplicate" + interactive, "duplicate ID")
                self.command("cm_copy")
                for interactive in ("", "_interactive"):
                    self.reject("cm_paste" + interactive, "duplicate ID")
                self.assertEqual(self.witness.counts(), (0, 0, 0))

    def test_keeps_previous_clipboard(self):
        self.linked()
        # A rejected temporary duplicate must not replace the prior copy.
        wire = next(s for s in self.metal.each() if editor.tag(s, editor.NET) == "VDD")
        selected = pya.ObjectInstPath()
        selected.cv_index, selected.top = self.view.active_cellview_index, self.top.cell_index()
        selected.layer, selected.shape = self.layer, wire
        self.view.object_selection = [selected]
        self.command("cm_copy")
        self.view.object_selection = [path(self.view, self.first)]
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.reject("cm_duplicate_interactive", self.uid)
        size = self.metal.size()
        self.command("cm_paste")
        self.assertEqual(self.metal.size(), size + 1)
        pasted, = self.view.object_selection
        self.assertEqual((pasted.shape.polygon, pasted.shape.properties()), (wire.polygon, wire.properties()))

    def test_proxy_from_other_view(self):
        self.linked()
        # Use a direct library-backed PCell carrying a matching ID on a
        # different layout. Nothing about the source master proves a clash.
        cv = window.create_layout("TR-1um", 1)
        try:
            source = cv.layout().create_cell("SOURCE")
            cv.cell = source
            design = cv.layout().create_cell(self.ed.project["cell"])
            schematic.apply(design, self.ed.project)
            device = schematic._instances(design, self.ed.project)[self.uid]
            proxy = next(i for i in device.cell.each_inst() if i.cell.is_library_cell())
            self.assertTrue(proxy.cell.is_pcell_variant())
            inst = source.insert(proxy.cell_inst)
            inst.set_property(schematic._ID, self.uid)
            inst.set_property(81, "custom")
            view = window.current_view()
            view.set_config("edit-hier-copy-mode", "0")
            view.add_missing_layers()
            view.max_hier()
            view.zoom_fit()
            view.switch_mode("select")
            gui.settle()
            view.object_selection = [path(view, inst)]
            self.assertFalse(hooks.can_defer_paste(cv))
            self.command("cm_copy")
        finally:
            window.close_current_view()
        gui.settle()
        panel.tick()
        self.canvas.setFocus()
        self.reject("cm_paste", self.uid)
        self.reject("cm_paste_interactive", self.uid)

    def test_foreign_instance(self):
        self.linked()
        sheets = examples.make(self.folder / "foreign")
        uid = "pg1:M1:0"
        self.assertNotIn(uid, schematic._active_instance_ids(self.ed.project))
        for mode in ("0", "1"):
            other = panel.generate(sheets["mirror"])
            try:
                other.view.set_config("edit-hier-copy-mode", mode)
                source = schematic._instances(other.top, other.project)[uid]
                other.view.object_selection = [path(other.view, source)]
                self.command("cm_copy")
            finally:
                window.close_current_view()
            gui.settle()
            panel.tick()
            self.canvas.setFocus()
            before = self.state()
            for cmd in ("cm_paste", "cm_paste_interactive"):
                self.ed.guard.vetoed = False
                self.command(cmd)
                self.assertTrue(self.ed.guard.vetoed)
                self.assertIn(f"{uid} is not in the schematic", panel.status.text)
                self.assertFalse(self.view.is_transacting())
                self.assertEqual(self.state(), before)
                self.assertIsNone(hooks.ed)

    def test_unplaced_active_id(self):
        self.linked()
        pid = self.first.prop_id
        self.first.delete_property(schematic._ID)
        self.assertIn(self.uid, schematic._active_instance_ids(self.ed.project))
        self.assertNotIn(self.uid, schematic._instances(self.top, self.ed.project))
        before = self.state()
        self.assertFalse(hooks.veto_paste_bindings(self.view.active_cellview(), [-1], [pid]))
        self.assertEqual(self.state(), before)

    def test_free_instance(self):
        self.free_copy(False, "pg1:M7:0")

    def test_custom_properties(self):
        self.free_copy(True, "custom:mark")

    def free_copy(self, linked, value):
        self.fixture(linked=linked)
        count = self.top.child_instances()
        self.view.set_config("edit-hier-copy-mode", "0")
        cell = self.top.layout().create_cell("MARK")
        cell.shapes(self.top.layout().layer(255, 0)).insert(B(-1000, -1000, 1000, 1000))
        inst = self.top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans(0, 8000)))
        inst.set_property(81, "custom")
        inst.set_property(schematic._ID, value)
        self.ed.refresh()
        self.view.add_missing_layers()
        self.view.max_hier()
        gui.settle()
        self.view.object_selection = [path(self.view, inst)]
        self.command("cm_duplicate")
        self.assertFalse(self.ed.guard.vetoed)
        self.assertEqual([i.properties() for i in self.top.each_inst() if i.cell == cell],
                         [inst.properties()] * 2)
        self.command("cm_undo")
        self.assertEqual(self.top.child_instances(), count + 1)
        self.command("cm_redo")
        self.assertEqual(self.top.child_instances(), count + 2)

    def test_scope_and_fallback(self):
        self.linked()
        cv, pid = self.view.active_cellview(), self.first.prop_id
        before = self.state()
        self.assertFalse(hooks.veto_paste_bindings(cv, [self.layer], [pid]))
        custom = pya.Layout.properties_id({81: self.uid})
        self.assertFalse(hooks.veto_paste_bindings(cv, [-1], [custom]))
        custom = pya.Layout.properties_id({schematic._ID: 123})
        self.assertFalse(hooks.veto_paste_bindings(cv, [-1], [custom]))
        panel.protected.checked = False
        self.assertFalse(hooks.veto_paste_bindings(cv, [-1], [pid]))
        panel.protected.checked = True
        self.assertEqual(self.state(), before)
        self.view.object_selection = [path(self.view, self.first)]
        with patch.object(stock_bindings, "conflict", side_effect=ValueError("uncertain")) as check:
            self.command("cm_duplicate")
            check.assert_called_once()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.witness.starts, 1)
        self.assertIn("duplicated", self.ed.rejected)
        self.assertEqual(self.top.child_instances(), len(self.units))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Clipboard)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Hierarchy copy preflight failed")
