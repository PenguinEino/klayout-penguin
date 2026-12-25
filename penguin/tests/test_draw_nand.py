# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the two-input NAND from the schematic, with vias where nets cross."""
# penguin: default mode
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import LAYER_DOWN, LAYER_UP, Drawing, main


class Nand(Drawing):
    example = "nand"

    def test_draw(self):
        self.wires()
        self.finish()

    def devices(self):
        self.zoom(-50, -40, 130, 100)
        self.shot("start")
        # One column for each input.
        self.place(M3=(20, 0), M2=(62, 0), M7=(20, 34), M1=(62, 34))
        self.zoom(-42, -20, 95, 62)
        self.shot("placed")

    def wires(self):
        self.devices()
        at = self.at
        for low, high in (("M3.G", "M7.G"), ("M2.G", "M1.G")):
            self.path(at(low), at(high))
        self.path(at("port.A"), (at("port.A").x, at("M7.G").y), at("M7.G"))
        # B passes below the input column on M2.
        b, gate = at("port.B"), at("M2.G")
        self.path(b, (b.x, 10.5), LAYER_UP, (gate.x, 10.5), LAYER_DOWN, (gate.x, 14))
        self.history(4)
        # Ground first, then the inner net crosses it on M2.
        self.path(at("port.GND"), at("M3.S"))
        left, right = at("M3.BG"), at("M2.BG")
        self.path(left, (left.x, -10), (right.x, -10), right)
        a, b = at("M3.D"), at("M2.S")
        self.path(a, (a.x, -5), LAYER_UP, (b.x, -5), LAYER_DOWN, b,
                  refuse=[(5, right.x, -5, "GND")])
        self.shot("vias")
        # The supply: well contacts and both sources.
        v, left, right = at("port.VDD"), at("M7.BG"), at("M1.BG")
        self.path(v, (v.x, 44), (at("M1.S").x, 44), at("M1.S"))
        for name in ("M7.BG", "M7.S", "M1.BG"):
            self.path(at(name), (at(name).x, 44))
        # The output runs over input B on M2. It comes back down on the column.
        n, p, q = at("M2.D"), at("M1.D"), at("M7.D")
        self.path(n, p)
        self.path(at("port.Y"), (n.x, at("port.Y").y))
        self.path(q, (q.x, 16.5), LAYER_UP, (n.x, 16.5), LAYER_DOWN, (n.x, 19))
        self.history(3)


if __name__ == "__main__":
    main(Nand)
