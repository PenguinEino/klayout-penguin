# SPDX-License-Identifier: GPL-3.0-or-later
"""A wire that starts right beside the lower edge of a drain, as in the film of the README."""
# penguin: default mode
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya

sys.path[:0] = [str(Path(__file__).resolve().parent)]
import plain_circuits as plain
import test_device_rate as rate
import test_stock_gui as gui
from penguin import editor
from test_device_rate import D, layer, panel, window
from test_gate_trim import official

hooks = panel.stock_preview


class PathFromTerminal(rate.DeviceRate):
    def begin(self):
        self.open(self.folder / "sch" / "INV_X1.sch")
        plain.place(self.top, self.project)
        with patch.dict(plain.WIRES, {self.project["cell"]: {}}):
            plain.finish(self.top, self.project)
        for q in ([(-10, 9), (-1.7, 9)], [(-10, 9), (-10, 15.5), (30, 15.5)]):
            layer(self.top, "M1").insert(pya.DPath([pya.DPoint(*z) for z in q], 1.8, .9, .9))
        self.attach()
        main = pya.Dispatcher.instance()
        main.set_config("edit-connect-angle-mode", "any")
        main.set_config("edit-path-width", "2")
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS["M1"]:
            node.next()
        self.view.current_layer = node
        self.view.switch_mode("path")
        main.set_config("edit-path-width", "2")
        self.view.zoom_box(D(-4, 6.6, 28, 26.6))
        gui.settle()

    def hover(self, x, y):
        self.send(pya.QEvent.MouseMove, x, y)
        gui.settle()

    def metal(self):
        return sorted(str(s) for s in layer(self.top, "M1").each())

    def vias(self):
        return [str(i.dtrans.disp) for i in self.top.each_inst() if "via" in i.cell.name.lower()]

    def refused(self, x, y):
        """The click changes nothing and names the rule."""
        before, vias = self.metal(), self.vias()
        self.click(x, y)
        self.assertIn("M1.W1", panel.status.text)
        self.assertEqual((self.metal(), self.vias()), (before, vias))

    def test_says_why_it_does_not_leave(self):
        self.begin()
        self.click(2, 23.5)
        for x in (4, 7, 10):
            self.hover(x, 23.5)
        self.refused(10, 23.5)
        # The refused place is no corner. The slope to here has the same neck, and the click does not go elsewhere.
        self.hover(10, 20)
        self.refused(10, 20)
        # Straight down is legal, and from there to the right as well.
        self.hover(2, 20)
        self.assertEqual(str(hooks.steer.end()), "2,20")
        self.click(2, 20)
        self.hover(10, 20)
        self.assertEqual(str(hooks.steer.end()), "10,20")
        window.menu().action("@secrets.via").trigger()
        gui.settle()
        self.hover(10, 20)
        before = len(self.vias())
        self.click(10, 20)
        self.assertEqual(len(self.vias()), before + 1)
        self.assertIn("10,20", self.vias())

    def test_right_angle(self):
        """With right angles there is a legal way to the same place, and the wire takes it."""
        self.begin()
        pya.Dispatcher.instance().set_config("edit-connect-angle-mode", "ortho")
        self.click(2, 23.5)
        self.hover(10, 23.5)
        self.assertEqual(str(hooks.steer.end()), "10,23.5")

    def test_via_stays_at_the_click(self):
        """The neck is at the start. No place on the wire helps, so the via does not go back to the terminal."""
        self.begin()
        self.click(2, 23.5)
        self.hover(10, 23.5)
        window.menu().action("@secrets.via").trigger()
        gui.settle()
        self.hover(10, 23.5)
        self.refused(10, 23.5)

    def test_official_rule(self):
        """The deck agrees with both, each wire alone in the drawing."""
        self.begin()
        self.view.cancel()
        found = {}
        for name, points in (("none", ()), ("right", ((2, 23.7), (10, 23.7))), ("slope", ((2, 23.7), (5.7, 20), (10, 20))),
                             ("jog", ((2, 23.7), (2, 23.5), (10, 23.5))),
                             ("down", ((2, 23.7), (2, 20), (10, 20))), ("film", ((2, 25), (2, 20.6), (10, 20.6)))):
            shape = points and layer(self.top, "M1").insert(pya.DPath([pya.DPoint(*p) for p in points], 2))
            with tempfile.TemporaryDirectory() as folder:
                found[name] = dict(official(self.top, Path(folder)))
            if shape:
                shape.delete()
        print("Official", found, flush=True)
        for name in ("right", "slope"):
            self.assertGreater(found[name].get("M1.W1", 0), found["none"].get("M1.W1", 0), name)
        for name in ("jog", "down", "film"):
            self.assertEqual(found[name], found["none"], name)


if __name__ == "__main__":
    # The tests of the class with the helpers run in their own suite.
    names = [n for n in vars(PathFromTerminal) if n.startswith("test_")]
    if not unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(map(PathFromTerminal, names))).wasSuccessful():
        raise RuntimeError("Path from a terminal failed")
