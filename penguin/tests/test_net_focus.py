# SPDX-License-Identifier: GPL-3.0-or-later
"""Highlighted nets and layers stay bright, everything else is dimmed or hidden.

Synthetic Qt gestures, offscreen. The brightness is read from the canvas image.
"""
import os
from pathlib import Path
import sys
import unittest

import pya
from penguin import editor, net_focus, stock_preview, ui, wording

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_keep_drawing import KeepDrawing, gui, hooks, panel, qt, window

B, P, R = pya.Box, pya.Point, pya.Region
focus = panel.net_focus
SHIFT = qt.ShiftModifier


class NetFocus(KeepDrawing):
    """Net A has pads around (-12, 0) and (-12, 8), net B around (12, 0). See MoveVeto."""

    def setUp(self):
        super().setUp()
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        self.addCleanup(focus.clear)
        self.put("C", "M1", -2000, -8000, 2000, -4000)
        self.put("D", "M2", -4000, 3000, 4000, 7000)
        self.put(None, "M1", 6000, 5000, 14000, 9000)
        self.mode("select")
        focus.tick(force=True)

    def put(self, net, layer, *box):
        if net:
            editor.put(self.top, net, {layer: R(B(*box))})
        else:
            self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer])).insert(B(*box))
        gui.settle()
        panel.tick()
        stock_preview.hooks.width._watch()  # Its timer would change the Path settings during a test.

    def press(self, key, modifiers=qt.NoModifier):
        for kind in (pya.QEvent.ShortcutOverride, pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
            gui.app.sendEvent(self.canvas, pya.QKeyEvent(kind, int(key), modifiers))
        gui.settle()

    def image(self, name=None):
        gui.settle()
        self.view.get_screenshot_pixels()  # Waits for the drawing threads.
        gui.settle()
        image = self.canvas.grab().toImage()
        if name:
            image.save(os.path.join(os.environ.get("PENGUIN_RESULTS", "/tmp"), name + ".png"))
        return image

    def contrast(self, image, *box):
        """Mean distance from the white canvas inside a box in µm.

        Every pixel counts. A step would alias with the hatching.
        """
        t, scale = self.view.viewport_trans(), self.view.viewport_width() / image.width()
        a, b = (t * pya.DPoint(*box[:2]), t * pya.DPoint(*box[2:]))
        total = count = 0
        for x in range(round(a.x / scale), round(b.x / scale)):
            for y in range(round(a.y / scale), round(b.y / scale)):
                c = image.pixel(x, image.height() - 1 - y) & 0xffffff
                total += 765 - (c >> 16) - (c >> 8 & 255) - (c & 255)
                count += 1
        return total / count

    PADS = {"A": (-14.6, .8, -9.4, 1.8), "A2": (-14.6, 8.8, -9.4, 9.8), "B": (9.4, .8, 14.6, 1.8),
            "C": (-1.6, -5.2, 1.6, -4.2), "D": (-3.6, 5.8, 3.6, 6.8)}

    def contrasts(self, name=None):
        image = self.image(name)
        return {k: self.contrast(image, *box) for k, box in self.PADS.items()}

    def settings(self):
        """Every property of the layer panel, the configuration and the geometry."""
        nodes, it = [], self.view.begin_layers()
        while not it.at_end():
            node = it.current()
            nodes.append((node.source, node.visible, node.fill_color, node.frame_color, node.fill_brightness,
                          node.frame_brightness, node.dither_pattern, node.line_style, node.width, node.transparent))
            it.next()
        config = {k: self.view.get_config(k) for k in self.view.get_config_names()}
        path = os.path.join(str(self.folder), "layers.lyp")
        self.view.save_layer_props(path)
        return nodes, config, Path(path).read_text(), self.content(), window.manager().transaction_for_undo()

    def test_off(self):
        """Nothing is added to the canvas or to the status until the user asks."""
        self.mouse(-12, 0, click=False)
        self.mouse(-12, 0)
        self.view.zoom_box(pya.DBox(-16, -4, -8, 4))
        focus._name()
        self.assertFalse(focus.active or focus.marks or focus.names)
        self.assertEqual((self.view.spotlight(), self.view.layer_focus()), (0, 0))
        self.assertNotIn("Esc restores", panel.status.text)

    def test_two_nets(self):
        """The metal of two nets keeps its brightness and the rest fades. Read from the image."""
        before, settings = self.contrasts("focus-off"), self.settings()
        focus.toggle("A")
        focus.toggle("B")
        after = self.contrasts("focus-nets")
        for k in ("A", "A2", "B"):
            self.assertLess(abs(after[k] - before[k]), .15 * before[k], (k, before, after))
        # The rest sinks into the dark ground beside it.
        image = self.image()
        ground = self.contrast(image, -7, -9, -4, -7)
        for k in ("C", "D"):
            self.assertLess(abs(after[k] - ground), .5 * before[k], (k, before, after, ground))
        self.assertEqual({(m.color & 0xffffff, m.line_style) for m in focus.marks}, set(net_focus.STYLES[:2]))
        self.assertEqual(self.settings(), settings)
        self.assertIn("Highlight: A, B", panel.status.text)
        self.press(qt.Key_Escape)
        self.assertFalse(focus.active or focus.marks)
        self.assertEqual(self.view.spotlight(), 0)
        self.assertEqual(self.contrasts(), before)

    def test_layers(self):
        """M1 with its via and M2 stay. Another layer is dimmed, then hidden, then back."""
        self.top.shapes(self.top.layout().layer(*editor.LAYERS["AN"])).insert(B(5000, -9000, 9000, -5000))
        gui.settle()
        panel.tick()
        stock_preview.hooks.width._watch()  # Its timer writes a setting once. Not between the two readings.
        spot = 5.4, -7.2, 7.2, -5.4  # Between the lines of the grid, 2.5 µm apart.
        before, settings = self.contrast(self.image(), *spot), self.settings()
        pads = self.contrasts()
        self.assertGreater(before, 5)
        self.press(ord("H"))
        dim = self.contrast(self.image("focus-layers"), *spot)
        self.assertTrue(0 < dim < .6 * before, (dim, before))
        self.assertEqual(self.contrasts(), pads)
        self.assertEqual(self.view.layer_focus(), net_focus.DIM)
        self.press(ord("H"))
        self.assertLess(self.contrast(self.image("focus-hide"), *spot), .1 * before)
        self.assertEqual(self.contrasts(), pads)
        self.assertEqual(self.settings(), settings)
        self.press(ord("H"))
        self.assertEqual((focus.mode, self.view.layer_focus()), ("normal", 0))
        self.assertAlmostEqual(self.contrast(self.image(), *spot), before)

    def test_layer_follows_drawing(self):
        lit = lambda name: focus.layers(self.ed.base.tech, name)
        self.assertEqual(lit("M1"), {"M1", "V1", "M2"})
        self.assertEqual(lit("AN"), {"AN"})

    def test_pointer(self):
        """Shift+H takes the net under the pointer. Unknown metal is refused and named by nobody."""
        self.mouse(-12, 0, click=False)
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, ["A"])
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, [])
        self.mouse(10, 7, click=False)
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, [])
        self.assertIn("No net on this metal", panel.status.text)
        # It is no other net, so it removes a highlight.
        focus.show(["A"])
        self.press(ord("H"), SHIFT)
        self.assertEqual(focus.nets, [])

    def test_names(self):
        """Only metal with one known net has a name, and only when it fits."""
        def shown():
            return sorted((name, (at.x, at.y)) for name, _, at in net_focus.labels(
                self.ed.base, self.view.box().to_itype(.001), ["M1", "M2"],
                1000 * self.view.box().width() / self.canvas.width))
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        names = shown()
        self.assertEqual({n for n, _ in names}, {"A", "B", "C", "D"})
        self.assertEqual(len(names), 5)
        focus._name()
        self.assertFalse(focus.names)  # Only while the user highlights something.
        focus.cycle()
        self.assertEqual(len(focus.names), 5)
        focus.toggle("A")
        self.assertEqual(len(focus.names), 2)
        focus.toggle("A")
        self.image("focus-names")
        self.view.zoom_box(pya.DBox(-600, -400, 600, 400))
        self.assertEqual(shown(), [])
        focus._name()
        self.assertFalse(focus.names)
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        focus._name()
        self.assertEqual(len(focus.names), 5)
        self.press(qt.Key_Escape)
        self.assertFalse(focus.names)

    def test_drawing(self):
        """Pan, zoom, a drawing and Undo keep the marks on the metal of the net."""
        focus.toggle("A")
        boxes = lambda: sorted(str(p.bbox()) for _, p in net_focus.outlines(self.ed.base, "A"))
        self.assertEqual(len(focus.marks), 2)
        self.view.pan_left()
        self.view.zoom_box(pya.DBox(-24, -14, 16, 10))
        gui.settle()
        self.assertEqual(len(focus.marks), 2)
        start = boxes()
        self.mode("path")
        self.mouse(-12, 0)
        self.mouse(-12, 8, click=False)
        self.assertEqual(focus.nets, ["A"])
        # Esc ends the drawing first.
        self.press(qt.Key_Escape)
        self.view.cancel()
        self.assertEqual(focus.nets, ["A"])
        self.mode("path")
        self.mouse(-12, 0)
        self.mouse(-12, 8, double=True)
        panel.tick()
        self.assertEqual((len(focus.marks), len(boxes())), (1, 1))
        window.call_menu("cm_undo")
        # The old outline is gone at once, not with the next extraction.
        self.assertFalse(focus.marks)
        gui.settle()
        panel.tick()
        self.assertEqual((len(focus.marks), boxes()), (2, start))
        self.image("focus-undo")

    def test_place_and_net(self):
        """A drawing shows its placeable area. The net keeps its marks, and its dimming returns."""
        focus.toggle("A")
        self.assertEqual(set(panel.spotlight.areas), {"net"})
        self.mode("path")
        self.mouse(-12, 0)
        self.mouse(-8, 0, click=False)
        while hooks.area.busy:
            gui.app.processEvents()
        self.assertEqual(set(panel.spotlight.areas), {"net", "place"})
        self.assertTrue(focus.marks)
        self.view.cancel()
        gui.settle()
        self.assertEqual(set(panel.spotlight.areas), {"net"})

    def test_many_shapes(self):
        """Beyond the limit the rest stays bright as an area."""
        self.addCleanup(setattr, net_focus, "OUTLINES", net_focus.OUTLINES)
        net_focus.OUTLINES = 1
        before = self.contrasts()
        focus.toggle("A")
        self.assertEqual(len(focus.marks), 1)
        after = self.contrasts()
        for k in ("A", "A2"):
            self.assertLess(abs(after[k] - before[k]), .15 * before[k], (k, before, after))

    def test_button(self):
        panel.net.currentText = "B"
        panel.call(panel.net_focus.toggle, panel.net.currentText)
        self.assertEqual(focus.nets, ["B"])
        panel.call(panel.net_focus.toggle, panel.net.currentText)
        self.assertEqual(focus.nets, [])


if __name__ == "__main__":
    suite = unittest.TestSuite(NetFocus(name) for name in vars(NetFocus) if name.startswith("test_")
                               and (not os.environ.get("ONLY") or name in os.environ["ONLY"].split()))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("The highlight is wrong")
