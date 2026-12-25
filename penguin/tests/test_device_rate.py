# SPDX-License-Identifier: GPL-3.0-or-later
"""#242 How often a rough Move of a device ends exactly at the minimum spacing, and what one motion costs.

The exact place is found by the complete rule check alone, on a copy, step by
step. A click up to six pixels beside it has to end there. Clicks without
anything near, and clicks that put a device on top of another, are not changed.
"""
# penguin: default mode
# penguin: default devices
# penguin: timed
import os
from pathlib import Path
import random
import statistics
import sys
import tempfile
import time
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import examples
import plain_circuits as plain
import test_stock_gui as gui
from penguin import editor, landmarks, schematic, ui

window, panel, app, qt = pya.MainWindow.instance(), ui.panel, pya.QApplication, pya.Qt
D, T = pya.DBox, pya.DTrans
GOAL, COUNT = .95, int(os.environ.get("PENGUIN_RATE_COUNT", 20))
STEP = .05
# name: moved device, its first place, fixed devices, metal, rough target (x, y), direction of each exact axis.
# The device comes from that direction, i.e. +1 in x is a device on the right of the obstacle.
FAR = dict(M1=(300, 0), M2=(320, 0), M3=(340, 0), M7=(360, 0))
CASES = {
    "nmos_nmos": ("M2", (24, 2), dict(M3=(0, 0)), {}, (8, .3), (1, 0)),
    "nmos_below": ("M2", (3, -24), dict(M3=(0, 0)), {}, (.4, -14), (0, -1)),
    "pmos_pmos": ("M1", (24, 2), dict(M7=(0, 0)), {}, (8, .3), (1, 0)),
    "pmos_nmos": ("M7", (24, 2), dict(M3=(0, 0)), {}, (8, .3), (1, 0)),
    "pmos_above": ("M7", (3, 28), dict(M3=(0, 0)), {}, (.4, 16), (0, 1)),
    "nmos_m1": ("M2", (24, 2), {}, dict(M1=[D(-6, -9, 0, 9)]), (5, .3), (1, 0)),
    "nmos_gc": ("M2", (3, -24), {}, dict(GC=[D(-9, -2, 0, 2)]), (-3, -10), (0, -1)),
    "nmos_corner": ("M2", (24, -20), dict(M3=(0, 0)), dict(M1=[D(8, 4, 16, 7)]), (8, 0), (1, -1)),
    "pmos_in_well": ("M7", (0, 0), {}, dict(WN=[D(-30, -16, 20, 16)]), (9, .3), (-1, 0)),
}
# In every one of these the click stays where it is.
KEPT = {
    "free": ("M2", (24, 2), dict(M3=(0, 0)), {}, (16, 24)),
    "on_device": ("M2", (24, 2), dict(M3=(0, 0)), {}, (2.2, 1.7)),
    "on_metal": ("M2", (24, 2), {}, dict(M1=[D(-6, -9, 0, 9)]), (1.5, 1)),
}


def layer(top, name):
    return top.shapes(top.layout().layer(*editor.LAYERS[name]))


