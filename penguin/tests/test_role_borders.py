# SPDX-License-Identifier: GPL-3.0-or-later
"""#242 Borders of rules that need more than one layer: diodes, poly resistors and bonding pads.

DN.AN and DP.AP hold between a diode and a transistor, GR.S1 between the bodies of two
resistors, PP.S1 between openings of at least 70 µm. As in test_device_rate the exact place
comes from the complete check alone, and a click up to six pixels beside it has to end there.
The official deck passes this place, and one grid step closer it names the rule.
"""
# penguin: default mode
# penguin: default devices
import os
from pathlib import Path
import random
import sys
import tempfile
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shards
import test_stock_gui as gui
from test_device_rate import COUNT, D, GOAL, STEP, T, layer, panel, qt, window
import test_device_rate as rate
from test_drawing_boundaries import compare
from penguin import editor, landmarks, schematic

RS = "res_poly", dict(w=4, l=20)
NMOS, PMOS = ("fet_n", dict(w=6, l=1)), ("fet_p", dict(w=6, l=1))
DN, DP = ("diode_n", dict(x=5, y=5)), ("diode_p", dict(x=5, y=5))
WELL = dict(WN=[D(-40, -40, 40, 40)])


def pad(size):
    return "pad", {name: D(-size / 2 - more, -size / 2 - more, size / 2 + more, size / 2 + more)
                   for name, more in (("PO", 0), ("M1", 5), ("M2", 5), ("V1", -10))}


# name: moved device, its first place, fixed device, metal, rough target, direction of the exact axis, rule, view.
# Here a target is far enough from the border to be legal.
MOVES = {
    "diode_beside_nmos": (DN, (24, 1), NMOS, {}, (9, .3), (1, 0), "DN.AN", 34),
    "diode_below_nmos": (DN, (2, -24), NMOS, {}, (.4, -10), (0, -1), "DN.AN", 34),
    "nmos_beside_diode": (NMOS, (24, 1), DN, {}, (9, .3), (1, 0), "DN.AN", 34),
    "diode_beside_pmos": (DP, (24, 1), PMOS, WELL, (9, .3), (1, 0), "DP.AP", 34),
    "pmos_above_diode": (PMOS, (1, 24), DP, WELL, (.4, 11), (0, 1), "DP.AP", 34),
    "resistors": (RS, (2, 24), RS, {}, (0, 8), (0, 1), "GR.S1", 34),
    "bonding_pads": (pad(80), (190, 6), pad(80), {}, (146, 1), (1, 0), "PP.S1", 170),
}
# name: layer, fixed device or None, more shapes, the free corner, the rough border, its axis and direction, rule, view.
BOXES = {
    "AN_beside_nmos": ("AN", NMOS, {}, (17, 4), (6, -3), 0, 1, "DN.AN", 20),
    "AP_beside_pmos": ("AP", PMOS, WELL, (17, 4), (6, -3), 0, 1, "DP.AP", 20),
    "PO_beside_opening": ("PO", None, dict(PO=[D(-30, -10, 0, 10)]), (50, 12), (21, -8), 0, 1, "PO.S1", 50),
    "PO_beside_pad": ("PO", None, dict(PO=[D(-80, -40, 0, 40)]), (145, 42), (65, -38), 0, 1, "PP.S1", 150),
}


