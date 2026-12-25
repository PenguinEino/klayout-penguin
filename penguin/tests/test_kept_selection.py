# SPDX-License-Identifier: GPL-3.0-or-later
"""Issue #77: a rejected command must leave the user's selection in place.

Synthetic input. Each edit writes from a transaction, as Clip, Import, Net
Tracer and the layer Booleans do, or runs the real menu command.
"""
import os
from pathlib import Path
import sys
import unittest

import pya
from penguin import editor, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui

panel, window = ui.panel, ui.panel.window
B, R, T = pya.Box, pya.Region, pya.Trans


class KeptSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        window.resize(1400, 960)
        window.show()
        gui.settle()

    def setUp(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(self.settle)
        self.addCleanup(window.close_current_view)
        self.view, self.layout = window.current_view(), cv.layout()
        self.top = self.layout.create_cell("KEPT")
        cv.cell = self.top
        editor.put(self.top, "A", {"M1": R(B(0, 0, 4000, 4000))})
        editor.put(self.top, "B", {"M1": R(B(10000, 0, 14000, 4000)), "M2": R(B(30000, 0, 34000, 4000))})
        self.note = self.layout.layer(997, 0)
        self.top.shapes(self.note).insert(B(0, 20000, 4000, 24000))
        child = self.layout.create_cell("NOTE")
        child.shapes(self.note).insert(B(0, 0, 1000, 1000))
        self.top.insert(pya.CellInstArray(child.cell_index(), T(20000, 20000)))
        self.top.insert(pya.CellInstArray(child.cell_index(), T(20000, 30000), pya.Vector(3000, 0),
                                          pya.Vector(0, 3000), 2, 2))
        self.m1 = self.layout.layer(*editor.LAYERS["M1"])
        self.ed = panel.add_editor(self.view, self.top)
        panel.protected.checked = True
        panel.mode.currentText = "Enforce"
        self.view.add_missing_layers()
        self.view.zoom_fit()
        self.view.switch_mode("select")
        self.settle()

    def command(self, symbol):
        window.call_menu(symbol)
        gui.settle()

    def settle(self):
        gui.settle()
        panel.tick()

    def state(self):
        return [sorted(map(str, self.top.shapes(i).each())) for i in self.layout.layer_indexes()]

    def selected(self):
        return sorted((-1 if p.is_cell_inst() else p.layer, f"{p.inst()} {p.path[0].ia()},{p.path[0].ib()}" if p.is_cell_inst() else str(p.shape)) for p in self.view.object_selection)

    def select_all(self):
        """Select every shape and every instance of the shown cell."""
        paths = []
        for index in self.layout.layer_indexes():
            for shape in self.top.shapes(index).each():
                path = pya.ObjectInstPath()
                path.cv_index, path.top, path.layer, path.shape = 0, self.top.cell_index(), index, shape
                paths.append(path)
        for inst in self.top.each_inst():
            for ia in range(max(inst.na, 1)):
                for ib in range(max(inst.nb, 1)):
                    path = pya.ObjectInstPath()
                    path.cv_index, path.top = 0, self.top.cell_index()
                    path.path = [pya.InstElement(inst, ia, ib)]
                    paths.append(path)
        self.view.object_selection = paths
        self.assertEqual(self.view.selection_size(), 9)  # The array counts four times.
        self.assertEqual(sum(p.is_cell_inst() for p in self.view.object_selection), 5)

    def edit(self, change):
        self.view.transaction("Synthetic edit")
        change()
        self.view.commit()
        self.assertFalse(self.view.has_selection())
        self.settle()

    def short(self):
        self.top.shapes(self.m1).insert(B(2000, 1000, 12000, 3000))

    def test_all_kinds(self):
        self.select_all()
        before, selected = self.state(), self.selected()
        self.edit(self.short)
        self.assertRegex(panel.status.text, "^Rejected · .*Short")
        self.assertEqual((self.state(), self.selected()), (before, selected))
        # The restored paths are live: Delete removes exactly those objects.
        panel.protected.checked = False
        self.command("cm_delete")
        self.assertTrue(self.top.is_empty())
        self.command("cm_undo")
        self.assertEqual(self.state(), before)

    def test_objects_in_placed_cells(self):
        # Select All also picks the shapes inside placed cells, unless the
        # setup selects whole devices, as Penguin does by default.
        self.view.set_config("edit-top-level-selection", "false")
        self.command("cm_select_all")
        before, selected = self.state(), self.selected()
        self.assertEqual(sum(p.path_length() == 1 for p in self.view.object_selection), 5)
        self.edit(self.short)
        self.assertEqual((self.state(), self.selected()), (before, selected))

    def test_replaced_objects(self):
        # Erasing everything first gives every shape a new slot on rollback.
        self.select_all()
        before, selected = self.state(), self.selected()

        def change():
            self.view.clear_object_selection()
            boxes = [s.bbox() for s in self.top.shapes(self.m1).each()]
            for i in self.layout.layer_indexes():
                self.top.shapes(i).clear()
            self.top.clear_insts()
            for box in boxes:
                self.top.shapes(self.m1).insert(box)
            self.short()
        self.edit(change)
        self.assertEqual((self.state(), self.selected()), (before, selected))

    def test_edited_object(self):
        # The refused edit changed the selected shape itself.
        shape = next(s for s in self.top.shapes(self.m1).each() if editor.tag(s, editor.NET) == "A")
        path = pya.ObjectInstPath()
        path.cv_index, path.top, path.layer, path.shape = 0, self.top.cell_index(), self.m1, shape
        self.view.object_selection = [path]
        selected, before = self.selected(), self.state()
        self.edit(lambda: shape.transform(T(10000, 0)))
        self.assertIn("Rejected", panel.status.text)
        self.assertEqual((self.state(), self.selected()), (before, selected))

    def test_accepted_edit(self):
        self.select_all()
        self.view.transaction("Legal")
        self.top.shapes(self.note).insert(B(0, 40000, 1000, 41000))
        self.view.commit()
        self.view.clear_object_selection()
        self.settle()
        self.assertFalse(self.view.has_selection())
        self.assertIsNone(self.ed.kept_selection)

    def test_newer_selection_wins(self):
        self.select_all()
        self.view.transaction("Synthetic edit")
        self.short()
        self.view.commit()
        self.view.select_all()
        newer = self.view.object_selection[:1]
        self.view.object_selection = newer
        self.settle()
        self.assertEqual(len(self.selected()), 1)

    def test_other_cell_or_mode(self):
        self.select_all()
        self.view.transaction("Synthetic edit")
        self.short()
        self.view.commit()
        other = self.layout.create_cell("OTHER")
        self.view.active_cellview().cell = other
        self.settle()
        self.assertFalse(self.view.has_selection())
        self.view.active_cellview().cell = self.top
        self.settle()
        # A refused drag must not make the next one move the same objects.
        self.view.switch_mode("move")
        self.select_all()
        self.edit(self.short)
        self.assertFalse(self.view.has_selection())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(KeptSelection)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Selection was not kept")
