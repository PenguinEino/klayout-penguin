# SPDX-License-Identifier: GPL-3.0-or-later
"""#404 The closest place where a moved device keeps every rule between the shapes that are drawn.

The table holds the center distances of the devices of a NAND2 inside their wells, measured with the
official deck. For the table and for random places of many devices, the official deck judges the
drawing: nothing between the two devices at this place, and one to four grid steps closer it names
the rule that the calculation names. This is the calculation, for the Move see test_device_place.
"""
# penguin: default devices
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

import pya

from penguin import device_snap, native_snap, schematic
from penguin.physical import Physical
from penguin.tr1um import TR1UM

UNIT, STEP = .001, 50
PCELLS = dict(
    PMOS=("fet_p", dict(w=10.2, l=1)), NMOS=("fet_n", dict(w=3.4, l=1)), NTAP=("cont_n", {}), PTAP=("cont_p", {}),
    DIODE_N=("diode_n", dict(x=5, y=5)), DIODE_P=("diode_p", dict(x=5, y=5)), POLY=("res_poly", dict(w=4, l=20)),
    DIFF=("res_diff", {}), CAP=("moscap", {}))
TABLE = [  # Two devices, their distance along x and along y in micron, and the rules that may decide.
    ("PMOS", "PMOS", 8.0, 13.8, "M1.S1", "GC.S1"), ("NMOS", "NMOS", 8.0, 7.0, "M1.S1", "GC.S1"),
    ("PMOS", "NMOS", 23.6, 23.8, "WN.AN", "WN.AN"), ("PMOS", "NTAP", 7.4, 9.2, "AP.AN", "AP.AN"),
    ("NMOS", "PTAP", 7.4, 5.8, "AP.AN", "AP.AN"), ("PMOS", "PTAP", 16.6, 18.4, "WN.AP", "WN.AP"),
    ("NMOS", "NTAP", 19.6, 18.0, "WN.AN", "WN.AN"), ("NTAP", "PTAP", 12.6, 12.6, "WN.AP", "WN.AP")]
BEFORE = [  # Without any well, the largest rule between the layers that are there.
    ("PMOS", "PMOS", 8.0, 13.8, "M1.S1", "GC.S1"), ("PMOS", "NMOS", 9.4, 10.4, "AP.AN", "GC.S1"),
    ("PMOS", "PTAP", 6.0, 8.0, "M1.S1", "GA.AP"), ("NTAP", "PTAP", 5.4, 5.4, "AP.AN", "AP.AN")]
SAME = {"AN.AP": "AP.AN"}  # The deck has both, for one distance.
WELLS = dict(PMOS=("AP", 7), NTAP=("AN", 5), DIODE_P=("AP", 7), DIFF=("AR", 10))
PITCH = 400000


def um(value):
    return round(value / UNIT)


