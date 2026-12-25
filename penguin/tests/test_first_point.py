# SPDX-License-Identifier: GPL-3.0-or-later
"""#456 The first point goes to the closer one of metal and its border, and anywhere in a narrow wire to its center.

Beside a real device other landmarks pull as well. They must not hide the metal under the hand.
Real mouse events (synthetic Qt events, offscreen).
"""
# penguin: default mode
from pathlib import Path
import sys
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import test_path_keepout as base
from test_path_keepout import B, P, R, editor, gui, hooks, panel, qt
from penguin import landmarks, schematic

DEVICE = {"model": "NMOS", "w": 3.4, "l": 1.0, "nf": 1}


class Spy(pya.EditorHooks):
    """What the canvas shows."""
    first = None

    def create_shape(self, shape, trans):
        points = shape.path.each_point() if shape.is_path() else [shape.box.p1] if shape.is_box() else shape.polygon.each_point_hull()
        self.first = next(iter(points)).dup()


spy = Spy()
spy.register("penguin.test.first-point")


class FirstPoint(base.PathKeepout):
    def device(self, layer, *shapes, view=pya.DBox(-20, -20, 25, 25)):
        """A bare NMOS and shapes on one layer."""
        self.start("M1", [], view=view)
        self.top.clear()
        self.layer, self.index = layer, self.top.layout().layer(*editor.LAYERS[layer])
        layout = self.top.layout()
        cell = schematic.process.plain_cell(layout, schematic._library(), DEVICE)
        inst = self.top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans()))
        center = R(self.top.begin_shapes_rec(layout.layer(*editor.LAYERS["AN"]))).bbox().center()
        inst.transform(pya.Trans(P(10000, 4000) - center))
        for shape in shapes:
            self.top.shapes(self.index).insert(shape)
        self.view.set_config("edit-path-width", str(self.ed.base.rules[layer].width / 1000))
        self.ed.refresh()
        self.view.add_missing_layers()
        self.view.max_hier()
        node = self.view.begin_layers()
        while node.current().layer_index() != self.index:
            node.next()
        self.view.current_layer = node
        gui.settle()
        self.old = self.shapes()
        self.px = landmarks.pixel_size(self.ed)

    def metal(self, name):
        return R(self.top.begin_shapes_rec(self.top.layout().layer(*editor.LAYERS[name]))).merged()

    def firsts(self, tool, places):
        """Where a click at each place puts the first point, and what is shown before it."""
        self.mode(tool)
        panel.tick()
        seen = []
        for x, y in places:  # All of them first. Esc after a click also ends the tool.
            self.mouse(x, y + 3, click=False)
            self.mouse(x, y, click=False)
            panel.tracking.check()  # The timer of the dock takes away what is no longer there.
            seen.append((panel.status.text, len(hooks.guides)))
        for (x, y), (text, marks) in zip(places, seen):
            self.mode(tool)
            self.mouse(x, y)
            yield x, y, spy.first, text, marks
            self.key(qt.Key_Escape)

    def test_beside_a_device(self):
        """0 to 8 pixels off every side of a gate and of a terminal."""
        for layer in ("GC", "M1"):
            self.device(layer)
            space, metal = self.ed.base.rules[layer].space, [p.dup() for p in self.metal(layer).each()]
            for box in [p.bbox() for p in metal]:
                y = box.top / 1000 - .3
                places = [(x + way * n * self.px, y) for x, way in ((box.left / 1000, -1), (box.right / 1000, 1))
                          for n in (1, 3, 5, 8)]
                for tool in ("path", "box", "polygon"):
                    for x, y, point, text, marks in self.firsts(tool, places):
                        with self.subTest(layer=layer, tool=tool, x=x, y=y):
                            self.assertTrue(any(p.inside(point) for p in metal), (str(point), text))
                            self.assertLess(point.distance(P(round(x * 1000), round(y * 1000))), space / 2, text)
                            self.assertTrue(marks, text)  # Nothing moves without a mark.
            self.doCleanups()

    def test_the_border_is_closer(self):
        """In the outer half of the spacing the drawing starts at the border, as before."""
        self.device("M1")
        right = max(p.bbox().right for p in self.metal("M1").each()) / 1000
        for tool in ("box", "polygon"):
            for x, y, point, text, marks in self.firsts(tool, [(right + off, 4) for off in (.3, .6, .85, 1.2)]):
                with self.subTest(tool=tool, x=x):
                    self.assertAlmostEqual(point.x / 1000, right if x < right + .7 else right + 1.4, 6, text)
                    self.assertTrue(marks, text)

    def test_center_of_a_gate_below_a_bar(self):
        """The bar ends flush with the gate. Its edge must not hold a wire that comes from the right."""
        self.device("GC")
        gate = self.metal("GC").bbox().dup()
        bar = B(gate.left - 9000, gate.top + 1500, gate.right, gate.top + 4500)
        self.doCleanups()
        self.device("GC", bar, view=pya.DBox(-5, -10, 25, 20))
        x, y = gate.center().x / 1000, gate.top / 1000 - .8
        for far in (.45, .3, .17, 0, -.3):
            with self.subTest(far=far):
                self.mode("path")
                for step in range(20, -1, -1):  # The hand slows down on its way.
                    self.mouse(x + far + step * self.px, y, click=False)
                self.mouse(x + far, y)
                self.assertEqual(spy.first.x, gate.center().x)
                self.key(qt.Key_Escape)


if __name__ == "__main__":
    suite = unittest.TestSuite(FirstPoint(n) for n in vars(FirstPoint) if n.startswith("test_"))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("First point checks failed")
