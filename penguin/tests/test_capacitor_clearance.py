# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic GC routes and Partial well edits against TR-1um run.drc."""
from collections import Counter
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import pya
from penguin import reports, schematic_tr1um
from penguin.physical import Physical
from penguin.tr1um import TR1UM


B, R = pya.Box, pya.Region
WELL = B(0, 0, 80000, 80000)
ACTIVE = B(25000, 25000, 55000, 55000)
RULES = {"GA.CX", "GA.AN", "GA.AP", "GC.GR", "GC.S1", "AC.WC", "AN.WC", "WN.AN", "WN.AP"}


def insert(top, layer, shape):
    spec = TR1UM.layers[layer]
    return top.shapes(top.layout().layer(*spec)).insert(shape)


def fixture(*shapes):
    ly = pya.Layout()
    ly.dbu = 0.001
    top = ly.create_cell("CAP")
    for layer, shape in shapes:
        insert(top, layer, shape)
    return ly, top


def markers(issues):
    return Counter((v.rule, "overlap" in v.message, v.box) for v in issues if v.rule in RULES)


def official(top, folder):
    gds, report = folder / "cap.gds", folder / "cap.lyrdb"
    top.write(str(gds))
    deck = Path(os.environ["PDK_ROOT"]) / TR1UM.name / TR1UM.drc_deck
    env = os.environ.copy()
    env.pop("DYLD_LIBRARY_PATH", None)
    env.pop("LD_LIBRARY_PATH", None)
    env.pop("KLAYOUT_PYTHONPATH", None)
    with (folder / "drc.log").open("wb") as log:
        subprocess.run(["klayout", "-b", "-r", str(deck), "-rd", f"input={gds}",
                        "-rd", f"report={report}"], cwd=folder, env=env,
                       stdout=log, stderr=subprocess.STDOUT, timeout=60, check=True)
    db = pya.ReportDatabase("DRC")
    db.load(str(report))
    result = Counter()
    for item in db.each_item():
        name = db.category_by_id(item.category_id()).name()
        rule = name.partition(":")[0]
        if rule in RULES:
            box = B()
            for value in item.each_value():
                for geom in reports._geometry(value):
                    obj = geom.to_itype(top.layout().dbu)
                    box += obj if isinstance(obj, B) else obj.bbox()
            result[rule, "overlap" in name, box] += 1
    return result


