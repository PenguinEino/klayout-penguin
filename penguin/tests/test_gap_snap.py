# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""#294 The illegal gap in front of metal is skipped, with real mouse clicks.

A wire or box comes up from its own pad below a target. In the gap that would
violate the spacing it first rests at exactly the minimum spacing, and joins metal
of its own net when the pointer goes on. To another net it always keeps the spacing. Nothing red may appear on the way. The mode is
that of a new design, and the settings are those that the PDK ships.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree

import pya
from penguin import editor, gap_snap, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_keys
import shards
import test_stock_gui as gui
from test_drawing_boundaries import compare

app, window, qt = gui.app, gui.window, gui.qt
panel, hooks = ui.panel, stock_preview.hooks
P, B, R = pya.Point, pya.Box, pya.Region
SPACE = {"M1": 1400, "M2": 2000, "GC": 1200}
WIDTH = {"M1": 1800, "M2": 3000}
TARGET = B(-5000, 0, 5000, 6000)
START = B(-3000, -16000, 9000, -12000)
# An open gate layer without contacts is unfinished, not wrong.
REST = {"GA.CO", "GC.ANT", "Warning"}


class Spy(pya.EditorHooks):
    """What the canvas shows."""
    def create_shape(self, shape, view_trans):
        self.polygon = shape.polygon.dup()


spy = Spy()
spy.register("penguin.test-gap-snap")


