# SPDX-License-Identifier: GPL-3.0-or-later
"""#294 The first wires of a NAND of bare PCells, as the owner draws them.

M7 has 1.4 µm between its terminals, so no wire can end between them. The label
of the body lies there. Clicks are ordinary clicks in the default mode, and the
finished metal is compared by its coordinates.
"""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import sys

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import Drawing, editor, main, panel, placement, qt

SPACE, WIDTH = 1400, 1800


class PlainKeepout(Drawing):
    example = "nand"

    def test_draw(self):
        # The same pixels per µm whatever the dock leaves for the canvas.
        half = self.view.viewport_width() * 120 / 984
        self.zoom(50 - half, -60, 50 + half, 110)
        self.place(M3=(0, 0), M2=(12, 0), M7=(0, 28), M1=(12, 28))
        self.index = self.top.layout().find_layer(*editor.LAYERS["M1"])
        # The clicks that place the devices are rounded to a pixel, and a device takes the line of its neighbors (#373).
        # The owner had 5.4 µm between the metal.
        y, s1 = self.metal()
        unit, = (inst for _, name, inst in placement.entries(self.top, self.ed.project) if name == "M1")
        unit.transform(pya.Trans(y.right + 5400 - s1.left, 0))
        self.ed.refresh()
        self.ready()
        self.y, self.s1 = self.metal()
        self.assertEqual((self.y.width(), self.s1.left - self.y.right), (2600, 5400))
        views = (-20, -18, 40, 52), (-8, 21, 16, 36)
        for view in views:
            self.zoom(*view)
            # Nothing is wired yet. Both drains and sources can still take either net (#420).
            # On the drain of M7 the source is another net. Its border is too close to the center to tell them apart far away.
            near = view[0] == -8
            self.level({5.2: 5200 if near else 4700, 3.5: self.y.right, 2: 2000 if near else 1600})
            self.narrow()
        self.shot("narrow")
        # A piece of a net on each side decides both devices.
        for net, box in (("Y", self.y), ("VDD", self.s1)):
            self.top.shapes(self.index).insert(box.enlarged(-500)).set_property(editor.NET, editor.PREFIX + net)
        self.ed.refresh()
        self.ready()
        for view in views:
            self.zoom(*view)
            self.level({5.2: 5200 if view[0] == -8 else 5600})
            self.narrow()

    def metal(self):
        """The boxes of the drain of M7 and of the source of M1."""
        metal = pya.Region(self.top.begin_shapes_rec(self.index)).merged()
        return [next(p.bbox() for p in metal.each() if p.inside(pya.Point(x, 28000))) for x in (2000, 10000)]

    def draw(self, start, *ends):
        try:
            return self.wire(start, *ends)
        finally:
            for _ in range(2):
                self.key(qt.Key_Escape)
            if self.revision != self.old:
                self.menu("cm_undo")
                self.ready()

    def wire(self, start, *ends):
        """The metal that all clicks and Enter add. Nothing may be red or refused."""
        hooks, before = panel.stock_preview, self.paths()
        self.old = self.revision
        self.tool("path", "M1", WIDTH / 1000)
        self.click(*start)
        for end in ends:
            self.hover(*end)
            self.assertFalse(hooks.faults, (start, end, panel.status.text))
            self.click(*end)
            self.assertFalse(self.ed.guard.vetoed, (start, end, self.ed.rejected))
        self.key(qt.Key_Return)
        self.ready()
        self.assertFalse(self.ed.guard.vetoed, (start, end, self.ed.rejected))
        self.assertNotIn("Rejected", panel.status.text)
        self.assertFalse({v.rule for v in panel.require().issues} & {"SHORT", "M1.S1", "M1.W1"}, (start, end))
        return [p for p in self.paths() if p not in before]

    def paths(self):
        return [s.polygon for s in self.top.shapes(self.index).each() if not s.is_text()]

    def level(self, places):
        """The hand is one pixel off. The wire is straight all the same, also where its end stops at the border.

        At 5.6 µm it can turn, at 4.7 µm is the exact spacing. In the large view 8 pixels reach from 5.2 to 5.6 µm.
        ``places`` has the ends elsewhere. Behind the other terminal of M7 the wire always stops, as one of both is another net.
        """
        for x in (5.8, 5.2, 4.4, 3.5, 2, -1):
            for y in (28.05, 27.95):
                with self.subTest(x=x, y=y):
                    wire, = self.draw((10, 28), (x, y))
                    box = wire.bbox()
                    self.assertTrue(wire.is_box(), str(wire))
                    self.assertEqual((box.bottom, box.top), (27100, 28900))
                    self.assertTrue(abs(box.right - self.s1.center().x) <= 100, str(wire))  # The first click.
                    if x < 5.6:
                        self.assertEqual(self.y.right, 3300)
                        self.assertEqual(box.left, places.get(x, self.y.right + SPACE))

    def narrow(self):
        other = pya.Region(self.y)
        for start in ((0, 28), (-.7, 28), (.7, 28), (-1.2, 28), (-2, 28)):
            for end in ((.95, 28), (1.325, 28), (1.875, 28), (2, 28), (5, 28), (1, 30), (-3, 28), (-1, 31), (0, 33)):
                with self.subTest(start=start, end=end):
                    for wire in self.draw(start, end):
                        self.assertTrue(wire.area(), "An invisible shape")
                        if start[0] < 0:
                            self.assertTrue((pya.Region(wire).sized(SPACE - 1) & other).is_empty(), str(wire))
        with self.subTest("continue"):
            # Zoomed in, no landmark is near (0, 28). The start goes to the closest terminal all the same.
            for start in ((-.7, 28), (0, 28)):
                wire, = self.draw(start, (2, 28), (-2, 34))
                self.assertTrue((pya.Region(wire).sized(SPACE - 1) & other).is_empty(), str(wire))
                self.assertGreaterEqual(wire.bbox().top, 33900)


main(PlainKeepout)