class CapacitorClearance(unittest.TestCase):
    def test_deck_and_route(self):
        ly, top = fixture()
        lib = pya.Library.library_by_name(TR1UM.name, TR1UM.name) or pya.Library.library_by_name(TR1UM.name)
        cap = schematic_tr1um.wrapper(ly, lib, dict(model="F_CSIO", w=28.5, l=28.5))
        edge = Physical(cap, []).layers["WN"].bbox().right
        labels = top.shapes(ly.layer(*TR1UM.labels["M1"]))
        top.insert(pya.CellInstArray(cap.cell_index(), pya.Trans()))
        labels.insert(pya.Text("C", 0, 0))
        self.assertEqual(Physical(top, []).report(True), [])

        # Reach the well from a contacted, bound stub. The AC is outside
        # the routing halo, so the preview needs the whole capacitor.
        x = 40000
        insert(top, "GC", B(x-1500, -1500, x+1500, 1500))
        insert(top, "CO", B(x-500, -500, x+500, 500))
        insert(top, "M1", B(x-1500, -1500, x+1500, 1500))
        labels.insert(pya.Text("N", x, 0))
        pins = [("N", "GC", pya.Point(x, 0))]
        before = Physical(top, pins)
        self.assertEqual(before.report(True), [])
        for gap in (1450, 1500, 1550, 0, -50):
            route = B(edge + gap, -1500, x, 1500)
            trial = {"GC": R(route)}
            preview = before.check("N", trial)
            shape = insert(top, "GC", route)
            current = Physical(top, pins)
            self.assertEqual([v.rule for v in preview], ["GA.CX"] if gap < 1500 else [])
            self.assertEqual(preview, current.violations_since(before))
            self.assertEqual(preview, current.report(True))
            self.assertIn("SHORT", {v.rule for v in before.check("OTHER", trial, drc=False)})
            shape.delete()

        # Compare adjacent rules as well as GA.CX in a single flat report.
        # The isolated GR/GC probes are intentionally incomplete devices.
        for i, layer in enumerate(("GC", "GR")):
            for j, gap in enumerate((1450, 1499, 1500, 1501, 1550, 0, -50, -5000)):
                y = 100000 * (1 + i * 8 + j)
                insert(top, "WN", WELL.moved(0, y))
                insert(top, "AC", ACTIVE.moved(0, y))
                insert(top, layer, B(-gap-3000, y+30000, -gap, y+35000))
        for i, (layer, distance) in enumerate((("AN", 400), ("AP", 400), ("GR", 1200), ("GC", 1200))):
            for j, delta in enumerate((-50, 0, 50)):
                y = (3*i + j) * 50000
                insert(top, "GC", B(150000, y, 153000, y+3000))
                left = 153000 + distance + delta
                insert(top, layer, B(left, y, left+3000, y+3000))
        local = markers(Physical(top, []).report(True))
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(tempfile.mkdtemp(prefix="cap-", dir=os.environ.get("PENGUIN_RESULTS", temp)))
            expected = official(top, folder)
            print("TR-1um capacitor and adjacent markers", sum(expected.values()), folder)
            self.assertEqual(local, expected)
        self.assertEqual(Counter(rule for rule, overlap, box in local.elements()),
                         {"GA.CX": 10, "GA.AN": 1, "GA.AP": 1, "GC.GR": 1, "GC.S1": 1})

    def test_partial_limits_and_guard(self):
        for layer in ("GC", "GR"):
            other = B(-5000, 30000, -2000, 35000)
            ly, top = fixture(("AC", ACTIVE), (layer, other))
            well = insert(top, "WN", WELL)
            before = Physical(top, [])
            limits = before.process.partial_limits("WN", pya.Polygon(WELL))
            self.assertEqual([(d, mask.bbox()) for rule, d, mask in limits if rule == "GA.CX"], [(1500, other)])
            if layer == "GC":
                limits = before.process.partial_limits("GC", pya.Polygon(other))
                self.assertEqual([(d, mask.bbox()) for rule, d, mask in limits if rule == "GA.CX"], [(1500, WELL)])
            for gap in (1450, 1500, 1550, -50):
                well.box = B(gap-2000, 0, WELL.right, WELL.top)
                current = Physical(top, [])
                faults = current.violations_since(before)
                self.assertEqual([v.rule for v in faults if v.rule == "GA.CX"], ["GA.CX"] if gap < 1500 else [])
                self.assertEqual(current.violations_since(before, drc=False), [])

    def test_whole_merged_plate_and_well(self):
        a, b = B(24000, 24000, 40000, 56000), B(40000, 24000, 56000, 56000)
        ly, top = fixture(("WN", WELL), ("GC", a))
        ordinary = Physical(top, [])
        self.assertFalse(markers(ordinary.report(True)))
        ac = insert(top, "AC", ACTIVE)
        partial = Physical(top, [])
        self.assertEqual(markers(partial.violations_since(ordinary)), {("GA.CX", True, a): 1})
        insert(top, "GR", b)
        merged = Physical(top, [])
        self.assertEqual({v.rule for v in merged.report(True) if v.rule in RULES}, {"GC.GR"})
        self.assertFalse(any(rule == "GA.CX" for rule, _, _ in
                             merged.process.partial_limits("GC", pya.Polygon(a))))
        ac.box = B(-1000, 25000, 55000, 55000)
        self.assertNotIn("GA.CX", {v.rule for v in Physical(top, []).report(True)})

    def test_extension_of_a_distant_plate(self):
        # An extension within 1.45 µm of another WC is still part of the
        # original plate. Neither AC is within the cursor's routing halo.
        for layer in ("GC", "GR"):
            ly, top = fixture(("WN", WELL), ("AC", ACTIVE), ("WN", WELL.moved(100000, 0)),
                              ("AC", ACTIVE.moved(100000, 0)), (layer, ACTIVE.enlarged(1000)),
                              ("GC", B(56000, 30000, 87000, 35000)))
            before = Physical(top, [("N", "GC", pya.Point(86000, 32000))])
            route = B(85000, 30000, 98550, 35000)
            self.assertFalse(markers(before.check("N", {"GC": R(route)}, provisional=True)))
            insert(top, "GC", route)
            self.assertNotIn("GA.CX", {v.rule for v in Physical(top, []).report(True)})


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CapacitorClearance)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Capacitor clearance failed")