class DeviceRate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="device-rate-")
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        cls.nand_sheet = examples.make(cls.folder / "sch")["nand"]
        window.resize(1400, 960)
        window.show()
        main = pya.Dispatcher.instance()
        for key, value in (("edit-grid", str(STEP)), ("edit-connect-angle-mode", "ortho"), ("edit-move-angle-mode", "any")):
            cls.addClassCleanup(main.set_config, key, main.get_config(key))
            main.set_config(key, value)

    def open(self, sheet, places=None):
        self.project = schematic.read(sheet)
        cv = window.create_layout("TR-1um", 1)
        self.view, self.layout = window.current_view(), cv.layout()
        self.addCleanup(self.close)
        self.top = self.layout.create_cell(self.project["cell"])
        cv.cell = self.top
        schematic.apply(self.top, self.project, plain=True)
        names = {label: uid for uid, _, label in schematic._devices(self.project)}
        self.units = {label: schematic._instances(self.top, self.project)[uid] for label, uid in names.items()}
        self.names = names
        if places is None:
            return
        # Ports and devices that do not take part are far away.
        for name in ("M1", "M2"):
            for pair in (editor.LAYERS[name], editor.LABELS[name]):
                for shape in self.top.shapes(self.layout.layer(*pair)).each():
                    shape.transform(T(0, False, 500, 0))
        for label, (x, y) in {**FAR, **places}.items():
            self.units[label].dtrans = T(0, False, x, y)

    def close(self):
        self.view.cancel()
        window.close_current_view()

    def attach(self):
        self.ed = panel.add_editor(self.view, self.top, self.project)
        self.view.max_hier()
        gui.settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()

    def start(self, case):
        name, place, fixed, metal, target, *_ = case
        self.open(self.nand_sheet, {**fixed, name: place})
        for key, boxes in metal.items():
            for box in boxes:
                layer(self.top, key).insert(box)
        self.unit = self.units[name]
        self.name = name
        self.home = self.place()
        self.attach()
        self.view.zoom_box(D(-32, -30, 36, 34))
        gui.settle()

    def place(self):
        """Where the device is now, in micron without a rounding error."""
        at = schematic._instances(self.top, self.project)[self.names[self.name]].trans.disp
        return round(at.x * self.layout.dbu, 6), round(at.y * self.layout.dbu, 6)

    def send(self, kind, x, y, button=qt.NoButton):
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        at = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        app.sendEvent(self.canvas, pya.QMouseEvent(kind, at, button, button, qt.NoModifier))
        app.processEvents()

    def click(self, x, y):
        self.send(pya.QEvent.MouseMove, x, y)
        self.send(pya.QEvent.MouseButtonPress, x, y, qt.LeftButton)
        self.send(pya.QEvent.MouseButtonRelease, x, y, qt.LeftButton)

    def move(self, x, y):
        """Two clicks. The device is held at its gate. Returns where it stays, before Undo."""
        self.view.switch_mode("move")
        self.click(*self.home)
        self.click(x, y)
        self.assertNotIn("unavailable", panel.status.text)
        gui.settle()
        place = self.place()
        faults = self.faults()
        self.view.cancel()
        if place != self.home:
            window.cm_undo()
        window.cm_unselect_all()
        gui.settle()
        panel.tick()
        self.assertEqual(self.place(), self.home, window.manager().transaction_for_redo())
        return place, faults

    def faults(self):
        return {f.rule for f in editor.snapshot(self.top, self.project).report(True)} - {"OPEN"}

    def exact(self, target, signs):
        """The first legal place for each axis, found with the complete check."""
        kept = self.unit.dtrans
        self.ed.protect = False
        found = list(target)
        for axis, sign in enumerate(signs):
            if not sign:
                continue
            at = [t + (0 if i == axis else s) for i, (t, s) in enumerate(zip(target, signs))]
            legal = None
            for k in range(200, -201, -1):  # From outside.
                at[axis] = round(target[axis] / STEP) * STEP + sign * k * STEP
                self.unit.dtrans = T(0, False, *at)
                self.rules = self.faults() - self.old
                if self.rules:
                    break
                legal = at[axis]
            self.assertTrue(legal is not None and k > -200, (self.unit.dbbox().to_s(), "No border here"))
            found[axis] = legal
        self.unit.dtrans = kept
        self.ed.protect = True
        self.ed.refresh()
        gui.settle()
        return found

    def test_rates(self):
        rates = {}
        for name, case in CASES.items():
            *_, target, signs = case
            self.start(case)
            self.old = self.faults()
            place = self.exact(target, signs)
            rng, pixel = random.Random(name), landmarks.pixel_size(self.ed)
            legal, exact, misses = 0, 0, []
            for _ in range(COUNT):
                at = [p + rng.uniform(-6, 6) * pixel for p in place]
                got, faults = self.move(*at)
                off = [round(g - p, 4) for g, p in zip(got, place)]
                new = faults - self.old
                good = all(not s or not o for s, o in zip(signs, off))
                legal, exact = legal + (not new), exact + good
                if new or not good:
                    misses.append((off, new, panel.status.text[:90]))
            rates[name] = legal, exact
            print(f"RATE {name}: legal {legal}/{COUNT}, exact {exact}/{COUNT} at {[round(p, 3) for p in place]} {sorted(self.rules)}", flush=True)
            for miss in misses[:3]:
                print("  MISS", miss)
            self.doCleanups()
        for name, rate in rates.items():
            with self.subTest(case=name):
                self.assertGreaterEqual(min(rate), GOAL * COUNT)

    def test_kept(self):
        for name, case in KEPT.items():
            self.start(case)
            rng = random.Random(name)
            for _ in range(COUNT):
                at = [t + rng.uniform(-.6, .6) for t in case[4]]
                places = []
                for on in (True, False):
                    panel.snap.checked = on
                    places.append(self.move(*at)[0])
                panel.snap.checked = True
                with self.subTest(case=name, at=at):
                    self.assertEqual(*places)
            self.doCleanups()

    # Time

    def motions(self, unit, count=60):
        """CPU time of single motions around the neighbors, with and without the snap."""
        found = {}
        for on in (False, True):
            panel.snap.checked = on
            home = unit.dbbox().center()
            self.view.switch_mode("move")
            self.click(home.x, home.y)
            rng, times = random.Random(1), []
            for i in range(count):
                x, y = home.x + 14 * i / count + rng.uniform(-.3, .3), home.y + 9 * i / count + rng.uniform(-.3, .3)
                begun = time.process_time()
                self.send(pya.QEvent.MouseMove, x, y)
                times.append((time.process_time() - begun) * 1e3)
            if self.project:
                self.assertNotIn("unavailable", panel.status.text)
            self.view.cancel()
            window.cm_unselect_all()
            gui.settle()
            found[on] = times
        panel.snap.checked = True
        return found

    def chain(self, count):
        file = self.folder / f"Chain{count}.sch"
        drawing = examples._Sheet({"IN": "ipin", "GND": "iopin"})
        for i in range(count):
            drawing.nmos(260 * (i % 20), 200 * (i // 20), f"M{i + 1}", f"N{i + 1}", f"N{i}" if i else "IN", "GND")
        if not file.exists():
            drawing.write(file)
        self.open(file)
        for i, (_, unit) in enumerate(sorted(self.units.items(), key=lambda item: int(item[0][1:]))):
            unit.dtrans = T(0, False, 12. * (i % 20), 24. * (i // 20))
        return self.units[f"M{count // 2 + 10}"]

    def test_large_cell_time(self):
        """A standard cell with hundreds of shapes beside its like, from the file of the PDK."""
        cv = window.create_layout("TR-1um", 1)
        self.view, self.layout = window.current_view(), cv.layout()
        self.addCleanup(self.close)
        self.layout.read(str(Path(os.environ["PDK_ROOT"]) / "TR-1um/STDLIB/LogicCells/gds/DFFS.gds"))
        self.top, self.project = self.layout.create_cell("ROW"), None
        cv.cell = self.top
        cell = self.layout.cell("DFFS")
        size = cell.bbox()
        for i in range(12):
            self.top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans(
                (size.width() + 20000) * (i % 4), (size.height() + 20000) * (i // 4))))
        self.attach()
        unit = list(self.top.each_inst())[5]
        for scale in (.7, 3):
            self.view.zoom_box(unit.dbbox().enlarged(unit.dbbox().width() * scale, 0))
            gui.settle()
            times = self.motions(unit)
            for on, row in times.items():
                print(f"TIME DFFS, scale {scale}, snap {'on' if on else 'off'}: median {statistics.median(row):.1f} ms, "
                      f"max {max(row):.1f} ms, first {row[0]:.1f} ms", flush=True)
            with self.subTest(scale=scale):
                self.assertLess(statistics.median(times[True]), statistics.median(times[False]) + 10)

    def test_motion_time(self):
        for name in ("NAND2", "200 devices"):
            for scale in ("near", "all") if name != "NAND2" else ("near",):
                if name == "NAND2":
                    self.open(self.nand_sheet, {})
                    plain.place(self.top, self.project)
                    plain.finish(self.top, self.project)
                    unit = self.units["M2"]
                else:
                    unit = self.chain(200)
                self.attach()
                center = unit.dbbox().center()
                self.view.zoom_box(D(-40, -34, 40, 34).moved(center.x, center.y))
                if scale == "all":
                    self.view.zoom_fit()
                gui.settle()
                times = self.motions(unit)
                for on, row in times.items():
                    print(f"TIME {name}, {scale}, snap {'on' if on else 'off'}: median {statistics.median(row):.1f} ms, "
                          f"max {max(row):.1f} ms, first {row[0]:.1f} ms", flush=True)
                with self.subTest(design=name, view=scale):
                    self.assertLess(statistics.median(times[True]), statistics.median(times[False]) + 10)
                self.doCleanups()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DeviceRate)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device rate failed")
