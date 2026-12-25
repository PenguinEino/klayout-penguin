# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the differential pair from the schematic: ports moved, symmetric wires."""
# penguin: default mode
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import LAYER_DOWN, LAYER_UP, Drawing, main


class Differential(Drawing):
    example = "differential"

    def test_draw(self):
        self.zoom(-70, -60, 160, 110)
        self.shot("start")
        # The pair is mirrored with the sources inside, the tail device below.
        self.place(M1=(20, 30, "F"), M2=(62, 30), M3=(42, 0))
        self.zoom(-62, -25, 100, 70)
        at = self.at
        for name, x, y in (("INP", 27, 52), ("INN", 55, 52), ("OUTP", 0, 30), ("OUTN", 82, 30),
                           ("BIAS", 10, 7.4), ("GND", 10, -10)):
            self.move_port(name, x, y)
        self.zoom(-12, -18, 94, 60)
        self.shot("placed")
        # The tail connects both sources with the current source.
        left, right, drain = at("M1.S"), at("M2.S"), at("M3.D")
        # The wire may bend around both body contacts, but it cannot end on one of them.
        self.path(left, (left.x, 21), (right.x, 21), right,
                  refuse=[(2, at("M1.BG").x, at("M1.BG").y, "GND, TAIL", at("M1.BG"))])
        self.path(drain, (drain.x, 21))
        for side, dev in (("P", "M1"), ("N", "M2")):
            port, gate = at("port.IN" + side), at(dev + ".G")
            self.path(port, (port.x, gate.y))
            port = at("port.OUT" + side)
            self.path(port, (at(dev + ".D").x, port.y))
        self.path(at("port.BIAS"), (at("M3.G").x, at("port.BIAS").y))
        self.history(4)
        # The body contacts reach ground on M2, over the tail.
        a, b, low = at("M1.BG"), at("M2.BG"), at("M3.BG")
        self.path(a, (b.x, a.y))
        self.path(b, (b.x, 26), LAYER_UP, (b.x, -10), LAYER_DOWN, (low.x, -10), low)
        self.path(at("port.GND"), (low.x, -10))
        source = at("M3.S")
        self.path(source, (source.x, -10))
        self.shot("wired")
        self.finish()


main(Differential)
