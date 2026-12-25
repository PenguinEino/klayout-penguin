# SPDX-License-Identifier: GPL-3.0-or-later
"""Wire a transistor drawn by hand beside a schematic, in any order.

Its terminals have no net, so they behave like plain metal. The terminals of
the schematic's own devices, and of cells that nothing is bound to, do not.
"""
from itertools import permutations
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shards
import test_device_drawing as drawing
from test_click_veto import gui, panel
from penguin import editor, schematic, stock_preview
import channels
from penguin.physical import LAYERS, Physical

B, P, R = pya.Box, pya.Point, pya.Region
X = -200000


def at(*box):
    return B(*box).moved(X, 0)


GATE = pya.Polygon([P(X + x, y) for x, y in (
    (4200, -6300), (4200, -3700), (5000, -3700), (5000, 5800), (6000, 5800), (6000, -3700),
    (6800, -3700), (6800, -6300))])
SOURCE, DRAIN, HEAD = at(2200, 400, 4800, 3000), at(6200, 400, 8800, 3000), at(4200, -6300, 6800, -3700)
DEVICE = dict(
    AN=[at(0, 0, 11000, 3400)],
    CO=[at(3000, 1200, 4000, 2200), at(7000, 1200, 8000, 2200), at(5000, -5500, 6000, -4500)],
    M1=[SOURCE, DRAIN, HEAD],
    GC=[GATE])


class HandDevice(drawing.Commit):
    def put(self, *shapes, reject=None):
        """Draw one by one. The dock must say the same before each commit."""
        for layer, shape in shapes:
            self.ed.refresh()
            live, note = stock_preview._check(self.ed, self.ed.base, layer, R(shape))
            stops = [v for v in live if v.blocking or self.ed.mode == "Enforce" and not v.later]
            self.assertEqual(bool(stops), reject is not None, (layer, live))
            if reject:
                self.assertIn(reject, " ".join(f"{v.rule} {v.message}" for v in stops))
            self.draw((layer, shape), reject=reject and reject.split(" ", 1)[-1])

    def probe(self, layer, box):
        self.ed.refresh()
        return set(self.ed.base.probe(layer, box.center()))

    def undo(self, count=1):
        for _ in range(count):
            self.ed.rejected = ""
            self.window.cm_undo()
            self.assertEqual(self.ed.rejected, "")
        self.ed.refresh()

    def content(self):
        return {k: sorted(map(str, self.layer(k).each())) for k in LAYERS}

    @shards.split
    def test_every_order(self):
        self.linked()
        before = self.content()
        for mode, first in shards.part([(mode, k) for mode in editor.MODES for k in DEVICE]):
            self.ed.mode = mode
            for order in (order for order in permutations(DEVICE) if order[0] == first):
                with self.subTest(mode=mode, order=order):
                    shapes = [(k, s) for k in order for s in DEVICE[k]]
                    self.put(*shapes)
                    self.assertIn("NMOS", " ".join(v.message for v in self.ed.notices if v.rule == "EXTRA"))
                    loose = [v.box for v in self.ed.notices if v.rule == "UNCONNECTED"]
                    self.assertEqual(len(loose), 3, self.ed.notices)
                    done = self.content()
                    self.undo(len(shapes))
                    self.assertEqual(self.content(), before)
                    self.assertEqual(self.ed.notices, [])
                    for _ in shapes:
                        self.window.cm_redo()
                        self.assertEqual(self.ed.rejected, "")
                    self.assertEqual(self.content(), done)
                    self.undo(len(shapes))

    def test_no_new_violation(self):
        self.linked()
        before = self.rules()
        self.put(*((k, s) for k in ("AN", "GC", "CO", "M1") for s in DEVICE[k]))
        self.assertLessEqual(self.rules() - before, {"GC.ANT"})

    def test_device_is_no_stepping_stone(self):
        """The second net is stopped at the diffusion, the contact, the metal and the gate."""
        self.linked()
        # The nets of the schematic. Named metal stands for a wire from them.
        first, second = sorted(schematic.nets(self.ed.project))[:2]
        for mode in editor.MODES:
            for layer, target in (("M1", SOURCE), ("M1", DRAIN), ("M1", HEAD)):
                with self.subTest(mode=mode, target=str(target)):
                    self.ed.mode = mode
                    start = self.content()
                    self.put(*((k, s) for k in ("AN", "GC", "CO", "M1") for s in DEVICE[k]))
                    c = target.center()
                    pads = [B(c.x - 1300, c.y + d - 1300, c.x + 1300, c.y + d + 1300) for d in (-20000, 20000)]
                    if target == HEAD:
                        pads = [target.moved(d, 0) for d in (-20000, 20000)]
                    self.view.transaction("Two nets")
                    for net, pad in zip((first, second), pads):
                        editor.put(self.top, net, {"M1": R(pad)})
                    self.view.commit()
                    self.assertEqual(self.ed.rejected, "")
                    links = [pad + target for pad in pads]
                    self.put(("M1", links[0]))
                    self.assertEqual(self.probe("M1", target), {first})
                    self.put(("M1", links[1]), reject=f"SHORT Short: {first}, {second}")
                    self.assertEqual(self.probe("M1", target), {first})
                    self.undo(1 + 1 + sum(map(len, DEVICE.values())))
                    self.assertEqual(self.content(), start)

    def test_short_through_new_diffusion(self):
        """Two contacts with different nets meet in a diffusion drawn last."""
        self.linked()
        first, second = sorted(schematic.nets(self.ed.project))[:2]
        pads = SOURCE, DRAIN
        for layer in ("AN", "AP"):
            for mode in editor.MODES:
                with self.subTest(layer=layer, mode=mode):
                    self.ed.mode = mode
                    start = self.content()
                    self.view.transaction("Two nets")
                    for net, pad in zip((first, second), pads):
                        editor.put(self.top, net, {"M1": R(pad)})
                    self.view.commit()
                    self.put(("CO", DEVICE["CO"][0]), ("CO", DEVICE["CO"][1]))
                    self.put((layer, DEVICE["AN"][0]), reject=f"SHORT Short: {first}, {second}")
                    self.undo(3)
                    self.assertEqual(self.content(), start)

    def test_schematic_terminals_stay_protected(self):
        """Without their names, the terminals are unknown, not unconnected."""
        self.linked()
        base = self.ed.base
        bare = Physical(self.top, (), base.tech)
        bare.bodies = base.bodies
        pins = [a for a in base.anchors if not a.label.startswith("port.")]
        seen = 0
        for a in pins:
            if bare._cluster(a.layer, a.point) is None:
                continue
            seen += 1
            with self.subTest(pin=a):
                self.assertFalse(bare.loose(a.layer, a.point))
                touch = R(B(a.point, a.point).enlarged(2000))
                live, _ = stock_preview._check(self.ed, bare, a.layer, touch)
                self.assertIn("UNKNOWN", [v.rule for v in live])
        self.assertGreaterEqual(seen, 6)

    def test_cell_without_binding_stays_protected(self):
        """It can be a device of the schematic that nobody has bound yet."""
        cell = self.layout.create_cell("IMPORTED")
        for layer, shapes in DEVICE.items():
            for shape in shapes:
                cell.shapes(self.layout.layer(*LAYERS[layer])).insert(shape)
        self.top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans(0, 50000), pya.Vector(20000, 0), pya.Vector(), 2, 1))
        self.linked()
        for mode in editor.MODES:
            self.ed.mode = mode
            for x in (0, 20000):
                for pad in (SOURCE, DRAIN, HEAD):
                    with self.subTest(mode=mode, x=x, pad=str(pad)):
                        place = pad.moved(x, 50000)
                        # Beyond the metal that is there. A copy of it changes nothing.
                        place.top += 3000 if pad != HEAD else 0
                        place.bottom -= 3000 if pad == HEAD else 0
                        self.assertFalse(self.ed.base.loose("M1", pad.moved(x, 50000).center()))
                        self.put(("M1", place), reject="UNKNOWN ")
        self.assertEqual([v for v in self.ed.notices if v.rule == "UNCONNECTED"], [])

    def test_without_schematic_stays_protected(self):
        """Any transistor may be an imported one then."""
        self.protect()
        self.put(("AN", DEVICE["AN"][0]))
        self.put(("CO", DEVICE["CO"][0]), reject="UNKNOWN ")
        self.put(("GC", GATE), reject="UNKNOWN ")


