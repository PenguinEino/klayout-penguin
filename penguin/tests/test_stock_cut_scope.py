# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-check native cut edits against detached trials and the independent guard."""
import os
from pathlib import Path
import sys
import unittest

import pya
from penguin import editor, stock_draw, stock_place, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stock_boolean import Boolean, gui, state, window
from test_selection_preflight import Selection

B, R, T = pya.Box, pya.Region, pya.Trans
panel = ui.panel


class CutScope(unittest.TestCase):
    mouse, command = gui.StockGui.mouse, gui.StockGui.command
    draw, legal, veto = Boolean.draw, Boolean.legal, Boolean.veto

    @classmethod
    def setUpClass(cls):
        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
        gui.StockGui.setUpClass()
        window.synchronous = True
        panel.timer.stop()
        cls.addClassCleanup(panel.timer.start, 160)

    def fixture(self, mask, *, array=False):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(panel.tick)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        self.view.switch_mode("select")
        ly = cv.layout()
        self.top = ly.create_cell("CUT_SCOPE")
        cv.cell = self.top
        via = mask == "PO"
        self.layer = "V1" if via else "CO"
        self.index = ly.layer(*editor.LAYERS[self.layer])
        self.metal = self.top.shapes(self.index)
        active = self.top.shapes(ly.layer(*editor.LAYERS[mask]))
        if via:
            pad = R(B(-16000, -16000, 76000, 76000))
            editor.put(self.top, "A", {"M1": pad, "M2": pad})
            active.insert(B(0, 0, 60000, 60000))
            self.rule = "V1.WP"
            self.good, self.bad = B(0, 0, 60000, 60000), B(0, 0, 59950, 60000)
        else:
            for y in ([0, 20000] if array else [0]):
                editor.put(self.top, "A", {"M1": R(B(-2000, -2000, 5000, 3000).moved(0, y))})
                active.insert(B(-800, -5000, 5000, 5000).moved(0, y))
            if mask == "AN":
                # A well makes this a body contact. Bare AN is a diode, which
                # needs larger cuts than the 1 µm pair used here.
                self.top.shapes(ly.layer(*editor.LAYERS["WN"])).insert(B(-10800, -15000, 15000, 15000))
            self.rule = "CO." + mask
            self.good, self.bad = B(0, 0, 1000, 1000), B(-50, 0, 950, 1000)
            if array:
                self.unit = ly.create_cell("UNIT")
                self.unit.shapes(self.index).insert(self.good)
                self.array = pya.CellInstArray(self.unit.cell_index(), T(3000, 0),
                                               pya.Vector(0, 20000), pya.Vector(), 2, 1)
                self.inst = self.top.insert(self.array)
            else:
                self.metal.insert(self.good.moved(3000, 0))
        self.ed = panel.add_editor(self.view, self.top)
        panel.protected.checked = True
        panel.snap.checked = False
        panel.mode.currentText = "Enforce"
        self.view.add_missing_layers()
        self.view.max_hier()
        layer = self.view.begin_layers()
        while not layer.at_end() and layer.current().layer_index() != self.index:
            layer.next()
        self.view.current_layer = layer
        self.view.set_config("edit-grid", "0.1" if via else "0.05")
        self.view.set_config("edit-snap-to-objects", "false")
        self.view.set_config("edit-hier-copy-mode", "0")
        self.addCleanup(self.view.set_config, "combine-mode", "add")
        self.view.zoom_box(self.good.enlarged(2000).to_dtype(ly.dbu))
        self.view.clear_transactions()
        gui.settle()
        panel.tick()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.before = state(self.top)

    def undo_pad_repair(self):
        """Undo returns to the unfinished pad, but no edit may take its via away."""
        repaired = state(self.top)
        self.assertNotEqual(repaired, self.before)
        self.assertNotIn("PO.Z3", self.rules())
        # Removing the last via by hand breaks a finished pad.
        self.view.transaction("Remove the last pad via")
        self.metal.clear()
        self.view.commit()
        self.assertEqual(self.ed.last_fault.rule, "PO.Z3")
        self.assertEqual(state(self.top), repaired)
        self.ed.rejected = ""
        # Undo only takes back the via that a later drawing can add again.
        self.command("cm_undo")
        self.assertEqual(self.ed.rejected, "")
        self.assertEqual(state(self.top), self.before)
        self.assertTrue(window.manager().has_redo())
        self.assertIn("PO.Z3", self.rules())

    def rules(self):
        return {v.rule for v in editor.snapshot(self.top, None).report(True)}

    def exercise(self, mask):
        self.fixture(mask)
        for box in (self.bad, self.good):
            scratch = pya.Shapes()
            shape = scratch.insert(box)
            faults = stock_draw.preview_paste(self.ed, [self.index], [shape], stock_draw.PasteBaseline())
            fault, _ = stock_draw.assess_paste(self.ed, [self.index], [shape])
            expected = [self.rule] if box == self.bad else []
            self.assertEqual([v.rule for v in faults], expected)
            self.assertEqual([fault.rule] if fault else [], expected)
            self.assertEqual(state(self.top), self.before)
            source = window.create_layout("TR-1um", 1)
            try:
                cell = source.layout().create_cell("SOURCE")
                source.cell = cell
                obj = pya.ObjectInstPath()
                obj.cv_index = window.current_view().active_cellview_index
                obj.top = cell.cell_index()
                obj.layer = source.layout().layer(*editor.LAYERS[self.layer])
                obj.shape = cell.shapes(obj.layer).insert(box)
                window.current_view().object_selection = [obj]
                self.command("cm_copy")
            finally:
                window.close_current_view()
            panel.tick()
            self.command("cm_paste")
            self.assertEqual(self.ed.guard.vetoed, bool(expected), panel.status.text)
            if expected:
                self.assertIn(self.rule, panel.status.text)
            elif mask == "PO":
                self.undo_pad_repair()
            else:
                self.assertNotEqual(state(self.top), self.before)
                self.command("cm_undo")
            self.assertEqual(state(self.top), self.before)
        # Use a 100 nm step on the larger pad to avoid pixel rounding.
        self.draw("diff", B(0, 0, 59900, 60000) if mask == "PO" else self.bad)
        self.assertEqual([v.rule for v in self.preview], [self.rule])
        self.veto()
        self.draw("diff", self.good)
        self.assertFalse(self.preview)
        initial = R(self.good) if mask == "PO" else R(self.good) + R(self.good.moved(3000, 0))
        if mask == "PO":
            self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
            self.assertTrue((R(self.metal) ^ initial).is_empty())
            repaired = state(self.top)
            self.undo_pad_repair()
            self.command("cm_redo")
            self.assertEqual(state(self.top), repaired)
        else:
            self.legal(initial)

    def test_ap(self):
        self.exercise("AP")

    def test_an(self):
        self.exercise("AN")

    def test_pad(self):
        self.exercise("PO")

    def test_undo_of_pad_drawing(self):
        """A pad drawn layer by layer can be undone to the start and redone."""
        self.fixture("PO")
        metal = self.good.enlarged(16000)
        self.top.clear()
        self.view.clear_transactions()
        self.ed.refresh()
        states = [state(self.top)]
        for layer, box in (("PO", self.good), ("M1", metal), ("M2", metal), ("V1", self.good)):
            self.view.transaction("Draw pad")
            if layer in ("M1", "M2"):
                editor.put(self.top, "A", {layer: R(box)})
            else:
                self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer])).insert(box)
            self.view.commit()
            self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
            states.append(state(self.top))
        for symbol, order in (("cm_undo", states[-2::-1]), ("cm_redo", states[1:])):
            for expected in order:
                self.command(symbol)
                self.assertEqual(self.ed.rejected, "")
                self.assertEqual(state(self.top), expected)

    def test_undo_to_wrong_size(self):
        """More shapes cannot excuse a wrong size. A refused Undo keeps the repair."""
        self.fixture("PO")
        shape = self.metal.insert(self.bad)
        self.view.clear_transactions()
        self.ed.refresh()
        self.before = state(self.top)
        self.view.transaction("Repair the pad via")
        shape.box = self.good
        self.view.commit()
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        repaired = state(self.top)
        self.command("cm_undo")
        self.assertEqual(self.ed.last_fault.rule, "V1.WP")
        self.assertEqual(state(self.top), repaired)
        self.assertTrue(window.manager().has_undo())
        self.assertFalse(window.manager().has_redo())
        panel.mode.currentText = "Notify"
        self.command("cm_undo")
        self.assertEqual(state(self.top), self.before)

    def test_scope_changes_during_array_edit(self):
        self.fixture("AP", array=True)
        other = self.top.layout().create_cell("EXTERNAL")
        self.before = state(self.top)
        self.view.transaction("Share and change the contact definition")
        other.insert(self.array)
        next(self.unit.shapes(self.index).each()).box = self.good.moved(50, 0)
        self.view.commit()
        self.assertIn("EXTERNAL", self.ed.rejected)
        self.assertEqual(state(self.top), self.before)
        self.assertFalse(window.manager().has_undo())
        self.view.transaction("Move contact in private array")
        next(self.unit.shapes(self.index).each()).box = self.good.moved(50, 0)
        self.view.commit()
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        accepted = state(self.top)
        self.assertNotEqual(accepted, self.before)
        self.command("cm_undo")
        self.assertEqual(state(self.top), self.before)
        self.command("cm_redo")
        self.assertEqual(state(self.top), accepted)

    def test_pad_paste_and_caller(self):
        self.fixture("PO")
        ly = self.top.layout()
        self.metal.insert(self.good)
        self.ed.refresh()
        other = ly.create_cell("EXTERNAL")
        parent = other.insert(pya.CellInstArray(self.top.cell_index(), T()))
        scratch = pya.Shapes()
        baseline = stock_draw.PasteBaseline()
        index = ly.layer(*editor.LAYERS["M1"])
        isolated = scratch.insert(B(200000, 0, 210000, 10000))
        isolated.set_property(editor.NET, editor.PREFIX + "A")
        faults = stock_draw.preview_paste(self.ed, [index], [isolated], baseline)
        self.assertEqual([v.rule for v in faults], ["UNSUPPORTED"])
        parent.delete()
        self.assertFalse(stock_draw.preview_paste(self.ed, [index], [isolated], baseline))

        for name in ("M1", "M2"):
            index = ly.layer(*editor.LAYERS[name])
            for top in (49950, 50000):
                box = B(70000, 10000, 110000, top)
                shape = scratch.insert(box)
                faults = stock_draw.preview_paste(self.ed, [index], [shape], baseline)
                fault, _ = stock_draw.assess_paste(self.ed, [index], [shape])
                expected = [name + "P.PE"] if top < 50000 else []
                self.assertEqual([v.rule for v in faults], expected)
                self.assertEqual([fault.rule] if fault else [], expected)
                before = state(self.top)
                self.view.transaction("Paste pad lead without preflight")
                self.top.shapes(index).insert(box)
                self.view.commit()
                if expected:
                    self.assertEqual(state(self.top), before)
                    self.assertEqual(self.ed.last_fault.rule, expected[0])
                else:
                    self.assertNotEqual(state(self.top), before)
                    self.command("cm_undo")
                    self.assertEqual(state(self.top), before)

    def test_array_duplicate(self):
        self.fixture("AP", array=True)
        for x in (-50, 0):
            candidate = self.array.dup()
            candidate.trans = T(x, 0)
            faults, _, _ = stock_place.instance(self.ed, candidate)
            self.assertEqual([v.rule for v in faults], ["CO.AP"] if x else [])
            obj = pya.ObjectInstPath()
            obj.cv_index, obj.top = self.view.active_cellview_index, self.top.cell_index()
            obj.append_path(pya.InstElement.new_i(next(self.top.each_inst())))
            self.view.object_selection = [obj]
            self.command("cm_duplicate_interactive")
            Selection.fill_dialog(self, "cm_sel_move", dict(disp_x_le=str((x-3000)/1000), disp_y_le="0"))
            self.assertFalse(self.view.is_transacting())
            if x:
                self.assertTrue(self.ed.guard.vetoed, panel.status.text)
                self.assertEqual(state(self.top), self.before)
                self.assertFalse(window.manager().has_undo())
        self.assertEqual(len(list(self.top.each_inst())), 2)
        accepted = state(self.top)
        self.command("cm_undo")
        self.assertEqual(state(self.top), self.before)
        self.command("cm_redo")
        self.assertEqual(state(self.top), accepted)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CutScope)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Stock cut scope failed")
