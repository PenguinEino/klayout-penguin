# SPDX-License-Identifier: GPL-3.0-or-later
"""How open connections look on the canvas, read back from its pixels."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import pya
from penguin import dimension, ratsnest, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stock_gui import settle, window

dock = ui.panel
E = pya.DEdge


class Ratsnest(unittest.TestCase):
    def setUp(self):
        window.resize(1000, 800)
        window.show()
        window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        cell = self.view.active_cellview().layout().create_cell("TOP")
        self.view.active_cellview().cell = cell
        for name, value in (("background-color", "#000000"), ("grid-visible", "false")):
            self.addCleanup(self.view.set_config, name, self.view.get_config(name))
            self.view.set_config(name, value)
        self.view.zoom_box(pya.DBox(-10, -10, 10, 10))
        settle()
        self.canvas = next(w for w in pya.QApplication.allWidgets() if w.objectName == "canvas" and w.isVisible())
        self.lines = []
        self.addCleanup(lambda: dock.clear(self.lines))

    def line(self, *points, level=ratsnest.REST):
        self.lines.append(ratsnest.Line(self.view, E(*points), level))
        return self.lines[-1]

    def across(self, x, y):
        """Green of the pixels on a short vertical cut through a place in µm."""
        settle()
        image = self.canvas.grab().toImage()
        scale = image.width() / self.view.viewport_width()
        at = self.view.viewport_trans() * pya.DPoint(x, y)
        row = round(image.height() - at.y * scale)
        reach = round(6 * self.view.viewport_width() / self.canvas.width)
        return [pya.QColor(image.pixel(round(at.x * scale), row + i)).green for i in range(-reach, reach + 1)]

    def width(self):
        """Pixels of the screen across a line."""
        return max(1, int(ratsnest.WIDTH * self.view.viewport_width() / self.canvas.width + .5))

    def test_sharp_pixels(self):
        """In every direction all pixels across a line have the whole strength, without gaps."""
        lines = {"horizontal": (-8, .013, 8, .013), "vertical": (.013, -8, .013, 8), "diagonal": (-7, -7, 7, 7),
                 "flat": (-8, -1, 8, 1.3), "steep": (-1, -8, 1.7, 8)}
        found = {}
        for level in ratsnest._LEVELS:
            wanted = round((248 + 7 * level[1]) * level[0])
            for name, points in lines.items():
                for zoom in (10, 23):
                    self.view.zoom_box(pya.DBox(-zoom, -zoom, zoom, zoom))
                    line = self.line(*points, level=level)
                    settle()
                    image = self.canvas.grab().toImage()
                    scale, edge = image.width() / self.view.viewport_width(), E(*points)
                    tall = abs(edge.dy()) > abs(edge.dx())
                    strengths = set()
                    for i in range(150):
                        at = self.view.viewport_trans() * (edge.p1 + edge.d() * (.1 + i / 190))
                        x, y = round(at.x * scale), round(image.height() - at.y * scale)
                        cut = [pya.QColor(image.pixel(x + k * tall, y + k * (not tall))).green for k in range(-4, 5)]
                        # A cut through a slanted line meets one pixel more if the line is wider than one.
                        most = self.width() + (self.width() > 1 and name not in ("horizontal", "vertical"))
                        self.assertIn(sum(v > 0 for v in cut), range(self.width(), most + 1), (name, level, cut))
                        strengths.update(v for v in cut if v)
                    self.assertTrue(all(abs(v - wanted) <= 1 for v in strengths), (name, level, strengths, wanted))
                    found[level] = wanted
                    line._destroy()
        print("Strength at scale", self.view.viewport_width() / self.canvas.width, found)
        self.assertLess(found[ratsnest.BACK] * 1.5, found[ratsnest.REST])
        self.assertLess(found[ratsnest.REST] * 1.2, found[ratsnest.ACTIVE])

    def test_over_shapes(self):
        """A line is brighter than the shape below it, and lets the shape through."""
        layout = self.view.active_cellview().layout()
        layer = layout.layer(1, 0)
        self.view.active_cellview().cell.shapes(layer).insert(pya.DBox(-5, -5, 5, 5))
        self.view.add_missing_layers()
        node = next(n for n in self.view.each_layer() if n.source_layer == 1)
        node.fill_color, node.dither_pattern = 0x0040a0, 0
        self.view.set_layer_properties(self.view.begin_layers(), node)
        self.view.max_hier()
        line = self.line(-8, 0, 8, 0)
        cut = self.across(2, 0)
        below, over = cut[0], max(cut)
        self.assertGreater(below, 0)
        self.assertAlmostEqual(over, below * (1 - ratsnest.REST[0] ** 2) + 248 * ratsnest.REST[0], delta=3)
        self.assertEqual(sum(v != below for v in cut), self.width(), cut)
        # On a light canvas the line darkens the red instead.
        line._destroy()
        self.view.set_config("background-color", "#ffffff")
        self.line(-8, 7, 8, 7)
        settle()
        image = self.canvas.grab().toImage()
        scale, at = image.width() / self.view.viewport_width(), self.view.viewport_trans() * pya.DPoint(2, 7)
        reds = [pya.QColor(image.pixel(round(at.x * scale), round(image.height() - at.y * scale) + k)).red
                for k in range(-4, 5)]
        self.assertAlmostEqual(min(reds), 255 * (1 - ratsnest.REST[0]), delta=2)

    def test_the_background_is_the_one_on_the_screen(self):
        """"auto" is the color of the desktop. A line for the other one is hard to see."""
        window.resize(1000, 800)
        for name in ("auto", "#ffffff", "#000000", "#30343c"):
            self.view.set_config("background-color", name)
            settle()
            image = self.canvas.grab().toImage()
            seen = pya.QColor(image.pixel(image.width() - 9, 9))
            self.assertEqual("%06x" % dimension.paper(self.view), "%06x" % (seen.rgb & 0xffffff), name)
            self.assertEqual(dimension.light(self.view), seen.lightness() > 128, name)

    def test_change_and_pan(self):
        line = self.line(-8, 0, 8, 0)
        before = sum(self.across(2, 0))
        line.level = ratsnest.ACTIVE
        self.assertGreater(sum(self.across(2, 0)), before)
        self.view.pan_center(pya.DPoint(3, 4))
        self.assertGreater(sum(self.across(2, 0)), before)
        # Far beyond the screen on both sides.
        self.line(-1e6, 5, 1e6, 5)
        self.assertGreater(sum(self.across(2, 5)), 0)

    def test_one_moving_line(self):
        """The moving line leaves no trace. A pan recomputes the stationary line too."""
        fixed = E(-7, -3, 7, -3), ratsnest.REST
        ratsnest.show(self.lines, self.view, [fixed, (E(-7, 0, 7, 0), ratsnest.ACTIVE)])
        self.assertGreater(sum(self.across(2, 0)), 0)
        line = self.lines[0]
        with patch.object(line, "strokes", wraps=line.strokes) as projected:
            ratsnest.show(self.lines, self.view, [fixed, (E(-7, 3, 7, 3), ratsnest.ACTIVE)])
            self.assertEqual(sum(self.across(2, 0)), 0)
            self.assertGreater(sum(self.across(2, 3)), 0)
            self.assertGreater(sum(self.across(2, -3)), 0)
            projected.assert_not_called()
            self.view.pan_center(pya.DPoint(1, 2))
            self.assertGreater(sum(self.across(2, -3)), 0)
            self.assertTrue(projected.called)

    def test_same_place(self):
        """A frame marks a missing via, or a line that is too short at this zoom."""
        for shape in (E(0, 0, 0, 0), pya.DBox(-.01, -.01, .01, .01)):
            line = ratsnest.Line(self.view, shape)
            self.lines.append(line)
            cut = self.across(0, 0)
            self.assertAlmostEqual(sum(cut), 2 * self.width() * 248 * ratsnest.REST[0], delta=3 * self.width())
            self.assertEqual(cut[len(cut) // 2], 0, cut)  # Two sides and nothing in the middle.
            self.assertEqual(sum(self.across(3, 0)), 0)
            line._destroy()
        # A larger one keeps its size.
        line = ratsnest.Line(self.view, pya.DBox(-4, -4, 4, 4))
        self.lines.append(line)
        self.assertGreater(sum(self.across(0, 4)), 0)
        self.assertEqual(sum(self.across(0, 0)), 0)

    def test_tabs(self):
        """A line of a hidden view waits, and never shows in another one."""
        first, own = self.view, window.current_view_index
        window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        settle()
        line = self.line(-8, 0, 8, 0)
        self.assertIsNone(line.sheet)
        other = window.current_view_index
        window.select_view(own)
        settle()
        self.assertIsNotNone(line.sheet)
        self.assertGreater(sum(self.across(2, 0)), 0)
        window.select_view(other)
        settle()
        self.assertTrue(first == line.sheet.view and not line.sheet.isVisible())

    def test_closed_view(self):
        """Closing the view first must not fail when the dock clears its lines."""
        window.create_layout("TR-1um", 1)
        self.view = window.current_view()
        settle()
        line = self.line(-8, 0, 8, 0)
        self.assertIsNotNone(line.sheet)
        window.close_current_view()
        settle()
        line.level = ratsnest.ACTIVE
        dock.clear(self.lines)

    def test_emphasis(self):
        class Fake:
            level = None
            _destroyed = staticmethod(lambda: False)
        lines = {net: Fake() for net in "AB"}
        self.addCleanup(setattr, dock, "flights", dock.flights)
        self.addCleanup(dock.emphasize)
        dock.flights = [(net, None, line) for net, line in lines.items()]
        dock.emphasize({"A"})
        self.assertEqual([lines[n].level for n in "AB"], [ratsnest.LIT, ratsnest.BACK])
        # A move has lines of its own. All others step back.
        dock.emphasize(dim=True)
        self.assertEqual([lines[n].level for n in "AB"], [ratsnest.BACK] * 2)
        dock.emphasize()
        self.assertEqual([lines[n].level for n in "AB"], [ratsnest.REST] * 2)
        # Highlighted nets count like the net in work.
        self.addCleanup(dock.net_focus.nets.clear)
        dock.net_focus.nets[:] = ["B"]
        dock.relight()
        self.assertEqual([lines[n].level for n in "AB"], [ratsnest.BACK, ratsnest.LIT])


suite = unittest.defaultTestLoader.loadTestsFromTestCase(Ratsnest)
result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
sys.stdout.flush()
assert result.wasSuccessful()
