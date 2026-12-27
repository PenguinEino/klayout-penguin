# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
# penguin: default devices
"""#615 File > New Layout, with no saved file, schematic or manual Attach."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from penguin import editor, stock_preview, ui

panel, window, hooks = ui.panel, gui.window, stock_preview.hooks
B = pya.Box


class NewLayout(unittest.TestCase):
    mouse, key, mode = gui.StockGui.mouse, gui.StockGui.key, gui.StockGui.mode

    @classmethod
    def setUpClass(cls):
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise RuntimeError("Requires Qt offscreen")
        gui.StockGui.setUpClass()
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="new-layout-", dir=os.environ["PENGUIN_RESULTS"]))

    def setUp(self):
        self.views = window.views()
        # The first click can precede both a dock tick and a deferred attach.
        panel.timer.stop()
        self.addCleanup(panel.timer.start, ui.BEAT)
        self.addCleanup(self.close_views)

    def close_views(self):
        while window.views() > self.views:
            window.current_view().cancel()
            window.close_current_view()
        gui.settle()
        panel.tick()

    def create(self, name="FRESH", tech="TR-1um", *, same=False, size=16, layers="", cancel=False):
        seen, errors = [], []

        def answer():
            dialog = gui.app.activeModalWidget()
            if not dialog:
                return
            try:
                seen.append(dialog.objectName)
                self.assertEqual(seen, ["new_layout_properties_dialog"])
                fields = {w.objectName: w for w in gui.app.allWidgets() if w.window() == dialog and w.isVisible()}
                choice = fields["tech_cbx"]
                choice.currentIndex = choice.findText(tech) if tech else 0
                self.assertGreaterEqual(choice.currentIndex, 0)
                fields["topcell_le"].text = name
                fields["window_le"].text = str(size)
                fields["current_panel_cb"].checked = same
                fields["layers_le"].text = layers
                dialog.reject() if cancel else dialog.accept()
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        timer = pya.QTimer(panel.widget)
        timer.timeout += answer
        timer.start(10)
        try:
            window.call_menu("cm_new_layout")
        finally:
            timer.stop()
            timer.timeout -= answer
        if errors:
            raise errors[0]
        self.assertTrue(seen)
        return window.current_view().active_cellview()

    def check_new(self, cv, size=16):
        # Before doing anything that pumps the event loop.
        self.view = window.current_view()
        ed = panel.require()
        self.assertEqual(ed.top, cv.cell)
        self.assertIsNone(ed.project)
        self.assertEqual(ed.mode, editor.WHILE_DRAWING)
        self.assertTrue(ed.protect and panel.snap.checked)
        self.assertEqual(cv.technology, "TR-1um")
        self.assertFalse(cv.filename())
        self.assertTrue(cv.is_dirty())
        self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
        box = self.view.box()
        self.assertAlmostEqual(min(box.width(), box.height()), size)
        self.assertEqual(box.center(), pya.DPoint(0, 0))
        self.assertTrue(panel.buttons["DRC"].enabled)
        for button in ("Place", "LVS", "Update", "Xschem"):
            self.assertFalse(panel.buttons[button].enabled, button)
        return ed

    def draw(self, cv, name, spacing):
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS[name] and node.source_cellview == cv.index():
                break
            layer.next()
        self.assertFalse(layer.at_end())
        self.view.current_layer = layer
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.mode("box")
        self.mouse(-4, -3)
        self.assertIs(hooks.ed, panel.ed)
        self.assertEqual(hooks.layer, name)
        self.mouse(0, 3)
        index = cv.layout().find_layer(*editor.LAYERS[name])

        def boxes():
            return sorted((s.bbox() for s in cv.cell.shapes(index).each()), key=lambda b: b.left)

        left, right = B(-4000, -3000, 0, 3000), B(spacing, -2000, 5000, 2000)
        self.assertEqual(boxes(), [left])
        self.mouse(5, -2)
        self.mouse(.5, 2, click=False)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertIn("snapped", panel.status.text)
        self.mouse(.5, 2, motion=False)
        self.assertEqual(boxes(), [left, right], panel.status.text)
        self.key(gui.qt.Key_Escape)
        window.cm_undo()
        self.assertEqual(boxes(), [left])
        window.cm_redo()
        self.assertEqual(boxes(), [left, right])
        self.assertFalse(self.view.is_transacting())

    def test_new(self):
        cv = self.create()
        ed = self.check_new(cv)
        self.draw(cv, "M1", 1400)
        panel.mode.currentText = "Enforce"
        self.assertTrue(ed.holds_edits)
        panel.protected.checked = False
        self.assertFalse(ed.protect)
        panel.protected.checked = True
        self.assertTrue(ed.protect)
        self.assertEqual(self.create(cancel=True), cv)
        self.assertIs(panel.require(), ed)
        self.assertTrue(window.manager().has_undo())

    def test_default(self):
        cv = self.create(tech="", layers="70/0,77/1")
        self.check_new(cv)
        layer = self.view.current_layer.current()
        self.assertEqual((layer.source_layer, layer.source_datatype), (70, 0))
        self.draw(cv, "GC", 1200)
        panel.tick()
        self.assertIn("GC.ANT", [f.rule for f in panel.ed.issues])
        self.assertTrue(panel.listed)

    def test_busy(self):
        panel.call(self.create)
        cv = window.current_view().active_cellview()
        self.check_new(cv)
        self.draw(cv, "M1", 1400)

    def test_other_tab(self):
        first = self.create("FIRST")
        old = self.check_new(first)
        index = window.current_view_index

        def nested():
            self.second = self.create("SECOND")
            window.current_view_index = index

        panel.call(nested)
        self.assertIs(panel.require(), old)
        self.assertFalse(any(ed.top == self.second.cell for ed in panel.editors))
        window.current_view_index = index + 1
        self.check_new(self.second)
        window.current_view_index = index
        self.assertIs(panel.require(), old)

    def test_same_panel(self):
        first = self.create("FIRST")
        old = self.check_new(first)
        second = self.create("SECOND", same=True)
        self.assertIsNone(panel.ed)
        self.assertIn(old, panel.editors)
        self.assertTrue(old.protect)
        self.assertTrue("new tab" in panel.status.text or "新しいタブ" in panel.status.text)
        self.view.active_cellview_index = first.index()
        panel.tick()
        self.assertIs(panel.require(), old)
        # Close the original layout. No tick between removal and New Layout.
        self.view.erase_cellview(first.index())
        self.assertFalse(first.is_valid())
        self.assertTrue(second.is_valid())
        third = self.create("THIRD", same=True)
        self.check_new(third)
        self.assertNotIn(old, panel.editors)
        self.draw(third, "M1", 1400)

    def test_other_technology(self):
        other = "OTHER_615"
        pya.Technology.create_technology(other)
        try:
            cv = self.create(tech=other)
            self.assertEqual(cv.technology, other)
            self.assertIsNone(panel.ed)
            self.assertFalse(any(ed.top == cv.cell for ed in panel.editors))
        finally:
            self.close_views()
            pya.Technology.remove_technology(other)

    def test_other_sources(self):
        cv = window.create_layout("TR-1um", 1)
        cv.cell = cv.layout().create_cell("SCRIPT")
        panel.tick()
        self.assertIsNone(panel.ed)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "saved.gds")
            cv.layout().write(path)
            loaded = window.load_layout(path, 1)
            panel.tick()
            self.assertIsNone(panel.ed)
            panel.attach()
            self.assertEqual(panel.require().top, loaded.cell)
        panel.call(panel.demo)
        owner = panel.require()
        self.assertTrue(owner.project)
        self.create("ADDITIONAL", same=True)
        self.assertIsNone(panel.ed)
        self.assertIn(owner, panel.editors)
        owner.view.active_cellview_index = 0
        panel.tick()
        self.assertIs(panel.require(), owner)
        self.assertTrue(owner.project and owner.protect)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NewLayout)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("New Layout tests failed")
