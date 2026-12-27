# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic GC routes and Partial well edits against TR-1um run.drc."""
from collections import Counter
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import pya
from penguin import editor, reports, schematic_tr1um, ui, verify
from penguin.physical import Physical
from penguin.tr1um import TR1UM


B, R = pya.Box, pya.Region
WELL = B(0, 0, 80000, 80000)
ACTIVE = B(25000, 25000, 55000, 55000)
RULES = {"GA.CX", "GA.AN", "GA.AP", "GC.GR", "GC.S1", "AC.WC", "AN.WC", "WN.AN", "WN.AP"}
# One path and two distinct rectangles with precisely the same outline.
BEND = pya.Path([pya.Point(0, 11100), pya.Point(71100, 11100), pya.Point(71100, 70000)], 2200)
LEGS = B(0, 10000, 72200, 12200), B(70000, 12200, 72200, 70000)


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


def official(top, folder, rules=RULES):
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
        if rule in rules:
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

    def test_ac_inside_a_bend(self):
        """#612 Compare new AC.GC edges, including those far from both legs of a GC path."""
        def check(existing, added, old, new):
            ly, top = fixture(("AC", ACTIVE), *existing)
            before = Physical(top, [])
            preview = before.local_drc({"GC": R(added)})
            insert(top, "GC", added)
            after = Physical(top, [])

            def edges(issues):
                return [v for v in issues if v.rule == "AC.GC"]

            self.assertEqual(len(edges(before.report(True))), old)
            delta = edges(after.violations_since(before, True))
            self.assertEqual(len(delta), new)
            self.assertCountEqual(edges(preview), delta, str(added))

        bend = BEND
        check([], bend, 0, 4)
        check([("AC", ACTIVE.moved(100000, 0))], bend, 0, 4)
        check([("GR", ACTIVE.enlarged(1400))], bend, 0, 4)
        check([], B(0, 10000, 70000, 12200), 0, 0)
        check([], next((R(ACTIVE.enlarged(8000)) - R(ACTIVE.enlarged(5000))).each()), 0, 4)
        plate = ACTIVE.enlarged(1400)
        extension = B(plate.right, 35000, 70000, 37200)
        check([("GC", plate)], extension, 0, 1)
        perforated = next((R(plate) - R(B(35000, 35000, 45000, 45000))).each())
        check([("GC", perforated)], extension, 0, 1)

        for margin in (1399, 1400, 1401):
            with self.subTest(margin=margin):
                plate = ACTIVE.enlarged(margin)
                check([("GC", plate)], bend, 0 if margin == 1400 else 4, 0)
                # GC on the opposite side can already put all four edges in scope.
                side = B(ACTIVE.right + margin, 18000, 64000, 62000)
                old = 4 if margin <= 1400 else 0
                check([("GC", side)], bend, old, 4 - old)
                check([("GC", side)], B(16000, 18000, ACTIVE.left - margin, 62000), old, 0)

        # Both ends continue beyond the bridge's halo. Connecting them
        # brings the AC into scope, while a gap of just one DBU does not.
        arms = [("GC", B(0, 10000, 60000, 12200)), ("GC", B(60000, 10000, 70000, 12200)),
                ("GC", B(70000, 20000, 72200, 24000)), ("GC", B(70000, 24000, 72200, 70000))]
        for overlap in (-1, 0, 1):
            with self.subTest(overlap=overlap):
                check(arms, B(70000, 10000, 72200, 20000 + overlap), 0, 0 if overlap < 0 else 4)

    def test_same_outline_new_edges(self):
        """#621 Old merged edges must not cancel new per-shape edges, even in the same place."""
        ly, top = fixture()
        expected = Counter()
        for i, layer in enumerate(("GC", "AN")):
            rule = "AC." + layer
            for j in range(2):
                # Separate sites for split only and split plus a path, in one official run.
                offset = pya.Trans(120000 * (2*i + j), 0)
                insert(top, "AC", ACTIVE.transformed(offset))
                for leg in LEGS:
                    insert(top, layer, leg.transformed(offset))
                if not j:
                    continue
                before = Physical(top, [])
                path = BEND.transformed(offset)
                trial = {layer: R(path)}
                old = before.report(True)
                with before.alternatives(layer):
                    preview = before.local_drc(trial)
                    self.assertEqual([v.rule for v in preview], [rule] * 4)
                    self.assertFalse(before.local_drc({layer: R(LEGS[0].transformed(offset))}))
                    self.assertEqual(before.local_drc(trial), preview)
                for v in preview:
                    expected[v.rule, False, v.box] += 1
                shape = insert(top, layer, path)
                after = Physical(top, [])
                self.assertTrue((before.layers[layer] ^ after.layers[layer]).is_empty())
                self.assertFalse(after.same_inputs(before))
                after.take_checks(before)
                self.assertEqual(after.report(True), old)
                self.assertEqual(after.violations_since(before), preview)
                # The post-edit display asks about completion without any previous state.
                self.assertTrue(all(after._awaits(v, None, True) for v in preview))
                for undo in (False, True):
                    self.assertEqual(after.new_issues(before, True, all_blocking=True, undo=undo), preview)
                    self.assertFalse(after.new_issues(before, False, undo=undo))
                self.assertFalse(after.local_drc(trial))
                shape.delete()
                fixed = Physical(top, [])
                self.assertFalse(fixed.violations_since(after))
                self.assertTrue(fixed.same_inputs(before))
                insert(top, layer, path)
                self.assertEqual(Physical(top, []).violations_since(fixed), preview)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(tempfile.mkdtemp(prefix="edges-", dir=os.environ.get("PENGUIN_RESULTS", temp)))
            self.assertEqual(official(top, folder, {"AC.GC", "AC.AN"}), expected)

    def test_shape_baseline(self):
        """A linked or unlinked child changes partition, but neither transform nor covered area."""
        def binding(inst):
            return "child"

        for layer in ("GC", "AN"):
            ly, top = fixture()
            child = ly.create_cell("CHILD")
            top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(1, True, -8000, 18000)))
            for leg in LEGS:
                insert(child, layer, leg)
            shapes = child.shapes(ly.layer(*TR1UM.layers[layer]))

            def snapshot():
                return Physical(top, []), Physical(top, []).capture_placements(top, binding)

            def matches(pair, wanted):
                for state, linked in zip(pair, (None, binding)):
                    self.assertEqual(state.matches(top, [], linked), wanted)
                    if not wanted:
                        self.assertFalse(state.matches(top, [], linked, identities=True))

            bare = snapshot()
            ac = insert(child, "AC", ACTIVE)
            matches(bare, False)
            split = snapshot()
            first = {"AC": split[0].layers["AC"]}
            self.assertEqual([v for v in bare[0].local_drc(first) if v.rule == "AC." + layer],
                             [v for v in split[0].new_issues(bare[0], True) if v.rule == "AC." + layer])
            shapes.clear()
            for leg in reversed(LEGS):
                insert(child, layer, leg)
            matches(split, True)
            self.assertTrue(Physical(top, []).same_inputs(split[0]))
            shapes.clear()
            insert(child, layer, BEND)
            matches(split, False)
            single = snapshot()
            matches(single, True)
            self.assertEqual([v.rule for v in single[0].new_issues(split[0], True)], ["AC." + layer] * 4)
            ac.delete()
            matches(single, False)
            self.assertFalse(any(v.rule == "AC." + layer for v in Physical(top, []).new_issues(single[0], True)))

    def test_partition_history(self):
        """The split state is between two edits. Both neighbours add the same four errors."""
        window = ui.panel.window
        for layer, far in (("GC", None), ("AN", None), ("GC", "GC"), ("AN", "AN"), ("GC", "AC"), ("AN", "AC")):
            cv = window.create_layout(TR1UM.name, 1)
            self.addCleanup(window.close_current_view)
            top = cv.layout().create_cell("CAP")
            cv.cell = top
            insert(top, "AC", ACTIVE)
            for leg in LEGS:
                insert(top, layer, leg)
            extra = insert(top, layer, BEND)
            ed = ui.panel.add_editor(window.current_view(), top)
            ed.mode = "Notify"
            ed.view.clear_transactions()
            original = verify.revision(top)
            ed.view.transaction("Remove overlay")
            extra.delete()
            if far:
                insert(top, far, ACTIVE.moved(200000, 0))
            ed.view.commit()
            split = verify.revision(top)
            self.assertNotEqual(original, split)
            if far:
                # A different incomplete capacitor does not explain the new edges here.
                ed.mode = "Enforce"
                if far == "AC":
                    ed.view.transaction("Start another capacitor")
                    insert(top, far, ACTIVE.moved(300000, 0))
                    ed.view.commit()
                    self.assertNotEqual(verify.revision(top), split)
                    window.cm_undo()
                    self.assertEqual(verify.revision(top), split)
                ed.view.transaction("Overlay and add another shape")
                insert(top, layer, BEND)
                insert(top, far, ACTIVE.moved(300000, 0))
                ed.view.commit()
                self.assertIn("AC." + layer, ed.rejected)
                self.assertEqual(verify.revision(top), split)
                ed.mode = "Notify"
            ed.view.transaction("Replace legs")
            top.shapes(cv.layout().layer(*TR1UM.layers[layer])).clear()
            insert(top, layer, BEND)
            if far:
                insert(top, far, ACTIVE.moved(300000, 0))
            ed.view.commit()
            single = verify.revision(top)
            self.assertNotEqual(single, split)
            window.cm_undo()
            ed.mode = "Enforce"
            for go, back, destination in ((window.cm_undo, window.cm_redo, original),
                                          (window.cm_redo, window.cm_undo, single)):
                for _ in range(2):
                    go()
                    self.assertIn("AC." + layer, ed.rejected)
                    self.assertEqual(verify.revision(top), split)
                    self.assertTrue(window.manager().has_undo() and window.manager().has_redo())
                ed.mode = editor.WHILE_DRAWING
                go()
                self.assertEqual(verify.revision(top), destination)
                ed.mode = "Enforce"
                back()
                self.assertEqual(verify.revision(top), split)
                self.assertTrue(window.manager().has_undo() and window.manager().has_redo())
            self.doCleanups()

    def test_other_shape_in_search(self):
        """Another shape can reach the same search box, even from the opposite side of the AC."""
        around = pya.Path([pya.Point(-10000, 20000), pya.Point(-10000, 82000), pya.Point(62000, 82000)], 2200)
        for layer, distance in (("GC", 1400), ("AN", 2800)):
            side = B(20000, 18000, ACTIVE.left - distance, 62000)
            for other, count in ((side, 3 if layer == "AN" else 4), (around, 4)):
                ly, top = fixture(("AC", ACTIVE), (layer, LEGS[0]), (layer, LEGS[1]))
                split = Physical(top, [])
                insert(top, layer, BEND)
                insert(top, layer, other)
                overlay = Physical(top, [])
                new = [v for v in overlay.new_issues(split, True, undo=True) if v.rule == "AC." + layer]
                self.assertEqual(len(new), count)
                self.assertEqual(overlay.lasting(new, split, undo=True), new)

    def test_return_to_unfinished_ring(self):
        """The last side can still be undone. This changes the mask, not just its partition."""
        window = ui.panel.window
        cv = window.create_layout(TR1UM.name, 1)
        self.addCleanup(window.close_current_view)
        top = cv.layout().create_cell("CAP")
        cv.cell = top
        insert(top, "WN", WELL)
        insert(top, "AC", ACTIVE)
        for box in (B(20000, 20000, 60000, 22200), B(20000, 22200, 22200, 57800),
                    B(57800, 22200, 60000, 57800)):
            insert(top, "AN", box)
        ed = ui.panel.add_editor(window.current_view(), top)
        ed.mode = "Enforce"
        ed.view.clear_transactions()
        before = verify.revision(top)
        ed.view.transaction("Close ring")
        insert(top, "AN", B(20000, 57800, 60000, 60000))
        ed.view.commit()
        closed = verify.revision(top)
        self.assertNotEqual(closed, before)
        window.cm_undo()
        self.assertEqual(verify.revision(top), before)
        ed.refresh()
        self.assertIn("AC.AN", [v.rule for v in ed.issues])
        window.cm_redo()
        self.assertEqual(verify.revision(top), closed)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CapacitorClearance)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Capacitor clearance failed")
