# SPDX-License-Identifier: GPL-3.0-or-later
"""#242 What the snap of moved devices does besides the minimum spacing, see test_device_rate."""
# penguin: default mode
# penguin: default devices
from pathlib import Path
import random
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plain_circuits as plain
import test_device_rate as rate
import test_stock_gui as gui
from penguin import editor, landmarks, schematic
from test_device_rate import D, T, layer, panel, window

CONDUCTORS = "M1", "M2", "GC", "AN", "AP"


class DeviceSnap(rate.DeviceRate):
    def nand(self, unit="M2", **options):
        self.open(self.nand_sheet)
        plain.place(self.top, self.project)
        if options.pop("wires", True):
            plain.finish(self.top, self.project, **options)
        self.unit, self.name = self.units[unit], unit
        self.home = self.place()
        self.attach()
        self.view.zoom_box(D(-28, -26, 42, 52))
        gui.settle()

    def pixels(self, count):
        return count * landmarks.pixel_size(self.ed)

    def hover(self, x, y):
        """Where the device would go, in micron."""
        self.send(pya.QEvent.MouseMove, x, y)
        move = panel.stock_preview.move
        self.assertNotIn("unavailable", panel.status.text)
        if not move.units:
            return self.home
        to = pya.CplxTrans(self.layout.dbu) * next(iter(move.final[1].values())).applied.disp
        return round(self.home[0] + to.x, 6), round(self.home[1] + to.y, 6)

    def grab(self):
        self.view.switch_mode("move")
        self.click(*self.home)

    def touched(self, at):
        """The metal and active areas of others that the device meets there."""
        found, shift = set(), pya.DVector(at[0] - self.home[0], at[1] - self.home[1]).to_itype(self.layout.dbu)
        for name in CONDUCTORS:
            index = self.layout.find_layer(*editor.LAYERS[name])
            if index is None:
                continue
            others = pya.Region(self.top.shapes(index))
            for inst in self.top.each_inst():
                if inst.property(schematic._ID) != self.unit.property(schematic._ID):
                    others += pya.Region(inst.cell.begin_shapes_rec(index)).transformed(inst.trans)
            own = pya.Region(self.unit.cell.begin_shapes_rec(index)).transformed(self.unit.trans).moved(shift)
            found |= {(name, str(p)) for p in others.merged().interacting(own).each()}
        return found

    def test_contacts(self):
        """Among the wires of a finished NAND the snap neither makes nor breaks a contact, and stays near."""
        self.nand()
        rng, moved = random.Random(242), 0
        self.grab()
        for _ in range(150):
            at = rng.uniform(-20, 34), rng.uniform(-18, 44)
            raw = tuple(round(round(v / .05) * .05, 6) for v in at)
            panel.snap.checked = False
            self.send(pya.QEvent.MouseMove, at[0] + 1, at[1])
            raw = self.hover(*at)
            panel.snap.checked = True
            self.send(pya.QEvent.MouseMove, at[0] + 1, at[1])
            got = self.hover(*at)
            moved += got != raw
            with self.subTest(at=at):
                self.assertEqual(self.touched(got), self.touched(raw))
                self.assertLessEqual(pya.DPoint(*got).distance(pya.DPoint(*raw)), self.pixels(16))
        print("SNAPPED", moved, "of 150", flush=True)
        self.assertGreater(moved, 10)
        self.view.cancel()

    def test_calm(self):
        """The device does not jump back while the pointer goes on, and never leaves it."""
        self.nand(wires=False)
        self.grab()
        for start, step in (((-14, .3), (1, 0)), ((30, .4), (-1, 0)), ((2, -16), (0, 1)), ((22, 38), (0, -1)), ((-14, 14), (1, 0))):
            last, axis, sign = None, 0 if step[0] else 1, sum(step)
            for i in range(300):
                at = [s + d * i * self.pixels(1.7) for s, d in zip(start, step)]
                got = self.hover(*at)
                if last is not None:
                    # Between two obstacles the nearer place can lie a little behind.
                    self.assertGreaterEqual(sign * (got[axis] - last), -self.pixels(4), (start, at, got, last))
                self.assertLessEqual(max(abs(g - a) for g, a in zip(got, at)), self.pixels(16), (start, at, got))
                last = got[axis]
        self.view.cancel()

    def test_lines(self):
        """Without a border nearby, terminals and centers line up on each axis alone."""
        name = "M7", (24, 2), dict(M3=(0, 0)), {}, (0, 0)
        self.start(name)
        for dx, dy in ((4, 5), (-5, 3), (5, -5), (-3, -4)):
            got, faults = self.move(self.pixels(dx), 20 + self.pixels(dy))
            self.assertEqual(got[0], 0)
            self.assertLess(abs(got[1] - 20), self.pixels(7))
            got, faults = self.move(20 + self.pixels(dx), self.pixels(dy))
            self.assertEqual(got[1], 0)
            self.assertLess(abs(got[0] - 20), self.pixels(7))

    def test_straight(self):
        """A device that only moves along one axis stays on the other."""
        self.start(("M2", (24, .15), dict(M3=(0, 0)), {}, (0, 0)))
        got, _ = self.move(8 + self.pixels(4), .15)
        self.assertEqual(got, (8, .15))

    def test_several(self):
        """Two devices and a wire move as one. None of them is an obstacle for the others."""
        self.start(("M2", (24, 0), dict(M3=(0, 0), M1=(33, 0)), {}, (0, 0)))
        layer(self.top, "M1").insert(D(25, 6, 32, 8))
        self.ed.refresh()
        self.view.zoom_box(D(-20, -30, 48, 34))
        gui.settle()
        paths = []
        for name in ("M2", "M1"):
            path = pya.ObjectInstPath()
            path.top, path.cv_index = self.top.cell_index(), self.view.active_cellview_index
            path.append_path(pya.InstElement(self.units[name]))
            paths.append(path)
        index = self.layout.find_layer(*editor.LAYERS["M1"])
        path = pya.ObjectInstPath()
        path.top, path.cv_index, path.layer = self.top.cell_index(), self.view.active_cellview_index, index
        path.shape = next(s for s in self.top.shapes(index).each() if s.dbbox() == D(25, 6, 32, 8))
        self.view.object_selection = paths + [path]
        self.view.switch_mode("move")
        self.click(24, 0)
        self.click(8 + self.pixels(5), self.pixels(3))
        gui.settle()
        instances = schematic._instances(self.top, self.project)
        places = [instances[self.names[n]].dtrans.disp for n in ("M2", "M1")]
        self.assertEqual([(round(p.x, 3), round(p.y, 3)) for p in places], [(8, 0), (17, 0)], panel.status.text)
        self.assertTrue(any(s.dbbox().center() == pya.DPoint(12.5, 7) for s in self.top.shapes(index).each()))

    def test_without_schematic(self):
        """An instance that no schematic knows snaps as well."""
        self.open(self.nand_sheet, {})
        cell = self.units["M2"].cell_index
        top = self.layout.create_cell("LOOSE")
        for x in (0, 24):
            top.insert(pya.CellInstArray(cell, pya.Trans(round(x / self.layout.dbu), 0)))
        window.current_view().active_cellview().cell = top
        self.top, self.project = top, None
        self.attach()
        self.view.zoom_box(D(-32, -30, 36, 34))
        gui.settle()
        self.view.switch_mode("move")
        self.click(24, 0)
        self.click(8 + self.pixels(5), self.pixels(3))
        gui.settle()
        self.assertEqual(sorted(round(i.dtrans.disp.x, 3) for i in top.each_inst()), [0, 8], panel.status.text)


if __name__ == "__main__":
    names = [n for n in vars(DeviceSnap) if n.startswith("test_")]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names, DeviceSnap)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device snap failed")
