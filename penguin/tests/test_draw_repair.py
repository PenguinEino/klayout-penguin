# SPDX-License-Identifier: GPL-3.0-or-later
"""Rework a finished inverter: drop a device anywhere, erase wires, draw them again."""
# penguin: default mode
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import Drawing, main, panel


class Repair(Drawing):
    example = "inv"

    def rules(self):
        return {v.rule for v in panel.require().issues}

    def test_draw(self):
        self.assertEqual(panel.mode.currentText, "While drawing")
        self.zoom(-45, -20, 65, 65)
        self.place(M2=(20, 0), M7=(20, 34))
        self.zoom(-40, -15, 55, 60)
        self.move_port("Y", 35, 17)
        at = self.at
        self.path(at("M2.G"), at("M7.G"))
        self.path(at("port.A"), (at("M2.G").x, at("port.A").y))
        n, y = at("M2.D"), at("port.Y").y
        self.path(n, at("M7.D"))
        self.path(at("port.Y"), (n.x, y))
        self.path(at("port.GND"), at("M2.S"))
        self.path(at("port.VDD"), (at("port.VDD").x, at("M7.S").y), at("M7.S"))
        self.assertFalse(panel.require().issues)
        # A click takes the whole device. It may land on the other one.
        p = self.body("M7")
        self.assertEqual(self.pick(p.x, p.y), ["cell"])
        self.move_device("M7", 3.3, -21.4)
        self.assertIn("SHORT", self.rules())
        self.history(1)
        self.assertIn("SHORT", self.rules())
        # Away again. The old wires stay behind, still shorted.
        self.move_device("M7", 4.6, 24.7)
        self.assertIn("SHORT", self.rules())
        self.assertEqual(self.open_nets(), ["A", "VDD", "Y"])
        # Click each old wire and delete it. That clears the marks one by one.
        # Not at y = 20, where the wire of the port ends on the center of this one.
        self.erase((at("M2.G").x, 14), (n.x, 22))
        self.assertNotIn("SHORT", self.rules())
        self.erase((at("port.VDD").x + 6, 34))
        self.assertEqual(self.rules(), {"OPEN"})
        self.history(3)
        self.shot("erased")
        # Draw them again around the new place.
        gate, drain, source = at("M7.G"), at("M7.D"), at("M7.S")
        self.path(at("M2.G"), (at("M2.G").x, gate.y), gate)
        self.path(n, (n.x, y))
        self.path(drain, (drain.x, y), refuse=[(1, drain.x - 5, drain.y, "Short: ")])
        port = at("port.VDD")
        self.path(source, (0, source.y), (0, port.y), port)
        self.shot("redrawn")
        self.finish()


main(Repair)
