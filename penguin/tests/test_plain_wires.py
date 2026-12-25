# SPDX-License-Identifier: GPL-3.0-or-later
"""Wires on a bare PMOS that has no well yet."""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import Drawing, main, panel


class PlainWires(Drawing):
    example = "inv"

    def rules(self):
        return {v.rule for v in panel.require().issues}

    def test_wire_before_the_well(self):
        """The preview reads only the moved net. It has to see the same device as the full check."""
        self.zoom(-70, -60, 170, 110)
        # M2 waits at (0, 0). A click there would move nothing.
        self.place(M2=(-0.5, 0), M7=(0, 28))
        self.zoom(-30, -20, 60, 60)
        s, d = self.at("M7.S"), self.at("M7.D")
        self.path((s.x, s.y), (s.x, 50), width=1.8)
        self.path((d.x, d.y), (d.x, 45), (20, 45), width=1.8)
        self.tool("partial")
        before = self.revision
        self.click(12, 45)
        for y in (46, 47, 48):
            self.hover(12, y)
            self.pause(.3)
            self.assertNotRegex(panel.status.text, "短絡|Short|SHORT")
        self.click(12, 48)
        self.committed(before)
        self.assertNotIn("SHORT", self.rules())


main(PlainWires)