class GapSnap(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="gap-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()

    def start(self, layer, net, view=pya.DBox(-12, -17, 12, 4), target=TARGET):
        gui.no_width_yet()
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.addCleanup(panel.cancel)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        self.layer, self.top = layer, cv.layout().create_cell("GAP")
        cv.cell = self.top
        editor.put(self.top, "A", {layer: R(START)})
        if net:
            editor.put(self.top, net, {layer: R(target)})
        else:
            self.top.shapes(cv.layout().layer(*editor.LAYERS[layer])).insert(target)
        if layer == "GC":
            self.contacts(cv.layout(), "A", (B(-2500, -15000, 14000, -13000), B(-1500, -14500, -500, -13500),
                                             B(11500, -14700, 12900, -13300)))
            self.contacts(cv.layout(), net, (B(-1500, 3000, 1500, 12000), B(-500, 4000, 500, 5000),
                                             B(-700, 8800, 700, 10200)))
        self.index = cv.layout().layer(*editor.LAYERS[layer])
        self.ed = panel.add_editor(self.view, self.top)
        self.view.add_missing_layers()
        self.view.max_hier()
        node = self.view.begin_layers()
        while node.current().layer_index() != self.index:
            node.next()
        self.view.current_layer = node
        for item in ElementTree.parse(real_keys.pdk_config()).getroot():
            if item.tag.startswith("edit-") or item.tag == "grid-micron":
                self.view.set_config(item.tag, item.text or "")
        self.view.set_config("combine-mode", "add")
        self.assertEqual(panel.mode.currentText, editor.WHILE_DRAWING)
        panel.protected.checked = panel.snap.checked = True
        panel.detour.checked = False
        self.view.zoom_box(view)
        gui.settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.old = self.shapes()

    def contacts(self, layout, net, boxes):
        """Gate metal needs a contact and a way to a top metal pin."""
        m1, cut, via = boxes
        for name, box in (("M1", m1), ("CO", cut), ("V1", via), ("M2", via.enlarged(1000))):
            self.top.shapes(layout.layer(*editor.LAYERS[name])).insert(box)
        if net:
            self.top.shapes(layout.layer(*editor.LABELS["M2"])).insert(pya.Text(net, via.center().x, via.center().y))

    def shapes(self):
        return R(self.top.shapes(self.index)).remove_properties().merged()

    def begin(self, tool, x):
        self.mode(tool)
        # A box starts at its left edge, a wire at its center.
        self.mouse(x - 1.5 if tool == "box" else x, -13)
        self.tool = tool

    def hover(self, x, gap):
        self.mouse(x + 1.5 if self.tool == "box" else x, -gap / 1000, click=False)
        lists = (hooks.markers, hooks.ghosts, hooks.guides)
        red = [m for items in lists for m in items if m.color & 0xffffff == ui.RED & 0xffffff]
        self.assertEqual(red, [], (gap, panel.status.text))
        self.assertFalse(hooks.faults, (gap, panel.status.text))

    def click(self, x, gap):
        self.mouse(x + 1.5 if self.tool == "box" else x, -gap / 1000)
        if self.tool == "path":
            self.key(qt.Key_Return)
        panel.tick()
        drawn = (self.shapes() - self.old).merged()
        self.assertFalse(drawn.is_empty(), (gap, panel.status.text, self.ed.rejected))
        return drawn

    def official(self, polygons, layer):
        """All results side by side in one run of the official deck."""
        shapes = [(layer, p.moved(40000 * i, 0)) for i, region in enumerate(polygons) for p in region.each()]
        out = Path(tempfile.mkdtemp(prefix="deck-", dir=os.environ.get("PENGUIN_RESULTS")))
        local, deck = compare(out, shapes)
        for found in (local, deck):
            self.assertLessEqual(set(found), REST if layer == "GC" else set())

    def gaps(self, layer):
        return range(50, SPACE[layer], 50)

    def undo(self):
        self.key(qt.Key_Escape)
        window.cm_undo()
        gui.settle()
        panel.tick()
        self.assertTrue((self.shapes() ^ self.old).is_empty())

    @shards.split
    def test_every_gap(self):
        """No red mark at any grid step of the gap. Clicks at both ends and in the middle."""
        for layer, net in shards.part([(layer, net) for layer in SPACE for net in ("A", "", "B")]):
            for tool in ("path", "box"):
                results = []
                with self.subTest(layer=layer, net=net, tool=tool):
                    self.start(layer, net)
                    for x in (0, 4.5):  # Below the middle, and half beside the corner.
                        self.begin(tool, x)
                        for gap in self.gaps(layer):
                            self.hover(x, gap)
                        self.key(qt.Key_Escape)
                        for gap in (50, SPACE[layer] // 250 * 100, SPACE[layer] // 200 * 150, SPACE[layer] - 50):
                            self.begin(tool, x)
                            drawn = self.click(x, gap)
                            merged = self.shapes()
                            if net != "A":
                                # Metal without a net joins only where the pointer is on it (#403).
                                self.assertEqual(drawn.bbox().top, -SPACE[layer], (x, gap))
                                self.assertEqual(merged.count(), 2)
                            elif gap > SPACE[layer] / 2:  # The closer one of the edge and the metal wins.
                                self.assertEqual(drawn.bbox().top, -SPACE[layer], (x, gap))
                                self.assertEqual(merged.count(), 2)
                            else:
                                self.assertEqual(merged.count(), 1, (x, gap, panel.status.text))
                            results.append(merged)
                            self.undo()
                    self.official(results, layer)
                self.doCleanups()

    def test_close_up(self):
        """A gap that spans hundreds of pixels, as in the report of the owner."""
        for net in ("A", "B"):
            with self.subTest(net=net):
                self.start("M1", net)
                self.begin("path", 0)
                self.view.zoom_box(pya.DBox(-2, -1.6, 2, .8))
                gui.settle()
                for gap in self.gaps("M1"):
                    self.hover(0, gap)
                if os.environ.get("PENGUIN_RESULTS"):
                    self.hover(0, 700)
                    window.grab().save(str(gui.results / f"close-{net}.png"))
                drawn = self.click(0, 550)
                self.assertEqual(self.shapes().count(), 1 if net == "A" else 2)
                if net == "B":
                    self.assertEqual(drawn.bbox().top, -SPACE["M1"])
            self.doCleanups()

    def test_after_a_via(self):
        """The wire that continues on M2 after V."""
        for net in ("A", "B"):
            for gap in (50, 800, 1950):
                with self.subTest(net=net, gap=gap):
                    self.start("M2", net)
                    self.top.shapes(self.index).clear()
                    editor.put(self.top, net, {"M2": R(TARGET)})
                    editor.put(self.top, "A", {"M1": R(START)})
                    self.ed.refresh()
                    node = self.view.begin_layers()
                    while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS["M1"]:
                        node.next()
                    self.view.current_layer = node
                    self.old = self.shapes()
                    self.begin("path", 0)
                    self.mouse(0, -9, click=False)
                    real_keys.press(qt.Key_V)
                    gui.settle()
                    self.mouse(0, -9)
                    self.mouse(0, -8, click=False)
                    self.assertEqual(hooks.layer, "M2", panel.status.text)
                    self.hover(0, gap)
                    # Ctrl works at once on the new layer, also when the wire rests at an edge and
                    # the timer of the dock takes over the new layout before or while it is down.
                    panel.tick()
                    panel.tracking.check()
                    for kind, held in ((pya.QEvent.KeyPress, True), (pya.QEvent.KeyRelease, False)):
                        gui.ctrl(self.canvas, held)
                        gui.settle()
                        self.ed.geometry_generation += 1
                        panel.tick()
                        panel.tracking.check()
                        self.assertEqual(panel.tracking.released, held)
                        self.assertEqual(bool(hooks.faults), held, panel.status.text)
                    self.hover(0, 3000)
                    self.hover(0, gap)
                    drawn = self.click(0, gap)
                    self.assertEqual(self.shapes().count(), 1 if net == "A" and gap < 1000 else 2, panel.status.text)
                    if net == "A" and gap > 1000:
                        self.assertEqual(drawn.bbox().top, -2000)
                    if net == "B":
                        self.assertEqual(drawn.bbox().top, -SPACE["M2"])
                self.doCleanups()

    def test_edge_can_be_clicked(self):
        """The owner could not click at the edge of the gap. It holds for 8 pixels or more at any zoom."""
        for tool in ("path", "box"):
            for view in (pya.DBox(-90, -60, 90, 60), pya.DBox(-12, -17, 12, 4), pya.DBox(-3, -14, 3, 1)):
                with self.subTest(tool=tool, view=str(view)):
                    self.start("M1", "A", pya.DBox(-12, -17, 12, 4))
                    self.begin(tool, 0)
                    self.view.zoom_box(view)
                    gui.settle()
                    pixel = 1000 / self.view.viewport_trans().mag / (
                        self.view.viewport_width() / self.canvas.width)  # One step of the mouse in nm.
                    held = 0
                    states = []
                    for i in range(round(1400 / pixel) + 14, -1, -1):
                        self.hover(0, i * pixel)
                        end = self.top_edge()
                        states.append("edge" if end == -1400 else "joined" if end >= 0 else "free")
                    held = states.count("edge")
                    self.assertGreaterEqual(held, 8, states)
                    # One change each, without flicker.
                    changes = [s for i, s in enumerate(states) if not i or s != states[i - 1]]
                    self.assertEqual([c for c in changes if c != "free"], ["edge", "joined"], states)
                    self.key(qt.Key_Escape)
                self.doCleanups()

    def test_no_flicker(self):
        """The wire joins later on the way in than it lets go on the way out, and the text tells which."""
        for tool in ("path", "box"):
            with self.subTest(tool=tool):
                self.start("M1", "A")
                self.begin(tool, 0)
                for gap, joined in ((1300, False), (700, False), (500, True), (700, True), (900, False), (700, False)):
                    self.hover(0, gap)
                    self.assertEqual(self.top_edge() >= 0, joined, (gap, panel.status.text))
                    self.assertIn(gap_snap.label(joined), panel.status.text)
                self.key(qt.Key_Escape)
            self.doCleanups()

    def top_edge(self):
        """Where the wire or box on display ends."""
        return spy.polygon.bbox().top

    def test_free_outside_the_gap(self):
        """Nothing pulls the wire before the gap, and Ctrl or the switch releases it."""
        self.start("M1", "A")
        self.begin("path", 0)
        self.hover(0, 2500)
        self.assertNotIn("snapped", panel.status.text)
        self.key(qt.Key_Escape)
        self.begin("path", 0)
        self.hover(0, 700)
        for kind, held in ((pya.QEvent.KeyPress, True), (pya.QEvent.KeyRelease, False)):
            gui.ctrl(self.canvas, held)
            gui.settle()
            self.mouse(0, -.75, click=False)
            self.assertEqual(bool(hooks.faults), held, panel.status.text)
        self.key(qt.Key_Escape)
        panel.snap.checked = False
        self.begin("path", 0)
        self.mouse(0, -.7, click=False)
        self.assertTrue(hooks.faults)
        self.key(qt.Key_Escape)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GapSnap)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Gap snap failed")
