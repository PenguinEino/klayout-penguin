# SPDX-License-Identifier: GPL-3.0-or-later
"""#190 Snap on device layers while Keep connected carries the wires (#219)."""
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_keep_connected as keep
from test_keep_connected import dock
from penguin import editor

hooks = dock.stock_preview
B, R, V = pya.Box, pya.Region, pya.Vector


class SnapKeep(unittest.TestCase):
    """A routed NAND with a hand-drawn well beside its PMOS devices."""
    mouse, mode, key, command = (getattr(keep.KeepConnected, k) for k in ("mouse", "mode", "key", "command"))
    fixture, show_all, unit, region, grab, drag, landed, signoff = (
        getattr(keep.KeepConnected, k) for k in
        ("fixture", "show_all", "unit", "region", "grab", "drag", "landed", "signoff"))
    setUpClass = classmethod(keep.KeepConnected.setUpClass.__func__)

    def prepare(self):
        self.fixture()
        self.assertTrue(self.ed.keep_connected)
        dock.snap.checked = True
        self.view.set_config("edit-grid", "0.05")
        self.wn = self.m1 = self.ed.top.layout().layer(*editor.LAYERS["WN"])
        self.wells = R(self.ed.top.begin_shapes_rec(self.wn)).merged()
        edge = min((p.bbox() for p in self.wells.each()), key=lambda b: b.left)
        self.limit, self.bottom = edge.left - 12000, edge.bottom
        self.groups = keep.groups(self.ed)
        self.wires = self.metal()
        box = self.ed.top.bbox().to_dtype(self.ed.dbu)
        self.view.zoom_box(pya.DBox(box.left - 45, box.bottom - 5, box.right + 5, box.top + 5))
        node = self.view.begin_layers()
        while not node.at_end() and node.current().layer_index() != self.wn:
            node.next()
        self.assertFalse(node.at_end())
        self.view.current_layer = node
        keep.settle()

    def metal(self):
        return [self.region(k) for k in ("M1", "M2")]

    def same_wires(self, wires):
        return all((a ^ b).is_empty() for a, b in zip(wires, self.metal()))

    def drawn(self):
        shape, = self.ed.top.shapes(self.wn).each()
        return shape

    def draw(self):
        """A well that ends exactly at the spacing to the wells of the PMOS."""
        self.mode("box")
        x, y = self.limit / 1000, self.bottom / 1000
        self.mouse(x - 20, y + 3.33)
        self.mouse(x + .1, y + 15.13, click=False)
        self.assertIn("WN.S7 12 µm X", dock.status.text)
        self.assertFalse(hooks.faults, dock.status.text)
        self.mouse(x + .1, y + 15.13)
        self.key(keep.qt.Key_Escape)
        dock.tick()
        self.assertEqual(self.drawn().bbox().right, self.limit, self.ed.rejected)
        self.assertTrue(self.same_wires(self.wires))

    def follow(self, name, dx, dy, shapes=()):
        old = self.unit(name).trans
        self.grab(name, shapes=shapes)
        self.drag(dx, dy, click=False)
        self.assertTrue(hooks.follow_marks, dock.status.text)
        self.assertNotIn("snapped", dock.status.text)
        self.drag(dx, dy)
        dock.tick()
        self.landed(name, old, dx, dy)
        self.assertEqual(keep.groups(self.ed), self.groups)
        self.assertFalse(self.ed.base.flightlines())
        self.assertFalse(self.same_wires(self.wires))
        return self.unit(name).trans.disp - old.disp

    def test_draw_then_move_device(self):
        self.prepare()
        self.draw()
        well = self.drawn().bbox()
        self.follow("M1", 1, 0)
        self.assertEqual(self.drawn().bbox(), well)
        self.assertFalse(self.ed.issues)
        # One step returns the device with its wires, the next one the well.
        self.command("cm_undo")
        self.assertTrue(self.same_wires(self.wires))
        self.assertEqual(self.drawn().bbox(), well)
        self.command("cm_undo")
        self.assertTrue(self.ed.top.shapes(self.wn).is_empty())

    def test_move_well_leaves_the_wires(self):
        self.prepare()
        self.ed.top.shapes(self.wn).insert(B(-20000, 0, -2000, 12000).moved(self.limit - 6000, self.bottom))
        dock.tick()
        self.ed.refresh()
        path = pya.ObjectInstPath()
        path.top, path.layer = self.ed.top.cell_index(), self.wn
        path.cv_index = self.view.active_cellview_index
        path.shape = self.drawn()
        self.mode("select")
        self.view.object_selection = [path]
        self.mode("move")
        at = self.drawn().bbox().center().to_dtype(.001)
        self.mouse(at.x, at.y)
        # 8 µm would reach the limit. The pointer goes 0.1 µm too far.
        self.mouse(at.x + 8.1, at.y + 1.03, click=False)
        self.assertIn("WN.S7 12 µm X", dock.status.text)
        self.mouse(at.x + 8.1, at.y + 1.03)
        self.key(keep.qt.Key_Escape)
        dock.tick()
        self.assertEqual(self.drawn().bbox().right, self.limit, self.ed.rejected)
        self.assertTrue(self.same_wires(self.wires))
        self.assertEqual(keep.groups(self.ed), self.groups)

    def test_move_well_and_device_together(self):
        # The well has room, so the device and its wires decide where this can go.
        self.prepare()
        well = B(-20000, 0, -5000, 12000).moved(self.limit, self.bottom)
        self.ed.top.shapes(self.wn).insert(well)
        dock.tick()
        self.ed.refresh()
        moved = self.follow("M2", 0, -5, shapes=(self.drawn(),))
        self.assertEqual(self.drawn().bbox(), well.moved(moved))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SnapKeep)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Snap with Keep connected failed")
