# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the inverter from the schematic with the stock tools and sign it off."""
# penguin: default mode
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import LAYER_UP, Drawing, app, main, panel


class Inverter(Drawing):
    example = "inv"

    def test_draw(self):
        self.zoom(-45, -20, 65, 65)
        self.shot("start")
        self.place(M2=(20, 0), M7=(20, 34))
        self.zoom(-40, -15, 55, 55)
        self.move_port("Y", 35, 17)
        self.shot("placed")
        at = self.at
        # Input: both gates, then the port.
        self.path(at("M2.G"), at("M7.G"))
        self.path(at("port.A"), (at("M2.G").x, at("port.A").y))
        # Output. The first try runs into the input.
        n, p = at("M2.D"), at("M7.D")
        self.path(n, (n.x, 15), p, refuse=[(2, at("M2.G").x, 15, "A, Y")])
        self.box((n.x - 1, 16), (at("port.Y").x + 1, 18))
        # Widen it with Partial. An edit into the input passes with a mark. Undo clears it.
        y = at("port.Y").y
        self.partial((33, y - 1.5), (33, y - 3))
        self.partial((n.x - 1, y - 1), (at("M2.G").x + 0.5, y - 1))
        self.assertIn("SHORT", {v.rule for v in panel.require().issues})
        self.shot("shorted")
        self.menu("cm_undo")
        self.ready()
        self.assertNotIn("SHORT", {v.rule for v in panel.require().issues})
        self.partial((n.x - 1, y - 1), (n.x - 1.5, y - 1))
        self.history(5)
        # Rails through the body contact to the source.
        self.path(at("port.GND"), at("M2.S"))
        self.path(at("port.VDD"), (at("port.VDD").x, at("M7.S").y), at("M7.S"))
        self.shot("wired")
        self.finish()
        # Work goes on in the file that was read again, also to the next layer.
        self.ed = panel.require()
        self.view = self.ed.view
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.zoom(-30, -15, 65, 55)
        y, before = self.at("port.Y"), len(list(self.ed.top.each_inst()))
        self.path(y, (y.x + 8, y.y), LAYER_UP, (y.x + 8, y.y + 12))
        self.assertEqual(len(list(self.ed.top.each_inst())), before + 1)
        self.shot("continued")


main(Inverter)
