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
from circuit_drawing import BareNand, app, editor, main, panel, qt

SPACE, WIDTH = 1400, 1800


class PlainKeepout(BareNand):
    def setUp(self):
        self.folder = self.folder / self._testMethodName
        super().setUp()

    def test_findings_after_failed_swap(self):
        """Joining two pieces still leaves Y open. A failed Swap reads it before the dock does."""
        wire = pya.Region([pya.Box(180000, -3000, 186000, 3000), pya.Box(183000, 9000, 197000, 11000)])
        editor.put(self.top, "Y", {"M1": wire})
        index = self.top.layout().layer(*editor.LAYERS["M1"])
        self.top.shapes(index).insert(pya.Box(201000, 1000, 205000, 5000))
        panel.refresh()
        panel.buttons["Place"].click()
        self.addCleanup(panel.placement.dialog.hide)
        panel.show_findings()
        self.addCleanup(panel.findings.dialog.hide)
        self.zoom(176, -17, 218, 17)
        row = next(i for i, v in enumerate(panel.listed) if v.rule == "OPEN" and "Y" in v.nets)
        old = panel.listed[row]
        self.tool("path", "M1", 2)
        self.click(183, 0)
        self.click(183, 10)
        for event in (pya.QEvent.KeyPress, pya.QEvent.KeyRelease):
            app.sendEvent(self.canvas, pya.QKeyEvent(event, int(qt.Key_Return), qt.NoModifier))
        self.assertTrue(self.ed.dirty)
        self.assertFalse(panel.placement.selection())
        panel.placement.swap.click()
        self.assertFalse(self.ed.dirty)
        self.assertIn("UNCONNECTED", {v.rule for v in self.ed.notices})
        current = self.ed.issues + self.ed.notices
        self.assertEqual([(v.rule, v.nets) for v in panel.listed], [(v.rule, v.nets) for v in current])
        self.assertNotEqual(old.box, current[row].box)
        self.assertNotEqual(old.message, current[row].message)
        # No click on Findings is needed. Publish the existing extraction exactly once.
        base = self.ed.base
        panel.tick()
        self.assertEqual(panel.listed, current)
        self.assertEqual(panel.issues.item(row).text, panel.fault_text(current[row]))
        shown = panel.listed
        panel.tick()
        self.assertIs(self.ed.base, base)
        self.assertIs(panel.listed, shown)

    def test_draw(self):
        self.place_devices()
        self.index = self.top.layout().find_layer(*editor.LAYERS["M1"])
        # The owner had 5.4 µm between the metal.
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
