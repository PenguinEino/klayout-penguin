# SPDX-License-Identifier: GPL-3.0-or-later
"""Where a Move of a wire snaps in a wired NAND2, as one draws it: the wires carry no net property.

A wire that leaves its terminal, the pad of a port and a gate strap have the same borders as any
other metal. The number at a mark is the distance that is there.
"""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import sys
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import plain_circuits as plain
import test_device_rate as rate
from penguin import editor, landmarks, snap_marks, stock_preview, ui, verify

window, panel, hooks, gui = rate.window, ui.panel, stock_preview.hooks, rate.gui
D, V = pya.DPoint, pya.DVector


class MoveWires(unittest.TestCase):
    setUpClass = classmethod(rate.DeviceRate.setUpClass.__func__)
    open, close, attach = rate.DeviceRate.open, rate.DeviceRate.close, rate.DeviceRate.attach
    send, click = rate.DeviceRate.send, rate.DeviceRate.click

    def setUp(self):
        self.open(self.nand_sheet)
        plain.arrange(self.top, self.project)
        plain.finish(self.top, self.project)
        self.attach()
        self.assertEqual(self.ed.issues, [])

    def grab(self, x, y, width=30, cost=None):
        """Select with a click, then Move with another one. ``cost`` is the time of the last check, in seconds."""
        self.view.cancel()
        self.view.zoom_box(pya.DBox(x - width / 2, y - width / 3, x + width / 2, y + width / 3))
        gui.settle()
        self.px = landmarks.pixel_size(self.ed)
        self.view.switch_mode("select")
        self.click(x, y)
        self.view.switch_mode("move")
        self.click(x, y)
        self.at, self.cost = D(x, y), cost

    def go(self, x, y, dx=0, dy=0):
        """To this displacement in µm and so many pixels. Returns the box of the shape on display."""
        if self.cost is not None and hooks.move:
            hooks.move.cost = self.cost
        self.send(pya.QEvent.MouseMove, self.at.x + x + dx * self.px, self.at.y + y + dy * self.px)
        (_, now), = hooks.move.final[2].items()
        return now.bbox().to_dtype(self.layout.dbu)

    def gaps(self):
        return [m for m in hooks.guides if type(m) is snap_marks.Gap and not m._destroyed()]

    def others(self, layer, shape):
        """The metal of a layer without this one shape, as it is in the layout."""
        found = pya.Region()
        it = self.top.begin_shapes_rec(self.layout.find_layer(*editor.LAYERS[layer]))
        while not it.at_end():
            if not it.shape().is_text() and it.shape().bbox() != shape:
                found.insert(it.itrans() * it.shape().polygon)
            it.next()
        return found.merged()

    def border(self, layer, shape, way, where, limit):
        """From both sides of a border: some pixels away it snaps there, and the mark tells the true distance.

        ``way`` leads to the other metal, ``where`` is the displacement that leaves exactly ``limit``.
        """
        rest = self.others(layer, shape.to_itype(self.layout.dbu))
        for off in (-3, 6, 0):
            with self.subTest(layer=layer, shape=str(shape), off=off, cost=self.cost):
                self.go(where.x - way.x * 3, where.y - way.y * 3)
                got = self.go(where.x, where.y, way.x * off, way.y * off)
                self.assertLess((got.p1 - shape.p1 - where).length(), 1e-6, panel.status.text)
                mark, = self.gaps()
                self.assertEqual(float(mark.value), limit)
                self.assertAlmostEqual(mark.a.distance(mark.b), limit)
                near = pya.Region(got.to_itype(self.layout.dbu)).separation_check(rest, 3000, metrics=pya.Region.Projection)
                self.assertAlmostEqual(min(pair.distance() for pair in near.each()) * self.layout.dbu, limit)

    def test_wire_that_leaves_its_terminal(self):
        """The wire of input B, off its pad and its gate. It then is metal without a net."""
        wire = pya.DBox(4.1, 8.1, 11.2, 9.9)
        for cost in (0, 1):
            self.grab(8, 9, cost=cost)
            # Beside the output wire at 13.1, between the pads of the inputs and the drains.
            self.border("M1", wire, V(1, 0), V(13.1 - 1.4 - 11.2, 4.1), 1.4)
            self.view.cancel()

    def test_wire_without_a_net(self):
        """It stays plain metal after the click. The next Move has the same borders."""
        self.grab(8, 9)
        placed = self.go(-.5, 4)
        self.click(self.at.x - .5, self.at.y + 4)
        gui.settle()
        self.assertIn(placed.to_itype(self.layout.dbu), self.boxes("M1"))
        self.grab(placed.center().x, placed.center().y)
        self.border("M1", placed, V(1, 0), V(13.1 - 1.4 - placed.right, 14 - placed.center().y), 1.4)

    def test_pad(self):
        """The pad of a port with its label."""
        pad = pya.DBox(18.5, 7.5, 21.5, 10.5)
        self.grab(21, 10)
        self.border("M1", pad, V(-1, 0), V(14.9 + 1.4 - 18.5, 5), 1.4)
        before = verify.revision(self.top)
        self.click(self.at.x + 14.9 + 1.4 - 18.5 + 5 * self.px, self.at.y + 5)
        gui.settle()
        self.assertIn(pad.moved(-2.2, 5).to_itype(self.layout.dbu), self.boxes("M1"))
        name, = [s for s in self.top.shapes(self.layout.find_layer(*editor.LABELS["M1"])).each() if s.text_string == "Y"]
        self.assertTrue(pad.moved(-2.2, 5).contains(D() + name.dtext.trans.disp))
        window.cm_undo()
        gui.settle()
        self.assertEqual(verify.revision(self.top), before)

    def boxes(self, layer):
        return [s.bbox() for s in self.top.shapes(self.layout.find_layer(*editor.LAYERS[layer])).each() if not s.is_text()]

    def test_metal_under_the_old_place(self):
        """The strap between two gates lay on both. What it leaves is the whole gate, not the part beside its old place."""
        strap = pya.DBox(11.5, 2, 12.5, 22)
        self.grab(12, 15, cost=1)
        self.border("GC", strap, V(0, 1), V(0, 21.7 - 1.2 - 22), 1.2)

    def test_slanted_end(self):
        """Partial takes the end of a Path anywhere. A corner beside the grid does not end the check of the edit."""
        self.view.zoom_box(pya.DBox(-10, -8, 14, 8))
        gui.settle()
        self.view.switch_mode("partial")
        self.click(2, 0)
        for x, y in ((1, 1.5), (.6, 2.2), (.5, 2.7), (.45, 2.7), (-1, 2.7), (3, 3)):
            self.send(pya.QEvent.MouseMove, x, y)
            self.assertIsNotNone(hooks.move, panel.status.text)
            self.assertNotIn("unavailable", panel.status.text)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MoveWires)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Moves of wires failed")