class RoleBorders(rate.DeviceRate):
    def start(self, fixed, metal, moved=None, place=(0, 0), view=34):
        cv = window.create_layout("TR-1um", 1)
        self.view, self.layout = window.current_view(), cv.layout()
        self.addCleanup(self.close)
        self.top, self.project = self.layout.create_cell("BORDERS"), None
        cv.cell = self.top
        for name, boxes in metal.items():
            for box in boxes:
                layer(self.top, name).insert(box)
        if fixed:
            self.insert(fixed, (0, 0))
        self.unit = self.insert(moved, place) if moved else None
        self.home = place
        self.attach()
        self.view.add_missing_layers()
        self.view.zoom_box(D(-view, -view, view, view))
        gui.settle()

    def insert(self, kind, at):
        name, spec = kind
        if name == "pad":
            cell = self.layout.create_cell("PAD")
            for key, box in spec.items():
                layer(cell, key).insert(box)
            index = cell.cell_index()
        else:
            library = schematic._library()
            index = self.layout.add_pcell_variant(library, library.layout().pcell_id(name), spec)
        self.assertFalse(self.layout.cell(index).bbox().empty())
        return self.top.insert(pya.DCellInstArray(index, T(0, False, *at)))

    def place(self):
        at = self.unit.trans.disp
        return round(at.x * self.layout.dbu, 6), round(at.y * self.layout.dbu, 6)

    def move(self, x, y):
        """As in test_device_rate. Instances without a schematic are found by their order."""
        kept = self.unit
        self.view.switch_mode("move")
        self.click(*self.home)
        self.click(x, y)
        self.assertNotIn("unavailable", panel.status.text)
        gui.settle()
        self.unit = max(self.top.each_inst(), key=lambda i: abs(i.dtrans.disp.x) + abs(i.dtrans.disp.y))
        place, faults = self.place(), self.faults()
        self.view.cancel()
        window.cm_undo()
        window.cm_unselect_all()
        gui.settle()
        panel.tick()
        self.unit = max(self.top.each_inst(), key=lambda i: abs(i.dtrans.disp.x) + abs(i.dtrans.disp.y))
        self.assertEqual(self.place(), self.home)
        return place, faults

    def official(self, change):
        """What the official deck and the local check say, after one more shape or another place."""
        shapes = [(name, poly) for name, spec in editor.LAYERS.items()
                  if (index := self.layout.find_layer(*spec)) is not None
                  for poly in pya.Region(self.top.begin_shapes_rec(index)).each()] + list(change)
        out = Path(tempfile.mkdtemp(prefix="borders-", dir=os.environ.get("PENGUIN_RESULTS")))
        return [set(found) for found in compare(out, shapes)]

    def judged(self, rule, exact, closer):
        for name, found, near in zip(("local", "official"), exact, closer):
            self.assertNotIn(rule, found, name)
            self.assertIn(rule, near, name)

    @shards.split
    def test_moves(self):
        rates = {}
        for name, (moved, home, fixed, metal, target, signs, rule, view) in shards.part(MOVES.items()):
            self.start(fixed, metal, moved, home, view)
            self.old = self.faults()
            place = self.exact(target, signs)
            with self.subTest(case=name, part="rule"):
                self.assertIn(rule, self.rules)
                found = []
                for back in (0, 1):
                    self.unit.dtrans = T(0, False, *(p - s * back * STEP for p, s in zip(place, signs)))
                    found.append(self.official(()))
                self.unit.dtrans = T(0, False, *home)
                self.ed.refresh()
                self.judged(rule, *found)
            rng, pixel = random.Random(name), landmarks.pixel_size(self.ed)
            legal, exact, misses = 0, 0, []
            for _ in range(COUNT):
                got, faults = self.move(*(p + rng.uniform(-6, 6) * pixel for p in place))
                off = [round(g - p, 4) for g, p in zip(got, place)]
                good = all(not s or not o for s, o in zip(signs, off))
                legal, exact = legal + (not faults - self.old), exact + good
                if not good or faults - self.old:
                    misses.append((off, faults - self.old, panel.status.text[:90]))
            rates[name] = legal, exact
            print(f"RATE {name}: legal {legal}/{COUNT}, exact {exact}/{COUNT} at {[round(p, 3) for p in place]} {sorted(self.rules)}", flush=True)
            for miss in misses[:3]:
                print("  MISS", miss)
            self.doCleanups()
        for name, found in rates.items():
            with self.subTest(case=name):
                self.assertGreaterEqual(min(found), GOAL * COUNT)

    @shards.split
    def test_boxes(self):
        """A box that starts, and one that ends, at the border."""
        rates = {}
        for name, (key, fixed, metal, far, rough, axis, sign, rule, view) in shards.part(BOXES.items()):
            self.start(fixed, metal, view=view)
            index = self.layout.layer(*editor.LAYERS[key])
            node = self.view.begin_layers()
            while not node.at_end() and node.current().layer_index() != index:
                node.next()
            self.assertFalse(node.at_end())
            self.view.current_layer = node
            shapes = self.top.shapes(index)
            old, self.old = {s.dbbox().to_s() for s in shapes.each()}, self.faults()

            def corner(at):
                return [at if i == axis else v for i, v in enumerate(rough)]

            # From outside, step by step, with the complete check.
            self.ed.protect, place = False, None
            for k in range(200, -201, -1):
                at = round(rough[axis] / STEP) * STEP + sign * k * STEP
                shape = shapes.insert(D(pya.DPoint(*corner(at)), pya.DPoint(*far)))
                found = self.faults()
                shape.delete()
                if rule in found:
                    break
                place = at
            self.ed.protect = True
            self.ed.refresh()
            gui.settle()
            with self.subTest(case=name, part="rule"):
                self.assertTrue(rule in found and place is not None)
                self.judged(rule, *(self.official([(key, D(pya.DPoint(*corner(place - back * sign * STEP)), pya.DPoint(*far)).to_itype(self.layout.dbu))])
                                    for back in (0, 1)))
            for way in ("start", "end"):
                rng, pixel = random.Random(name + way), landmarks.pixel_size(self.ed)
                exact, misses = 0, []
                for _ in range(COUNT):
                    clicks = [corner(place + rng.uniform(-6, 6) * pixel), far]
                    self.view.switch_mode("box")
                    for at in clicks if way == "start" else clicks[::-1]:
                        self.click(*at)
                    gui.settle()
                    new = [s.dbbox() for s in shapes.each() if s.dbbox().to_s() not in old]
                    side = [((b.left, b.bottom) if sign > 0 else (b.right, b.top))[axis] for b in new]
                    good = len(new) == 1 and abs(side[0] - place) < 1e-6
                    exact += good
                    if not good:
                        misses.append(([round(s - place, 3) for s in side], self.ed.guard.vetoed, panel.status.text[:100]))
                    self.view.cancel()
                    if new:
                        window.cm_undo()
                    gui.settle()
                    self.assertEqual({s.dbbox().to_s() for s in shapes.each()}, old)
                    self.ed.guard.vetoed = False
                    panel.tick()
                rates[name, way] = exact
                print(f"RATE {name} {way}: exact {exact}/{COUNT} at {place:.3f} {rule}", flush=True)
                for miss in misses[:3]:
                    print("  MISS", miss)
            self.doCleanups()
        for name, found in rates.items():
            with self.subTest(case=name):
                self.assertGreaterEqual(found, GOAL * COUNT)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(["test_moves", "test_boxes"], RoleBorders)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Role borders failed")
