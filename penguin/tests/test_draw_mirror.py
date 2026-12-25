# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the current mirror from the schematic. Ground is a rail below."""
# penguin: default mode
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import Drawing, main


class Mirror(Drawing):
    example = "mirror"

    def test_draw(self):
        self.zoom(-50, -30, 100, 60)
        self.shot("start")
        # The gates face each other.
        self.place(M1=(20, 0, "F"), M2=(62, 0))
        self.zoom(-42, -18, 80, 34)
        self.shot("placed")
        at = self.at
        ref, gates = at("M1.D"), (at("M1.G"), at("M2.G"))
        self.assertLess(gates[0].x, gates[1].x)
        self.assertGreater(gates[0].x, ref.x)
        # The reference drain ties both gates. Diode connection.
        self.path(ref, (ref.x, gates[0].y), gates[1])
        self.path(at("port.REF"), (ref.x, at("port.REF").y), (ref.x, gates[0].y),
                  refuse=[(1, at("port.OUT").x, at("port.OUT").y, "OUT, REF")])
        # The output leaves above, as one polygon.
        out, port = at("M2.D"), at("port.OUT")
        self.polygon((out.x - 1, out.y), (out.x - 1, 25), (port.x + 1.5, 25), (port.x + 1.5, port.y),
                     (port.x - 1.5, port.y), (port.x - 1.5, 28), (out.x + 1, 28), (out.x + 1, out.y))
        self.history(3)
        self.shot("wired")
        # One rail below for both fingers and the substrate contacts.
        ground = at("port.GND")
        *others, last = sorted((at(d + pin) for d in ("M1", "M2") for pin in (".BG", ".S", ".S[1]")), key=lambda p: p.x)
        self.path(ground, (ground.x, -10), (last.x, -10), last)
        for p in others:
            self.path(p, (p.x, -10))
        self.history(6)
        self.finish()


main(Mirror)
