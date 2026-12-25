# SPDX-License-Identifier: GPL-3.0-or-later
"""#420 Two parallel NMOS that share their diffusion as they come out of the library, wired from either side."""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from circuit_drawing import Drawing, D, examples, main, panel, schematic

BOTH = {"Y", "GND"}
OPEN, DRAIN, SOURCE = [BOTH] * 3, [{"GND"}, {"Y"}, {"GND"}], [{"Y"}, {"GND"}, {"Y"}]


class Pulldown(Drawing):
    example = "pulldown"

    def source(self):
        sheet = examples._Sheet(dict.fromkeys(("A", "B", "Y", "GND"), "iopin"))
        sheet.nmos(0, 0, "M1", "Y", "A", "GND")
        sheet.nmos(260, 0, "M2", "Y", "B", "GND")
        folder = self.folder / "schematic"
        folder.mkdir()
        return sheet.write(folder / "Pulldown.sch")

    def ends(self):
        """What the left, the common and the right terminal can be."""
        ed = panel.require()
        self.assertNotIn("SHORT", {v.rule for v in ed.issues})
        return [set(ed.base.choices("M1", D(x, 0).to_itype(ed.dbu))) for x in (-2, 2, 6)]

    def guide(self, x, y):
        """The nets of the wire in progress with its end here, and where its line goes."""
        self.hover(x, y)
        net = panel.stock_preview.guides_net
        line, = net.line
        return set(net.seen.names or {net.name}), line.shape

    def test_draw(self):
        self.zoom(-70, -60, 170, 110)
        self.place(M1=(30, 30), M2=(34, 30))
        units = [i.trans for i in schematic._instances(self.ed.top, self.ed.project).values()]
        # Neither is turned, and both terminals lie exactly on each other.
        self.assertEqual({t.rot for t in units}, {0})
        shift = units[1].disp - units[0].disp
        self.assertEqual((abs(shift.x), shift.y), (4000, 0))
        origin = min(units, key=lambda t: t.disp.x).disp
        with self.ed.change("to the origin"):
            for inst in schematic._instances(self.ed.top, self.ed.project).values():
                inst.transform(type(inst.trans)(-origin.x, -origin.y))
        self.ready()
        for name, x, y in (("A", -10, 9), ("B", 14, 9), ("Y", 2, 19), ("GND", 2, -16)):
            self.move_port(name, x, y)
        self.zoom(-20, -22, 40, 28)
        for x, side in ((0, -1), (4, 1)):
            self.box((x - .5, 2), (x + .5, 10.3), layer="GC")
            self.box((min(x - side * .5, x + side * 1.7), 7.7), (max(x - side * .5, x + side * 1.7), 10.3), layer="GC")
            self.instance("cont_g", x + side * 1.7, 9)
        self.instance("cont_p", 2, -10)
        self.path((2, -10), (2, -16), width=1.8)
        self.path((-10, 9), (-1.7, 9), width=1.8)
        self.path((14, 9), (5.7, 9), width=1.8)
        self.assertEqual(self.ends(), OPEN)
        self.shot("open")

        # The first wire at the common terminal can go to either pad.
        self.tool("path", "M1", 1.8)
        self.click(2, 0)
        self.assertEqual(self.guide(2, 6)[0], BOTH)
        self.view.cancel()
        self.path((2, 0), (2, -10), width=1.8)
        self.assertEqual(self.ends(), SOURCE)
        self.menu("cm_undo")
        self.ready()
        self.assertEqual(self.ends(), OPEN)
        self.path((2, 0), (2, 19), width=1.8)
        self.assertEqual(self.ends(), DRAIN)
        self.shot("first")
        self.history(1)
        self.assertEqual(self.ends(), DRAIN)

        # Without the wire everything is as before, however it goes and comes back.
        self.erase((2, 14))
        self.assertEqual(self.ends(), OPEN)
        self.menu("cm_undo")
        self.ready()
        self.assertEqual(self.ends(), DRAIN)
        self.assertEqual(len(self.pick(2, 14)), 1)
        self.menu("cm_cut")
        self.ready()
        self.assertEqual(self.ends(), OPEN)
        self.menu("cm_paste")
        self.click(2, 14)
        self.ready()
        self.assertEqual(self.ends(), DRAIN)
        self.view.cancel()
        self.zoom(-20, -22, 40, 28)  # Paste has moved the view.

        # The other ends follow at once. A wire to Y is now a short, one to GND is what is left.
        self.tool("path", "M1", 1.8)
        self.click(-2, 0)
        names, line = self.guide(-2, -5)
        self.assertEqual(names, {"GND"})
        self.assertLess(line.p2.y, -3)
        self.view.cancel()
        self.path((-2, 0), (-2, -10), (2, -10), width=1.8, refuse=[(1, 1, 6, "GND, Y")])
        self.path((6, 0), (6, -10), (2, -10), width=1.8)
        self.assertEqual(self.ends(), DRAIN)
        self.shot("wired")
        self.history(2)
        self.finish()


main(Pulldown)