class Scene:
    """Two devices in a layout of their own. The first one moves. The second one is at the origin.

    ``wells`` names the devices with a well of the needed size around them, or is a box around both.
    """

    def __init__(self, moved, still, home=(70, 70), wells="", nets=()):
        self.names = moved, still
        self.layout = pya.Layout()
        self.layout.dbu = UNIT
        self.layout.technology_name = "TR-1um"
        self.top = self.layout.create_cell("T")
        library = schematic._library()
        self.units = []
        for name, place in ((moved, home), (still, (0, 0))):
            kind, values = PCELLS[name]
            index = self.layout.add_pcell_variant(library, library.layout().pcell_id(kind), values)
            self.units.append(self.top.insert(pya.CellInstArray(index, pya.Trans(*map(um, place)))))
        self.home, self.carried, self.shapes = pya.Vector(*map(um, home)), pya.Region(), []
        well = self.top.shapes(self.index("WN"))
        if isinstance(wells, pya.Box):
            well.insert(wells)
        else:
            for name, unit, kind in zip(("moved", "still"), self.units, self.names):
                if name in wells:
                    layer, reach = WELLS[kind]
                    shape = well.insert(self.region(unit, layer).bbox().enlarged(um(reach)))
                    if name == "moved":
                        self.carried.insert(shape.box)
                        self.shapes.append(("WN", shape.polygon, None, hash(shape)))
        anchors = [(net, "WN", unit.trans.disp + pya.Point(), str(i)) for i, (unit, net) in enumerate(zip(self.units, nets))]
        self.ed = SimpleNamespace(
            top=self.top, base=Physical(self.top, anchors, TR1UM), dbu=UNIT, revision=0, stale=True,
            view=SimpleNamespace(box=lambda: pya.DBox(-100, -100, 100, 100)))
        self.devices = device_snap.Devices()

    def index(self, layer):
        return self.layout.layer(*TR1UM.layers[layer])

    def region(self, unit, layer):
        return pya.Region(unit.cell.begin_shapes_rec(self.index(layer))).transformed(unit.trans).merged()

    def nearest(self, x, y, reach=2.):
        """The closest place to (x, y) in micron: (displacement from the second device, limit by axis) or None."""
        at = pya.Point(um(x), um(y)) - self.home
        drag, steps = at - pya.Point(), (STEP, STEP)
        self.devices._read(self.ed, [device_snap.unit(self.units[0])], self.shapes)
        free = self.devices.free(self.ed, at, um(reach))
        if free is None:
            return None
        places = [native_snap.aligned(at, steps)]
        if not free.fits(at) or not free.fits(places[0]):
            places = device_snap.ways_out(free, at, drag, steps, um(reach))
        return places and (places[0] - pya.Point() + self.home, {
            axis: limit for axis in (0, 1) if (drag.x, drag.y)[axis]
            and (limit := device_snap.decides(free, places[0], axis, STEP))}) or None

    def drawn(self, at):
        """All shapes, with the first device at a place."""
        shift, moved = at - self.home, self.units[0]
        result = {}
        for layer in TR1UM.layers:
            mine = self.region(moved, layer) + (self.carried if layer == "WN" else pya.Region())
            fixed = self.region(self.units[1], layer) + (pya.Region(self.top.shapes(self.index(layer))) - self.carried
                                                         if layer == "WN" else pya.Region())
            result[layer] = mine.moved(shift) + fixed
        return result


