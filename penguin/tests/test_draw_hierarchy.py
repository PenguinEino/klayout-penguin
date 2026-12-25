# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the inverter chain: the child once, then the parent around both uses."""
# penguin: default mode
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import LAYER_DOWN, LAYER_UP, Drawing, main, panel


class Hierarchy(Drawing):
    example = "hierarchy"

    def edit(self, cell):
        panel.scope.currentText = cell
        panel.buttons["Edit cell"].click()
        self.pause()
        self.assertEqual(self.top.name, cell)

    def test_draw(self):
        # Blocks first. The second one is turned upright.
        self.zoom(-80, -70, 190, 130)
        self.shot("start")
        self.place(x1=(42, 0), x2=(112, 0, "R", "R"))
        # The child, seen in its own cell.
        self.edit("INV_X1")
        self.zoom(-34, -14, 34, 58)
        at = self.at
        self.path(at("M2.G"), at("M7.G"))
        self.path(at("port.A"), (at("M2.G").x, at("port.A").y))
        n, p = at("M2.D"), at("M7.D")
        self.path(n, p)
        self.path(at("port.Y"), (n.x, at("port.Y").y),
                  refuse=[(1, at("M2.G").x, at("port.Y").y, "A, Y")])
        self.path(at("port.GND"), at("M2.S"))
        self.path(at("port.VDD"), at("M7.S"))
        self.history(2)
        self.shot("child")
        # The parent.
        self.edit(self.ed.top.name)
        self.zoom(-50, -35, 150, 85)
        for name, x, y in (("Y", 140, 20), ("VDD", 0, 62), ("GND", 0, -10)):
            self.move_port(name, x, y)
        self.shot("placed")
        self.path(at("x1/port.Y"), at("x2/port.A"))
        self.path(at("port.A"), at("x1/port.A"))
        self.path(at("port.Y"), at("x2/port.Y"))
        g1, g2 = at("x1/port.GND"), at("x2/port.GND")
        self.path(at("port.GND"), (g2.x, -10), g2,
                  refuse=[(2, g2.x, at("x2/port.A").y, "GND, MID")])
        self.path(g1, (g1.x, -10))
        # The supply runs on M2 above the wells.
        port, v1, v2 = at("port.VDD"), at("x1/port.VDD"), at("x2/port.VDD")
        self.path(port, (port.x + 6, port.y), LAYER_UP, (v2.x, port.y), LAYER_DOWN, v2)
        self.path(v1, (v1.x, port.y))
        self.instance("via_1", v1.x, port.y)
        self.history(4)
        self.shot("wired")
        self.finish()


main(Hierarchy)
