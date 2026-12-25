# SPDX-License-Identifier: GPL-3.0-or-later
"""Native pre-click placement through offscreen Qt canvas events."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, stock_preview, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import draw
from test_move_veto import MoveVeto, gui, window, B, P, examples

# These checks read the aids that are off by default.
ui.panel.details.checked = True

panel = ui.panel
hooks = stock_preview.hooks


class Place(unittest.TestCase):
    fixture, stop_observing = MoveVeto.fixture, MoveVeto.stop_observing
    mouse, mode, command, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="place-", dir=os.environ["PENGUIN_RESULTS"]))
        cls.sources = examples.make(cls.folder)
        gui.StockGui.setUpClass()
        panel.timer.stop()
        cls.addClassCleanup(panel.timer.start, 160)

    def hover(self, x, y):
        before = verify.revision(self.top)
        self.mouse(x, y, click=False)
        gui.record(hover=panel.status.text, markers=len(hooks.markers))
        self.assertEqual(before, verify.revision(self.top))
        self.assertTrue(hooks.markers or hooks.faults, panel.status.text)
        return panel.status.text

    def text_fixture(self, linked=True):
        self.fixture(linked)
        self.view.zoom_box(pya.DBox(-120, -12, -80, 12))
        ly = self.top.layout()
        self.top.shapes(ly.layer(*editor.LAYERS["M1"])).insert(B(-102000, -2000, -98000, 2000))
        index = ly.layer(*editor.LABELS["M1"])
        self.ed.refresh()
        self.select_layer(index)

    def select_layer(self, index):
        self.view.add_missing_layers()
        layer = self.view.begin_layers()
        while not layer.at_end() and layer.current().layer_index() != index:
            layer.next()
        self.assertFalse(layer.at_end())
        self.view.current_layer = layer
        self.view.set_config("edit-grid", "0.5")

    def text(self, name):
        self.mode("select")
        self.view.set_config("edit-text-string", name)
        self.mode("text")

    def cancel(self):
        self.key(gui.qt.Key_Escape)
        self.assertFalse(hooks.markers)
        self.assertFalse(self.view.is_transacting())

    def accept(self, x, y):
        before = verify.revision(self.top)
        self.mouse(x, y)
        self.cancel()
        after = verify.revision(self.top)
        self.assertNotEqual(before, after, self.ed.rejected)
        self.command("cm_undo")
        self.assertEqual(before, verify.revision(self.top))
        self.command("cm_redo")
        self.assertEqual(after, verify.revision(self.top))

    def reject_label(self, name, reason):
        before = verify.revision(self.top)
        layout = self.top.layout()
        labels = layout.layer(*editor.LABELS["M1"])
        original = self.top.shapes(labels).size()
        source = window.create_layout("TR-1um", 1)
        cell = source.layout().create_cell("LABEL_SOURCE")
        source.cell = cell
        path = pya.ObjectInstPath()
        path.cv_index = window.current_view().active_cellview_index
        path.top = cell.cell_index()
        path.layer = source.layout().layer(*editor.LABELS["M1"])
        path.shape = cell.shapes(path.layer).insert(pya.Text(name, -100000, 0))
        window.current_view().object_selection = [path]
        self.command("cm_copy")
        window.close_current_view()
        gui.settle()
        panel.tick()
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.text(name)
            self.assertIn("unassigned", self.hover(-100, 0))
            self.assertIn(reason, panel.status.text)
            self.mouse(-100, 0)
            self.assertIn(reason, self.ed.rejected)
            self.cancel()
            panel.tick()
            self.mode("select")
            self.command("cm_paste")
            self.assertTrue(self.ed.guard.vetoed, panel.status.text)
            self.assertIn(reason, panel.status.text)
            self.assertEqual(before, verify.revision(self.top))
            # Bypass the editor hooks. GDS alone may omit empty text.
            self.view.transaction("Insert electrical label directly")
            self.top.shapes(labels).insert(pya.Text(name, -100000, 0))
            self.view.commit()
            self.assertIn(reason, self.ed.rejected)
            self.assertEqual(self.top.shapes(labels).size(), original)
            self.assertEqual(before, verify.revision(self.top))
            panel.tick()

    def test_blank_labels(self):
        self.text_fixture()
        for name in ("", "   "):
            self.reject_label(name, "nonblank")

    def test_imported_labels(self):
        self.text_fixture()
        ly = self.top.layout()
        metal = ly.layer(*editor.LAYERS["M1"])
        labels = ly.layer(*editor.LABELS["M1"])
        for x, name in ((-120000, ""), (-130000, "   "), (-140000, "LEGACY")):
            self.top.shapes(metal).insert(B(x-2000, -2000, x+2000, 2000))
            self.top.shapes(labels).insert(pya.Text(name, x, 0))
        self.ed.refresh()
        path = self.folder / "legacy.oas"
        panel.save(path)
        window.load_layout(str(path), 1)
        self.addCleanup(window.close_current_view)
        panel.attach()
        ed = panel.ed
        labels = ed.top.layout().layer(*editor.LABELS["M1"])

        def legacy():
            return sorted(s.text_string for s in ed.top.shapes(labels).each()
                          if s.is_text() and s.text.trans.disp.x < -110000)

        self.assertEqual(legacy(), ["", "   ", "LEGACY"])
        for x in (-120000, -130000):
            self.assertFalse(ed.base.probe("M1", P(x, 0)))
        # An unknown name is kept and reported, but never owns the metal.
        self.assertFalse(ed.base.probe("M1", P(-140000, 0)))
        self.assertEqual([a.net for a in ed.base.unknown_labels], ["LEGACY"])
        ed.view.transaction("Legal independent label")
        ed.top.shapes(labels).insert(pya.Text("A", -100000, 0))
        ed.view.commit()
        self.assertFalse(ed.rejected, ed.rejected)
        self.assertEqual(ed.base.probe("M1", P(-100000, 0)), {"A"})
        self.assertEqual(legacy(), ["", "   ", "LEGACY"])

    def test_text(self):
        self.text_fixture()
        before = verify.revision(self.top)
        self.reject_label("VDDD", "schematic")
        point = P(-100000, 0)
        draw.bind(self.ed, "M1", point, "A")
        self.assertEqual(self.ed.base.probe("M1", point), {"A"})
        self.command("cm_undo")
        self.assertEqual(before, verify.revision(self.top))
        self.text("A")
        self.assertIn("unassigned", self.hover(-100, 0))
        self.assertFalse(hooks.faults)
        self.accept(-100, 0)
        self.text("A")
        self.assertIn("existing label", self.hover(-100, 0))
        self.assertFalse(hooks.faults)
        self.cancel()
        self.text("Y")
        self.assertIn("SHORT", self.hover(-100, 0))
        self.cancel()
        self.reload("A")

    def reload(self, net):
        path = self.folder / (self._testMethodName + ".oas")
        panel.save(path)
        window.load_layout(str(path), 1)
        self.addCleanup(window.close_current_view)
        panel.attach()
        self.assertEqual(panel.ed.base.probe("M1", P(-100000, 0)), {net})

    def test_official(self):
        self.fixture(True)
        layer = self.top.layout().layer(*editor.LABELS["M1"])
        self.select_layer(layer)
        anchor = next(a for a in self.ed.base.anchors if a.label == "port.A")
        point = anchor.point.to_dtype(self.ed.dbu)
        self.view.zoom_box(pya.DBox(point.x-15, point.y-10, point.x+15, point.y+10))
        self.text("A")
        self.assertIn("existing label", self.hover(point.x, point.y))
        self.assertFalse(hooks.faults)
        self.accept(point.x, point.y)
        path = self.folder / "official.oas"
        panel.save(path)
        window.load_layout(str(path), 1)
        self.addCleanup(window.close_current_view)
        panel.attach()
        result = verify.run(panel.ed.top, panel.ed.project,
                            Path(os.environ.get("PENGUIN_RESULTS", self.folder)) / "stock-place")
        print("Official", result["directory"], result["drc_count"], result["lvs_match"])
        self.assertEqual(result["drc_count"], 0)
        self.assertTrue(result["lvs_match"])

    def test_free(self):
        self.text_fixture(False)
        self.reject_label("   ", "nonblank")
        self.text("VDDD")
        self.hover(-100, 0)
        self.assertFalse(hooks.faults)
        self.accept(-100, 0)
        self.reload("VDDD")

    def test_via(self):
        self.fixture()
        self.view.set_config("edit-inst-array", "false")
        self.view.set_config("edit-inst-lib-name", "TR-1um")
        self.view.set_config("edit-inst-cell-name", "via_1")
        self.view.set_config("edit-inst-pcell-parameters", "!")
        self.view.set_config("edit-grid", "0.5")
        self.mode("instance")
        self.assertIn("PCell", self.hover(0, 0))
        self.assertFalse(hooks.faults, panel.status.text)
        self.hover(-6.5, 0)
        self.assertIn("M1.S1", {f.rule for f in hooks.faults})
        self.assertIn("M1 → A", self.hover(-12, 0))
        self.assertFalse(hooks.faults, panel.status.text)
        self.accept(-12, 0)
        self.assertEqual(editor.snapshot(self.top, None).probe("M2", P(-12000, 0)), {"A"})

    def test_pcell(self):
        self.fixture(True)
        self.view.set_config("edit-inst-array", "false")
        self.view.set_config("edit-inst-lib-name", "TR-1um")
        self.view.set_config("edit-inst-cell-name", "fet_n")
        self.view.set_config("edit-inst-pcell-parameters", "!")
        self.mode("instance")
        before = verify.revision(self.top)
        status = self.hover(32, 40)
        for word in ("PCell", "S →", "D →", "Update"):
            self.assertIn(word, status)
        self.assertTrue(hooks.faults)
        self.mouse(32, 40)
        self.assertEqual(before, verify.revision(self.top))
        self.assertTrue(self.ed.rejected)
        self.cancel()

    def test_instance(self):
        self.fixture()
        ly = self.top.layout()
        cell = ly.create_cell("PIN")
        cell.shapes(ly.layer(*editor.LAYERS["M1"])).insert(B(-1000, -1000, 5000, 1000))
        cell.shapes(ly.layer(*editor.LABELS["M1"])).insert(pya.Text("IN", 0, 0))
        self.ed.refresh()
        self.view.set_config("edit-inst-lib-name", "")
        self.view.set_config("edit-inst-cell-name", cell.name)
        self.view.set_config("edit-inst-array", "false")
        self.view.set_config("edit-grid", "0.5")
        self.mode("instance")
        status = self.hover(5, 0)
        self.assertIn("SHORT", status)
        self.assertIn("label.IN → B/PIN[0]/IN", status)
        self.cancel()
        self.mode("select")
        self.mode("instance")
        self.hover(0, 0)
        self.assertFalse(hooks.faults, panel.status.text)
        self.accept(0, 0)

    def test_array_label_paste_and_duplicate(self):
        self.text_fixture()
        ly = self.top.layout()
        child = ly.create_cell("LABELS")
        layer = ly.layer(*editor.LABELS["M1"])
        label = child.shapes(layer).insert(pya.Text("VDDD", 0, 0))
        child.shapes(ly.layer(*editor.LAYERS["M1"])).insert(B(-2000, -2000, 2000, 2000))
        array = pya.CellInstArray(child.cell_index(), pya.Trans(-116000, 0),
                                  pya.Vector(8000, 0), pya.Vector(0, 0), 2, 1)
        inst = self.top.insert(array)
        self.view.max_hier()
        self.view.set_config("edit-hier-copy-mode", "0")
        self.ed.refresh()
        self.view.clear_transactions()
        self.mode("select")
        gui.settle()
        obj = pya.ObjectInstPath()
        obj.cv_index, obj.top = self.view.active_cellview_index, self.top.cell_index()
        obj.append_path(pya.InstElement.new_iab(inst, 1, 0))
        obj.layer, obj.shape = layer, label
        before = verify.revision(self.top)
        self.select_layer(layer)
        self.text("A")
        self.accept(-100, 0)
        legal = verify.revision(self.top)
        self.command("cm_undo")
        self.mode("select")
        self.assertEqual(verify.revision(self.top), before)
        for cmd in ("cm_paste_interactive", "cm_duplicate_interactive"):
            self.view.object_selection = [obj]
            if cmd == "cm_paste_interactive":
                self.command("cm_copy")
            self.mouse(-108, 0, click=False)
            self.command(cmd)
            self.mouse(-100, 0, click=False)
            self.mouse(-100, 0)
            self.assertFalse(self.view.is_transacting())
            self.assertEqual(verify.revision(self.top), before, panel.status.text)
            self.assertTrue(self.ed.guard.vetoed, panel.status.text)
            self.assertIn("schematic", self.ed.rejected or panel.status.text)
            self.assertFalse(window.manager().has_undo())
            self.assertTrue(window.manager().has_redo())
            self.assertIsNone(hooks._paste_ed)
            panel.tick()
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), legal)

    def test_array(self):
        self.fixture()
        ly = self.top.layout()
        cell = ly.create_cell("STUB")
        editor.put(self.top, "A", {"M1": pya.Region(B(9000, 6000, 15000, 10000))})
        cell.shapes(ly.layer(*editor.LAYERS["M1"])).insert(B(-1000, -1000, 9000, 1000))
        self.view.set_config("edit-inst-place-origin", "true")
        self.view.set_config("edit-grid", "0.5")
        self.ed.refresh()
        for k, v in dict(array="true", columns="2", column_x="24", angle="90", mirror="true").items():
            self.view.set_config("edit-inst-" + k, v)
        self.view.set_config("edit-inst-cell-name", cell.name)
        self.mode("instance")
        before = verify.revision(self.top)
        status = self.hover(-12, 0)
        for word in ("SHORT", "m45", "1×2", "M1 → A", "M1 → B"):
            self.assertIn(word, status)
        self.mouse(-12, 0)
        self.assertEqual(before, verify.revision(self.top))
        self.cancel()
        panel.tick()
        self.mode("select")
        self.mode("instance")
        self.hover(-12, -8)
        self.assertFalse(hooks.faults)
        self.accept(-12, -8)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Place)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native placement failed")
