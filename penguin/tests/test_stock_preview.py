# SPDX-License-Identifier: GPL-3.0-or-later
"""Pre-commit feedback from built-in KLayout tools, driven by Qt mouse events."""
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import pya
from penguin import editor, stock_click, stock_preview, ui, verify

app, qt = pya.QApplication, pya.Qt
P, B, R = pya.Point, pya.Box, pya.Region
window = pya.MainWindow.instance()
panel, hooks = ui.panel, stock_preview.hooks


def settle():
    for _ in range(4):
        app.processEvents()


class StockPreview(unittest.TestCase):
    def setUp(self):
        window.resize(1400, 960)
        window.show()
        self.cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = self.cv.layout()
        self.top = ly.create_cell("STOCK")
        self.cv.cell = self.top
        editor.put(self.top, "A", {"M1": R(B(-15000, -2000, -9000, 2000))})
        editor.put(self.top, "B", {"M1": R(B(9000, -2000, 15000, 2000))})
        editor.put(self.top, "C", {"M2": R(B(-15000, -3000, 15000, 3000))})
        self.metal = self.top.shapes(ly.layer(*editor.LAYERS["M1"]))
        self.metal.insert(B(-3000, 6000, 3000, 10000))
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        self.layer("M1")
        for key, value in (("edit-grid", "0.5"), ("edit-snap-to-objects", "false"),
                           ("combine-mode", "add"), ("edit-path-width", "2")):
            self.view.set_config(key, value)
        settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        settle()
        # These tests look at the check behind a Box or Polygon. With the area of #294 it stops before there is anything to warn of.
        for source in (hooks.corner, hooks.vertex):
            source.on = False
            self.addCleanup(setattr, source, "on", True)
        self.before = verify.revision(self.top)

    def layer(self, name):
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS[name]:
                self.view.current_layer = layer
                return
            layer.next()
        self.fail(name)

    def mouse(self, x, y, click=False, double=False):
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        events = [(pya.QEvent.MouseMove, qt.NoButton, qt.NoButton)]
        if click:
            events.extend([(pya.QEvent.MouseButtonPress, qt.LeftButton, qt.LeftButton),
                           (pya.QEvent.MouseButtonRelease, qt.LeftButton, qt.NoButton)])
        if double:
            events.extend([(pya.QEvent.MouseButtonDblClick, qt.LeftButton, qt.LeftButton),
                           (pya.QEvent.MouseButtonRelease, qt.LeftButton, qt.NoButton)])
        for event, button, held in events:
            app.sendEvent(self.canvas, pya.QMouseEvent(event, pos, button, held, qt.NoModifier))
            settle()

    def esc(self):
        for event in (pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
            app.sendEvent(self.canvas, pya.QKeyEvent(event, int(qt.Key_Escape), qt.NoModifier))
            settle()

    def cleared(self):
        self.assertIsNone(hooks.ed)
        self.assertFalse(hooks.faults)
        self.assertFalse(hooks.markers)
        self.assertFalse(panel.status.text.startswith("Native ·"), panel.status.text)

    def warning(self, code, layer="M1", color=ui.RED):
        self.assertIs(hooks.ed, self.ed, panel.status.text)
        self.assertTrue(hooks.faults, panel.status.text)
        first = hooks.faults[0]
        self.assertEqual((first.rule, first.layer), (code, layer), panel.status.text)
        self.assertIn(code, panel.status.text)
        self.assertIn("µm", panel.status.text)
        # Only Notify, which refuses nothing, warns on the canvas before the click.
        self.assertEqual(color in {m.color & 0xffffff for m in hooks.markers}, panel.mode.currentText == "Notify")
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertFalse(self.view.is_transacting())
        return first

    def test_box(self):
        stock_preview.install(panel)
        self.assertIs(stock_preview.hooks, hooks)
        self.view.switch_mode("box")
        self.mouse(-10, -1, True)
        hooks.corner.on = True
        self.mouse(10, 1)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertIn("(7.5, 1)", panel.status.text)
        hooks.corner.on = False
        self.mouse(10, 1)
        f = self.warning("SHORT")
        self.assertEqual(f.nets, ("A", "B"))
        self.assertEqual(f.box.center().x, 9500)
        self.assertFalse(hooks.markers)
        self.mouse(0, 1)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertIn("M1 · A", panel.status.text)
        self.mouse(10, 1, True)
        self.cleared()
        self.assertEqual(verify.revision(self.top), self.before)
        panel.tick()
        self.assertIn("Rejected", panel.status.text)
        self.assertIn("Short", panel.status.text)
        # The first corner is still there.
        self.mouse(0, 1, True)
        self.cleared()
        after = verify.revision(self.top)
        self.assertNotEqual(self.before, after)
        window.cm_undo()
        self.assertEqual(verify.revision(self.top), self.before)
        self.mouse(-10, -1, True)
        self.mouse(10, 1)
        self.warning("SHORT")
        self.esc()
        self.cleared()
        window.cm_redo()
        self.assertEqual(verify.revision(self.top), after)
        self.cleared()

    def test_path(self):
        self.view.switch_mode("path")
        self.mouse(-10, 0, True)
        for x in (17, 8):
            # #294: with Smart snap the wire goes no further than the minimum spacing. Without it the check still warns.
            self.mouse(x, 0)
            self.assertFalse(hooks.faults, panel.status.text)
            self.assertEqual(round(hooks.steer.end().x, 6), 7.6)  # Up to the exact spacing in front of B at 9.
        panel.snap.checked = False
        self.addCleanup(setattr, panel.snap, "checked", True)
        self.mouse(17, 0)
        self.warning("SHORT")
        self.mouse(8, 0)
        self.warning("M1.S1")
        self.mouse(0, 0)
        self.assertIn("M1 · A", panel.status.text)
        self.assertFalse(hooks.faults)
        self.mouse(0, 0, True, True)
        self.cleared()
        self.assertTrue(any(s.is_path() for s in self.metal.each()))

    def test_polygon(self):
        self.view.switch_mode("polygon")
        self.mouse(-10, -1, True)
        self.mouse(-10, 1, True)
        self.mouse(10, 1, True)
        self.mouse(10, -1)
        self.warning("SHORT")
        self.esc()
        self.cleared()
        self.assertEqual(verify.revision(self.top), self.before)
        self.view.switch_mode("polygon")
        self.mouse(-10, -1, True)
        self.mouse(-10, 1, True)
        self.mouse(0, 1, True)
        self.mouse(0, -1)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertIn("M1 · A", panel.status.text)
        self.mouse(0, -1, True, True)
        self.cleared()
        self.assertNotEqual(verify.revision(self.top), self.before)

    def test_modes(self):
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.view.switch_mode("box")
            self.mouse(-10, -0.5, True)
            self.mouse(2, 0.5)
            if mode == "Post Edit":
                self.assertIn(mode, panel.status.text)
                self.assertFalse(hooks.faults)
                self.assertFalse(hooks.markers)
            else:
                self.warning("M1.W1", color=ui.RED)
            self.mouse(10, 0.5)
            self.warning("SHORT")
            self.esc()
            self.cleared()

    def test_mode_change_during_drag(self):
        self.addCleanup(setattr, panel.snap, "checked", panel.snap.checked)
        panel.snap.checked = False
        self.view.switch_mode("box")
        self.mouse(-10, 0, True)
        self.mouse(0, 1)
        self.warning("M1.W1")
        panel.mode.currentText = "Post Edit"
        self.assertFalse(hooks.markers)
        self.mouse(1, 1)
        self.assertFalse(hooks.faults)
        self.assertIn("Post Edit", panel.status.text)
        panel.mode.currentText = "Notify"
        self.warning("M1.W1", color=ui.RED)
        self.mouse(2, 1)
        self.warning("M1.W1", color=ui.RED)
        self.esc()
        self.cleared()

    def test_metal_without_a_net(self):
        panel.net.currentText = "B"
        self.view.switch_mode("box")
        self.mouse(-3, -1, True)
        self.mouse(3, 0)
        self.warning("M1.W1")
        self.assertIn("M1.W1 width 1 < 1.8", panel.status.text)
        self.assertIn("Δ ≥ 0.8 µm", panel.status.text)
        self.assertFalse(hooks.ghosts)
        self.mouse(3, 1)
        # Metal without a net may stay unconnected.
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertIn("M1 · unconnected", panel.status.text)
        self.esc()
        self.view.switch_mode("box")
        self.mouse(-10, -1, True)
        self.mouse(0, 8)
        # The loose metal at the top joins A.
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertIn("M1 · A", panel.status.text)
        self.mouse(0, 1)
        self.assertIn("M1 · A", panel.status.text)
        self.esc()
        self.cleared()

    def test_native_layer(self):
        self.view.switch_mode("box")
        self.mouse(-10, -1.5, True)
        self.mouse(10, 1.5)
        self.warning("SHORT")
        self.layer("M2")
        self.mouse(11, 1.5)
        self.assertIn("M2 · C", panel.status.text)
        self.assertFalse(hooks.faults)
        self.esc()
        self.cleared()
        self.assertEqual(verify.revision(self.top), self.before)

    def refused_start(self, reason):
        """Every direction is illegal here, so the box does not even begin."""
        self.mouse(-13, -1, True)
        self.assertIsNone(hooks.ed)
        self.assertIn("Rejected", panel.status.text)
        self.assertIn(reason, panel.status.text)
        self.assertEqual(verify.revision(self.top), self.before)

    def test_via_touches_both_layers(self):
        self.cv.layout().layer(*editor.LAYERS["V1"])
        self.view.add_missing_layers()
        self.layer("V1")
        self.view.switch_mode("box")
        self.refused_start("Short: A, C")
        with patch.object(stock_click, "assess", return_value=None):
            self.mouse(-13, -1, True)
        self.mouse(-11, 1)
        self.assertEqual(self.warning("SHORT", "V1").nets, ("A", "C"))
        self.esc()
        self.cleared()

    def test_device_layer(self):
        self.cv.layout().layer(*editor.LAYERS["AN"])
        self.view.add_missing_layers()
        self.layer("AN")
        self.view.switch_mode("box")
        # The start itself is legal. The box is still too narrow.
        self.mouse(-13, -1, True)
        self.assertNotIn("Rejected", panel.status.text)
        self.mouse(-12, 1)
        self.warning("AN.W1", "AN")
        self.esc()
        self.cleared()

    def test_disable_protection_and_change_tool(self):
        self.view.switch_mode("box")
        self.mouse(-10, -1, True)
        self.mouse(10, 1)
        self.warning("SHORT")
        panel.protected.checked = False
        self.cleared()
        self.mouse(11, 1)
        self.cleared()
        self.esc()
        panel.protected.checked = True
        self.view.switch_mode("box")
        self.mouse(-10, -1, True)
        self.mouse(10, 1)
        self.warning("SHORT")
        self.view.switch_mode("select")
        self.cleared()
        self.esc()

    def test_other_view(self):
        self.view.switch_mode("box")
        self.mouse(-10, -1, True)
        self.mouse(10, 1)
        self.warning("SHORT")
        other = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        other.cell = other.layout().create_cell("STOCK")
        metal = other.cell.shapes(other.layout().layer(*editor.LAYERS["M1"]))
        metal.insert(B(-2000, -2000, 2000, 2000))
        self.view = window.current_view()
        self.view.add_missing_layers()
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        self.layer("M1")
        self.view.switch_mode("box")
        settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.mouse(-10, -1, True)
        self.mouse(10, 1)
        self.cleared()
        self.mouse(10, 1, True)
        self.assertEqual(metal.size(), 2)
        self.cleared()
        self.assertEqual(verify.revision(self.top), self.before)

    def test_other_cell_and_text(self):
        self.view.switch_mode("text")
        self.mouse(0, 0)
        self.cleared()
        self.esc()
        other = self.cv.layout().create_cell("UNATTACHED")
        self.cv.cell = other
        self.layer("M1")
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        self.view.switch_mode("box")
        self.mouse(-10, -1, True)
        self.mouse(10, 1)
        self.cleared()
        self.esc()
        self.assertTrue(other.is_empty())

    def test_dirty_after_undo(self):
        self.view.switch_mode("box")
        self.mouse(10, -1, True)
        self.mouse(4, 1, True)
        after = verify.revision(self.top)
        self.assertNotEqual(after, self.before)
        window.cm_undo()
        # Start the next shape before the periodic dock refresh. If the
        # previous B stub survives in the cache, x=6 reports a false short.
        self.mouse(-10, -1, True)
        self.mouse(6, 1)
        self.assertFalse(hooks.faults)
        self.assertIn("M1 · A", panel.status.text)
        panel.tick()
        self.mouse(11, 1)
        self.warning("SHORT")
        self.esc()
        window.cm_redo()
        self.before = after
        self.view.switch_mode("box")
        self.mouse(-10, -1, True)
        self.mouse(6, 1)
        self.warning("SHORT")
        self.esc()
        self.cleared()

    def test_external_schematic_change(self):
        self.view.switch_mode("box")
        self.mouse(-10, -1, True)
        self.mouse(10, 1)
        self.warning("SHORT")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old.sch"
            path.write_text("original")
            project = {"source": str(path), "revision": editor.schematic._hash(path)}
            path.write_text("updated")
            # Only the edit freshness check needs a project in this fixture.
            self.ed.project = project
            try:
                self.mouse(11, 1)
                self.assertIn("回路図が変わっています", panel.status.text)
                self.assertNotIn("SHORT", panel.status.text)
                self.assertFalse(hooks.markers)
                self.assertFalse(hooks.faults)
            finally:
                self.ed.project = None
        self.mouse(12, 1)
        self.warning("SHORT")
        self.esc()
        self.cleared()

    def test_boolean_layer_and_unverified(self):
        from unittest.mock import patch
        from penguin import stock_delete
        self.cv.layout().layer(*editor.LAYERS["AN"])
        self.view.add_missing_layers()
        self.layer("M1")
        self.view.set_config("combine-mode", "merge")
        self.view.switch_mode("box")
        self.mouse(-10, -1, True)
        self.mouse(10, 1)
        self.warning("SHORT")
        with patch.object(stock_delete, "ready", return_value=False):
            self.mouse(11, 1)
            self.assertIn("unverified", panel.status.text)
            self.assertIn(panel.notice.text, ("ここは未検査", "Not checked here"))
            self.assertFalse(hooks.faults)
            self.assertEqual({m.color & 0xffffff for m in hooks.markers}, {ui.BLUE})
        self.layer("AN")
        self.mouse(12, 1)
        self.assertFalse(hooks.faults, panel.status.text)
        self.esc()
        self.cleared()

    def test_boolean(self):
        self.view.set_config("combine-mode", "erase")
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.view.switch_mode("box")
            self.mouse(-10, -1, True)
            self.mouse(10, 1)
            self.assertIn("+blue −violet", panel.status.text)
            if mode == "Post Edit":
                self.assertIn("DRC deferred", panel.status.text)
                self.assertFalse(hooks.faults)
            else:
                self.warning("M1.W1", color=ui.RED)
            self.assertIn(ui.VIOLET, [m.color & 0xffffff for m in hooks.markers])
            self.esc()
            self.cleared()


suite = unittest.defaultTestLoader.loadTestsFromTestCase(StockPreview)
if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
    raise RuntimeError("Stock preview failed")