def official(cases):
    """What the official deck finds in each of these drawings. All of them share one layout."""
    out = Path(tempfile.mkdtemp(prefix="limits-", dir=os.environ.get("PENGUIN_RESULTS")))
    layout = pya.Layout()
    layout.dbu = UNIT
    cell = layout.create_cell("LIMITS")
    wide = 40
    for i, shapes in enumerate(cases):
        for layer, region in shapes.items():
            cell.shapes(layout.layer(*TR1UM.layers[layer])).insert(region.merged().moved(i % wide * PITCH, i // wide * PITCH))
    layout.write(str(out / "input.gds"))
    env = {k: v for k, v in os.environ.items() if k not in ("DYLD_LIBRARY_PATH", "KLAYOUT_PYTHONPATH")}
    deck = Path(os.environ["PDK_ROOT"]) / TR1UM.name / TR1UM.drc_deck
    with (out / "drc.log").open("wb") as log:
        subprocess.run(["klayout", "-b", "-r", str(deck), "-rd", "input=input.gds", "-rd", "top_cell=LIMITS",
                        "-rd", "report=drc.lyrdb"], cwd=out, env=env, check=True, timeout=300, stdout=log, stderr=subprocess.STDOUT)
    report = pya.ReportDatabase("limits")
    report.load(str(out / "drc.lyrdb"))
    found = [set() for _ in cases]
    for item in report.each_item():
        rule = report.category_by_id(item.category_id()).name().strip("'").split(":")[0]
        for value in item.each_value():
            box = (value.polygon() if value.is_polygon() else value.edge_pair() if value.is_edge_pair()
                   else value.edge() if value.is_edge() else value.box()).bbox()
            middle = box.center() * (1 / UNIT)
            i = round(middle.x / PITCH) + round(middle.y / PITCH) * wide
            found[i].add(SAME.get(rule, rule))
    return found


class DeviceLimits(unittest.TestCase):
    maxDiff = None

    def decided(self, limits, axis):
        self.assertIn(axis, limits)
        return SAME.get(limits[axis].rule, limits[axis].rule)

    def beside(self, moved, still, wells, distances):
        """From all four sides, straight and sloped, a little too far away and too close."""
        for axis in (0, 1):
            distance, rule = distances[axis], distances[2 + axis]
            for sign in (1, -1):
                for straight in (True, False):
                    home = [40, 40]
                    if straight:
                        home[1 - axis] = 0
                    scene = Scene(moved, still, home, wells)
                    for off in (.6, -.3, .05 - dict(GA=.4, GC=1.2).get(rule[:2], 1.4)):
                        at = [0, 0]
                        at[axis] = sign * (distance + off)
                        with self.subTest(moved=moved, still=still, wells=wells, axis=axis, sign=sign, straight=straight, off=off):
                            place, limits = scene.nearest(*at)
                            want = distance if off < 0 else distance + off
                            self.assertAlmostEqual((place.x, place.y)[axis] * UNIT * sign, want, places=6)
                            self.assertEqual((place.x, place.y)[1 - axis], 0)
                            if off < 0:
                                self.assertEqual(self.decided(limits, axis), rule)

    def test_table(self):
        """With the wells: one around both that belong into one, or one that belongs to a device and moves with it."""
        both = pya.Box(um(-60), um(-60), um(60), um(60))
        for a, b, *distances in TABLE:
            for moved, still in {(a, b), (b, a)}:
                if (a in WELLS) == (b in WELLS):
                    self.beside(moved, still, both if a in WELLS else "", distances)
                else:
                    self.beside(moved, still, "moved" if moved in WELLS else "still", distances)

    def test_before(self):
        """Without wells."""
        for a, b, *distances in BEFORE:
            for moved, still in {(a, b), (b, a)}:
                self.beside(moved, still, "", distances)

    def test_neighbor_with_well(self):
        """A PMOS belongs into the well of the next one, or that well into its own. The outer spacing is no border."""
        for wells in ("still", "moved"):
            self.beside("PMOS", "PMOS", wells, TABLE[0][2:])

    def test_other_bulk(self):
        """With another bulk in the schematic, a PMOS stays outside of the well."""
        for nets, distance, rule in ((("A", "B"), 18.6, "WN.AP"), (("A", "A"), 8., "M1.S1"), (("A",), 8., "M1.S1")):
            with self.subTest(nets=nets):
                place, limits = Scene("PMOS", "PMOS", wells="still", nets=nets).nearest(distance - 1, 0)
                self.assertEqual((place.x, place.y), (um(distance), 0))
                self.assertEqual(self.decided(limits, 0), rule)

    def test_table_official(self):
        cases, labels = [], []
        both = pya.Box(um(-60), um(-60), um(60), um(60))
        for with_wells, table in ((True, TABLE), (False, BEFORE)):
            for a, b, *distances in table:
                wells = "" if not with_wells or not {a, b} & set(WELLS) else both if {a, b} <= set(WELLS) else "moved" if a in WELLS else "still"
                for axis in (0, 1):
                    scene = Scene(a, b, wells=wells)
                    for closer in (0, .05, -30):
                        at = [0, 0]
                        at[axis] = um(distances[axis] - closer)
                        cases.append(scene.drawn(pya.Vector(*at)))
                    labels.append((a, b, with_wells, axis, distances[2 + axis]))
        found = official(cases)
        for i, (*label, rule) in enumerate(labels):
            exact, closer, alone = found[3 * i:3 * i + 3]
            with self.subTest(pair=label):
                self.assertEqual(exact - alone, set())
                self.assertIn(rule, closer - alone)

    def test_random_official(self):
        """Many devices at random places around each other, also shifted and corner to corner, with and without wells."""
        rng, cases, labels = random.Random(404), [], []
        names = sorted(PCELLS)
        none = 0
        for moved in names:
            for still in names:
                for wells in ["", *(["still"] if still in WELLS else []), *(["moved"] if moved in WELLS else [])]:
                    scene = Scene(moved, still, (150, 150), wells)
                    sizes = [unit.cell.bbox() for unit in scene.units]
                    index = len(cases)
                    cases.append(scene.drawn(scene.home))
                    for _ in range(4):
                        side, sign = rng.randrange(2), rng.choice((-1, 1))
                        reach = [sum(v) / 2 * UNIT for v in zip(*((b.width(), b.height()) for b in sizes))]
                        # Beside the frames, mostly too close.
                        at = [rng.uniform(-r - 6, r + 6) for r in reach]
                        at[side] = sign * (reach[side] + rng.uniform(.2, 18 if wells else 5))
                        found = scene.nearest(*at, reach=30)
                        if found is None:
                            none += 1
                            continue
                        place, limits = found
                        entry = [index, len(cases), (moved, still, wells, place.x * UNIT, place.y * UNIT), []]
                        cases.append(scene.drawn(place))
                        for axis, limit in limits.items():
                            for way in (-1, 1):
                                for steps in (1, 4):
                                    shift = pya.Vector(0, way * steps * STEP) if axis else pya.Vector(way * steps * STEP, 0)
                                    entry[3].append((limit.rule, axis, len(cases)))
                                    cases.append(scene.drawn(place + shift))
                        labels.append(entry)
        found = official(cases)
        held = 0
        for alone, exact, label, further in labels:
            broken = found[exact] - found[alone]
            moved, still, wells, *_ = label
            alike = {moved, still} & set(WELLS) and (len({moved, still} & set(WELLS)) == 2 or moved == still or "CAP" in label)
            if alike and (wells or "CAP" in label):
                # One belongs into a well that is not drawn, and there is another well. It may lie at its edge or beside
                # it until the user has drawn more. The rules of contacts and roles then depend on that.
                broken = {r for r in broken if r[:2] == r[3:5] or r[2:4] == ".S" and r[4:].isdigit() or r in ("AP.AN", "WN.AN", "GA.AN", "GA.AP", "GC.GR")}
            with self.subTest(case=label):
                self.assertEqual(broken, set())
            for axis in (0, 1):
                tries = [(SAME.get(rule, rule), found[i] - found[alone]) for rule, a, i in further if a == axis]
                if tries:
                    held += 1
                    with self.subTest(case=label, axis=axis, tries=tries):
                        self.assertTrue(any(rule in rules for rule, rules in tries))
        print("LIMITS", len(labels), "places,", held, "held axes,", none, "without a place,", len(cases), "drawings", flush=True)
        self.assertGreater(held, 100)

    def test_inside_a_well(self):
        """The enclosure of a drawn well, and its edge from outside: nothing for a PMOS, the spacing for others."""
        for name, reach, half, outer in (("PMOS", 7, 3.3, None), ("NTAP", 5, 1.3, 10), ("NMOS", None, 3.3, 10), ("PTAP", 7, 1.3, 5)):
            scene = Scene(name, "PTAP", (150, 0))
            scene.top.shapes(scene.index("WN")).insert(pya.Box(um(20), um(-90), um(190), um(-30)))
            for border, sign in ((20 + (reach or 0) + half, 1), (20 - half - (outer or 0), -1)):
                held = reach if sign > 0 else outer
                for off in (.5, -.5):
                    with self.subTest(name=name, sign=sign, off=off):
                        found = scene.nearest(border + sign * off, -60)
                        if not held:
                            # An NMOS in the middle of a well lies on top of it.
                            self.assertEqual(found and found[1], None if sign > 0 else {})
                            continue
                        place, limits = found
                        self.assertAlmostEqual(place.x * UNIT, border + sign * max(off, 0), places=6)
                        if off < 0:
                            self.assertEqual(limits[0].space, um(held))

    def test_joined(self):
        """On top of something that it cannot join there is no place."""
        self.assertIsNone(Scene("NMOS", "NMOS").nearest(5.6, 0))  # Metal of two nets, as far as known.
        self.assertIsNone(Scene("NMOS", "PMOS", wells="still").nearest(9.4, 0))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DeviceLimits)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Device limits failed")