class Clicks(unittest.TestCase):
    """The same with the Box tool on the canvas, from the first click on."""
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(dir=os.environ.get("PENGUIN_RESULTS"), delete=False)
        gui.results = Path(folder.name)
        gui.StockGui.setUpClass()

    def setUp(self):
        gui.window.resize(1700, 1020)
        gui.window.show()
        panel.demo()
        panel.call(channels.place_and_route, panel)
        self.addCleanup(gui.window.close_current_view)
        self.ed = panel.require()
        self.view, self.top = self.ed.view, self.ed.top
        self.addCleanup(self.view.cancel)
        # Any free place beside the design.
        self.dx = self.top.bbox().right / 1000 + 40
        for layer in LAYERS.values():
            self.top.layout().layer(*layer)
        self.view.add_missing_layers()
        self.addCleanup(setattr, panel.snap, "checked", panel.snap.checked)
        panel.snap.checked = False  # The corners are given exactly.
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        self.view.zoom_box(pya.DBox(self.dx - 6, -10, self.dx + 18, 8))
        gui.settle()
        panel.tick()
        self.canvas, = (w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()

    def box(self, layer, left, bottom, right, top):
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != LAYERS[layer]:
            node.next()
        self.view.current_layer = node
        shapes = self.top.shapes(self.top.layout().layer(*LAYERS[layer]))
        count = shapes.size()
        self.mode("box")
        self.mouse(self.dx + left, bottom)
        self.mouse(self.dx + right, top)
        gui.settle()
        panel.tick()
        self.assertEqual(shapes.size(), count + 1, (layer, panel.status.text))

    def test_each_order(self):
        # The gate is a strip here. Its own contact is not needed to draw the device.
        parts = dict(AN=[(0, 0, 11, 3.4)], CO=[(3, 1.2, 4, 2.2), (7, 1.2, 8, 2.2)],
                     M1=[(2.2, .4, 4.8, 3), (6.2, .4, 8.8, 3)], GC=[(5, -4, 6, 6)])
        for order in (("AN", "CO", "M1", "GC"), ("AN", "GC", "CO", "M1"), ("GC", "M1", "CO", "AN"), ("M1", "CO", "AN", "GC")):
            with self.subTest(order=order):
                shapes = [(k, b) for k in order for b in parts[k]]
                for layer, box in shapes:
                    self.box(layer, *box)
                rules = [v.rule for v in self.ed.notices]
                self.assertEqual((rules.count("EXTRA"), rules.count("UNCONNECTED")), (1, 3), self.ed.notices)
                gui.window.grab().save(str(gui.results / ("-".join(order) + ".png")))
                self.key(gui.qt.Key_Escape)
                for _ in shapes:
                    gui.window.call_menu("cm_undo")
                    gui.settle()
                    panel.tick()
                self.assertEqual(self.ed.notices, [])


if __name__ == "__main__":
    names = [n for n in HandDevice.__dict__ if n.startswith("test_")]
    suite = unittest.TestSuite([*map(HandDevice, names), Clicks("test_each_order")])
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Wiring a hand-drawn device failed")
