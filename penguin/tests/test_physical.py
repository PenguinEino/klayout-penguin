# SPDX-License-Identifier: GPL-3.0-or-later
"""Run with klayout -zz -r penguin/tests/test_physical.py or directly in Python."""
from pathlib import Path
import random
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin.physical import Anchor, Physical, LAYERS, pya

Point = pya.Point
Box = pya.Box
Region = pya.Region


def rect(*coords):
    return Region(Box(*coords))


def rules(issues):
    return {issue.rule for issue in issues}


class TestPhysical(unittest.TestCase):
    def setUp(self):
        self.layout = pya.Layout()
        self.layout.dbu = 0.001
        self.top = self.layout.create_cell("TOP")
        self.anchors = []

    def add(self, layer, box, net=None):
        self.top.shapes(self.layout.layer(*LAYERS[layer])).insert(box)
        if net:
            self.anchors.append(Anchor(net, layer, box.center()))

    def physical(self):
        return Physical(self.top, self.anchors)

    def test_empty_and_unowned(self):
        self.add("M1", Box(0, 0, 2000, 2000))
        x = self.physical()
        self.assertFalse(x.has_conductor("M1", Point(2500, 50)))
        self.assertTrue(x.has_conductor("M1", Point(100, 50)))
        self.assertEqual(x.probe("M1", Point(100, 50)), set())
        self.assertEqual(x.region("", "M1").area(), 4000000)
        self.assertEqual(x.check("Y", {"M1": rect(5000, 0, 7000, 2000)}), [])
        issue, = x.check("Y", {"M1": rect(2000, 0, 4000, 2000)})
        self.assertEqual(issue.rule, "UNKNOWN")
        self.assertTrue(issue.blocking)
        self.assertEqual(rules(x.check("Y", {})), {"EMPTY"})
        self.assertEqual(rules(x.check("Y", {"AN": rect(0, 0, 1, 1)})), {"UNSUPPORTED"})

    def test_hierarchical_via_and_no_write(self):
        child = self.layout.create_cell("CHILD")
        for layer, region in self.physical().via(Point(0, 0)).items():
            child.shapes(self.layout.layer(*LAYERS[layer])).insert(region)
        self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(1, False, 10000, 0)))
        self.add("M1", Box(0, -1000, 10000, 1000), "GND")
        x = self.physical()
        self.assertEqual(x.probe("M2", Point(10000, 0)), {"GND"})
        self.assertEqual(x.region("GND", "M2").bbox(), Box(8300, -1700, 11700, 1700))
        self.assertEqual(x.report(True), [])
        self.assertEqual(x.check("Y", {"M2": rect(0, -6000, 3000, 6000)}), [])
        self.assertIn("SHORT", rules(x.check("Y", {"M2": rect(8000, -6000, 11000, 6000)})))
        self.assertIn("SHORT", rules(x.check("Y", x.via(Point(1000, 0)), drc=False)))
        self.assertFalse(x.has_conductor("M2", Point(1000, 0)))
        self.assertTrue(self.top.shapes(self.layout.layer(*LAYERS["M2"])).is_empty())

    def test_short_in_middle_and_touching_corner(self):
        self.add("M1", Box(0, 0, 2000, 2000), "Y")
        self.add("M1", Box(10000, 0, 12000, 2000), "Y")
        self.add("M1", Box(5000, -1000, 7000, 30000), "GND")
        x = self.physical()
        self.assertEqual(rules(x.report()), {"OPEN"})
        self.assertEqual(x.flightlines(), [("Y", Point(2000, 1000), Point(10000, 1000))])
        for route in [rect(1000, 0, 11000, 2000), rect(3000, -3000, 5000, -1000)]:
            issue, = x.check("Y", {"M1": route}, drc=False)
            self.assertEqual(issue.nets, ("GND", "Y"))
            self.assertTrue(issue.blocking)
        self.add("M1", Box(1000, 0, 11000, 2000))
        merged = self.physical()
        self.assertEqual(merged.probe("M1", Point(200, 200)), {"Y", "GND"})
        self.assertEqual(rules(merged.report()), {"SHORT"})
        self.assertEqual(merged.flightlines(), [])
        self.assertIn("SHORT", rules(merged.check("Y", {"M1": rect(0, 0, 2000, 4000)})))

    def test_missing_anchor_and_connected_groups(self):
        for x in (0, 8000, 20000, 30000):
            self.add("M1", Box(x, 0, x+2000, 2000), "Y")
        self.anchors.append(Anchor("Y", "M1", Point(500, 1000)))
        self.anchors.append(Anchor("B", "M1", Point(50000, 1000)))
        x = self.physical()
        self.assertEqual(rules(x.report()), {"MISSING", "OPEN"})
        self.assertEqual(len(x.flightlines("Y")), 3)
        self.assertEqual(len(x.flightlines("B")), 0)
        self.assertEqual(rules(x.check("Y", {"M1": rect(49000, 0, 51000, 2000)})), {"SHORT"})

    def test_occurrence_numbers_never_hide_a_new_net(self):
        box = pya.Box(0, 0, 4000, 4000)
        self.top.shapes(self.layout.layer(*LAYERS["M1"])).insert(box)
        points = pya.Point(500, 500), pya.Point(3500, 3500)

        def state(*nets):
            return Physical(self.top, [Anchor(net, "M1", p, "wire") for net, p in zip(nets, points)])

        # Renumbered occurrences keep their nets apart or together.
        self.assertTrue(state("A[1]/X", "A[0]/X").same_inputs(
            state("A[0]/X", "A[1]/X"), ignore_anchor_order=True))
        self.assertTrue(state("A[1]/X", "A[1]/X").same_inputs(
            state("A[0]/X", "A[0]/X"), ignore_anchor_order=True))
        # Splitting one net into two adds a short.
        split = state("A[0]/X", "A[1]/X")
        self.assertIn("SHORT", [v.rule for v in split.report(False)])
        self.assertFalse(split.same_inputs(state("A[0]/X", "A[0]/X"), ignore_anchor_order=True))
        self.assertFalse(state("A[0]/X", "B[0]/X").same_inputs(
            state("A[0]/X", "A[1]/X"), ignore_anchor_order=True))

    def test_mos_terminals_and_substrate(self):
        self.add("AN", Box(-3300, -1700, 3300, 1700))
        self.add("GC", Box(-500, -5000, 500, 5000), "G")
        for k in ("M1", "GC"):
            self.add(k, Box(-1300, 3700, 1300, 6300))
        self.add("CO", Box(-500, 4500, 500, 5500))
        self.top.shapes(self.layout.layer(48, 0)).insert(pya.Text("G", 0, 5000))
        for x, net in ((-2000, "S"), (2000, "D")):
            self.add("CO", Box(x-500, -500, x+500, 500))
            self.add("M1", Box(x-1300, -1300, x+1300, 1300), net)
        for x in (20000, 40000):
            self.add("AP", Box(x-2000, -2000, x+2000, 2000))
            self.add("CO", Box(x-500, -500, x+500, 500))
            self.add("M1", Box(x-1300, -1300, x+1300, 1300), "GND" if x==20000 else None)
        x = self.physical()
        self.assertEqual(x.probe("AN", Point(-1000, 0)), {"S"})
        self.assertEqual(x.probe("AN", Point(1000, 0)), {"D"})
        self.assertEqual(x.probe("GC", Point(0, 0)), {"G"})
        self.assertEqual(x.probe("M1", Point(40000, 0)), {"GND"})
        self.assertEqual(x.report(True), [])
        self.assertIn("UNSUPPORTED", rules(x.check("G", {"GC": rect(0, 0, 1000, 1000)})))
        self.assertIn("SHORT", rules(x.check("S", x.contact(Point(0, 6000)))))

    def test_drc_and_snap(self):
        self.add("M1", Box(0, 0, 4000, 4000), "A")
        self.add("M1", Box(-3000, 0, -2950, 4000), "B")  # unrelated existing violation
        x = self.physical()
        self.assertEqual(x.snap("Y", "M1", Point(5300, 1000), 100), Point(5400, 1000))
        self.assertEqual(x.snap("Y", "M1", Point(6200, 1000), 100, 900), Point(6300, 1000))
        self.assertEqual(x.snap("A", "M1", Point(5300, 1000), 100), Point(5300, 1000))
        self.assertEqual(x.check("Y", {"M1": rect(5400, 0, 7400, 2000)}), [])
        self.assertEqual(x.check("A", {"M1": rect(4000, 0, 4500, 2000)}), [])
        near = {"M1": rect(5350, 0, 7001, 2000)}
        self.assertEqual(rules(x.check("Y", near)), {"M1.S1", "M1.W1", "ERR01"})
        self.assertEqual(x.check("Y", near, drc=False), [])
        self.assertFalse(any(v.blocking for v in x.check("Y", near)))

    def test_wide_metal(self):
        self.add("M1", Box(0, 0, 15000, 15000), "A")
        x = self.physical()
        self.assertEqual(rules(x.check("Y", {"M1": rect(16500, 0, 18500, 2000)})), {"M1.SW"})
        self.assertEqual(x.snap("Y", "M1", Point(16900, 1000), 150), Point(17000, 1000))
        self.assertIn("M2.W3", rules(x.check("Y", {"M2": rect(0, 0, 50000, 50000)})))

    def test_via_rules(self):
        x = self.physical()
        self.assertEqual(x.check("Y", x.via(Point(0, 0))), [])
        self.assertEqual(rules(x.check("Y", x.contact(Point(0, 0)))), {"GC.ANT"})
        illegal = x.via(Point(0, 0))
        illegal["M2"] = rect(-1500, -1500, 1500, 1500)
        self.assertEqual(rules(x.check("Y", illegal)), {"M2.V1"})
        illegal["V1"] = rect(-800, -800, 800, 800)
        self.assertIn("V1.W1", rules(x.check("Y", illegal)))
        self.add("GC", Box(1500, -2000, 2500, 2000), "A")
        self.assertEqual(rules(self.physical().check("Y", x.via(Point(0, 0)))), {"V1.GA"})

    def test_contact_area_and_unsupported_device(self):
        self.add("CO", Box(0, 0, 1000, 1500))
        self.add("M1", Box(-800, -800, 1800, 2300), "B")
        self.add("AR", Box(-800, -800, 1800, 2300))
        x = self.physical()
        self.assertIn("M1.CL", rules(x.report(True)))
        issue, = x.check("B", {"CO": rect(0, 0, 1000, 1500)}, drc=False)
        self.assertEqual(issue.rule, "UNSUPPORTED")

    def test_live_comparison_preserves_coverage_and_wire_identity(self):
        left, right = Box(0, 0, 4000, 2000), Box(6000, 0, 10000, 2000)
        shapes = self.top.shapes(self.layout.layer(*LAYERS["M1"]))
        shapes.insert(left)
        shapes.insert(right)
        before = self.physical()
        self.assertTrue(before.matches(self.top, [], identities=True))

        # Same record count, but a duplicate cannot replace a missing island.
        shapes.clear()
        shapes.insert(left)
        shapes.insert(left)
        self.assertFalse(before.matches(self.top, []))
        self.assertFalse(before.same_inputs(self.physical()))

        # Equivalent coverage with a different decomposition still requires
        # the independent identity check at the start of an edit.
        shapes.clear()
        shapes.insert(right)
        shapes.insert(Box(0, 0, 2000, 2000))
        shapes.insert(Box(2000, 0, 4000, 2000))
        self.assertTrue(before.matches(self.top, []))
        self.assertTrue(before.same_inputs(self.physical()))
        self.assertFalse(before.matches(self.top, [], identities=True))

    def test_repeated_definitions_are_read_again(self):
        leaf = self.layout.create_cell("LEAF")
        block = self.layout.create_cell("BLOCK")
        mask = leaf.shapes(self.layout.layer(*LAYERS["AN"]))
        wire = leaf.shapes(self.layout.layer(*LAYERS["M1"]))
        wire.insert(Box(0, 0, 8000, 2000))

        def opening(x):
            mask.clear()
            poly = pya.Polygon(Box(0, 0, 8000, 8000))
            poly.insert_hole(Box(x, 2000, x + 1000, 4000))
            mask.insert(poly)

        opening(2000)
        inner = block.insert(pya.CellInstArray(leaf.cell_index(), pya.Trans()))
        rows = self.top.insert(pya.CellInstArray(block.cell_index(), pya.Trans(),
                                                pya.Vector(15000, 0), pya.Vector(0, 17000), 3, 2))
        before = self.physical()
        for _ in range(2):
            self.assertTrue(before.matches(self.top, [], identities=True))
        self.assertIsNotNone(before._matched_tree)
        opening(3000)  # Same count, bounding box and area, even the routing is unchanged.
        self.assertFalse(before.matches(self.top, [], identities=True))
        opening(2000)
        self.assertTrue(before.matches(self.top, []))
        for transform in (pya.Trans(500, 0), pya.Trans(1, False, 8000, 0), pya.Trans(0, True, 0, 8000)):
            inner.trans = transform
            self.assertFalse(before.matches(self.top, []))
        inner.trans = pya.Trans()
        self.assertTrue(before.matches(self.top, []))
        rows.a = pya.Vector(16000, 0)
        self.assertFalse(before.matches(self.top, []))
        rows.a = pya.Vector(15000, 0)
        self.assertTrue(before.matches(self.top, []))
        wire.clear()
        wire.insert(Box(0, 0, 3000, 2000))
        wire.insert(Box(3000, 0, 8000, 2000))
        for _ in range(2):
            self.assertTrue(before.matches(self.top, []))
            self.assertFalse(before.matches(self.top, [], identities=True))
        inner.cplx_trans = pya.ICplxTrans(1, 30, False, 0, 0)
        rotated = self.physical()
        self.assertTrue(rotated.matches(self.top, []))
        self.assertIsNone(rotated._matched_tree)
        inner.cplx_trans = pya.ICplxTrans(1, 35, False, 0, 0)
        self.assertFalse(rotated.matches(self.top, []))

    def test_mask_hole_move_same_bounds_and_area(self):
        shapes = self.top.shapes(self.layout.layer(*LAYERS["AN"]))

        def mask(x):
            shapes.clear()
            poly = pya.Polygon(Box(0, 0, 10000, 10000))
            poly.insert_hole(Box(x, 2000, x + 2000, 4000))
            shapes.insert(poly)
            return self.physical()

        before = mask(2000)
        after = mask(3000)
        self.assertFalse(before.matches(self.top, []))
        self.assertFalse(after.same_inputs(before))
        # Only devices of a linked schematic are protected.
        self.assertEqual(after.violations_since(before, drc=False), [])

    def test_irregular_oasis_placements(self):
        """The third placement moves one DBU. A regular array beside it must not hide the move."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        def make(dx):
            layout = pya.Layout(True)
            top, leaf, row = (layout.create_cell(n) for n in ("TOP", "LEAF", "ROW"))
            layer = layout.layer(*LAYERS["AN"])
            leaf.shapes(layer).insert(Box(0, 0, 1000, 1000))
            row.shapes(layer).insert(Box(0, 0, 1300, 1000))
            for x, y in ((0, 0), (20000, 16000), (51000 + dx, 39000), (66000, 67000),
                         (91000, 155000), (169000, 175000), (224000, 230000)):
                top.insert(pya.CellInstArray(leaf.cell_index(), pya.Trans(x, y)))
            top.insert(pya.CellInstArray(row.cell_index(), pya.Trans(0, 500000),
                                         pya.Vector(16000, 0), pya.Vector(0, 53000), 4, 2))
            options = pya.SaveLayoutOptions()
            options.format, options.oasis_compression_level = "OASIS", 3
            filename = str(Path(directory.name) / f"row-{dx}.oas")
            layout.write(filename, options)
            return filename

        manager = pya.Manager()

        def read(filename, editable, copy):
            source = pya.Layout(editable)
            source.read(filename)
            if not copy:
                return source, source.cell("TOP")
            # Preserve the irregular array instead of expanding it on an editable read.
            layout = pya.Layout(True, manager)
            for i in range(source.cells()):
                layout.create_cell(source.cell(i).name)
            for i in range(source.cells()):
                cell = layout.cell(i)
                cell.shapes(layout.layer(*LAYERS["AN"])).insert(source.cell(i).shapes(source.layer(*LAYERS["AN"])))
                for inst in source.cell(i).each_inst():
                    cell.insert(inst.cell_inst)
            return (source, layout), layout.cell("TOP")

        same, moved = make(0), make(1)
        for editable, copy in ((False, False), (False, True), (True, False)):
            with self.subTest(editable=editable, copy=copy):
                layouts = [read(path, editable, copy) for path in (same, same, moved)]
                a, b, c = (cell for _, cell in layouts)
                self.assertTrue(any(i.is_regular_array() for i in a.each_inst()))
                irregular = any(not i.is_regular_array() and i.cell_inst.size() > 1 for i in a.each_inst())
                self.assertEqual(irregular, not editable)
                before = Physical(a, [])
                self.assertEqual((before.layers["AN"] ^ Physical(c, []).layers["AN"]).bbox(),
                                 Box(51000, 39000, 52001, 40000))
                for ids in (False, True):
                    self.assertTrue(before.matches(a, [], identities=ids))
                    self.assertTrue(before.matches(b, [], identities=ids))
                    self.assertFalse(before.matches(c, [], identities=ids))
                    self.assertEqual(before._matched_tree is None, irregular)
                if copy:
                    def group(cell):
                        return next(i for i in cell.each_inst() if i.cell.name == "LEAF")

                    manager.transaction("Move one member of an irregular array")
                    group(a).cell_inst = group(c).cell_inst
                    manager.commit()
                    for action, same_place in ((None, False), (manager.undo, True),
                                               (manager.redo, False), (manager.undo, True)):
                        if action:
                            action()
                        actual = Region(a.begin_shapes_rec(a.layout().layer(*LAYERS["AN"])))
                        self.assertEqual((before.layers["AN"] ^ actual).area(), 0 if same_place else 2000)
                        for ids in (False, True):
                            self.assertEqual(before.matches(a, [], identities=ids), same_place)

    def test_guard_stock_edit_and_label_binding(self):
        self.add("M1", Box(0, 0, 2000, 2000), "A")
        self.add("M1", Box(5000, 0, 7000, 2000))
        previous = self.physical()
        self.add("M1", Box(2000, 0, 5000, 2000))
        new = self.physical()
        self.assertEqual(new.violations_since(previous), [])
        self.assertEqual(new.probe("M1", Point(6000, 1000)), {"A"})
        self.assertFalse(previous.probe("M1", Point(6000, 1000)))
        self.anchors.append(Anchor("A", "M1", Point(6000, 1000), "new label"))
        self.assertEqual(self.physical().violations_since(previous), [])
        self.anchors[-1] = Anchor("B", "M1", Point(6000, 1000), "new label")
        self.assertIn("SHORT", rules(self.physical().violations_since(previous, drc=False)))

    def test_guard_new_wire_and_rule_modes(self):
        self.add("M1", Box(0, 0, 500, 500), "A")  # unrelated violation
        before = self.physical()
        self.add("M1", Box(5000, 0, 7000, 1000))
        after = self.physical()
        self.assertEqual(rules(after.violations_since(before)), {"M1.W1"})
        self.anchors.append(Anchor("B", "M1", Point(6000, 500)))
        self.assertEqual(self.physical().violations_since(before, drc=False), [])
        self.assertEqual(rules(self.physical().violations_since(before)), {"M1.W1"})
        self.assertEqual(self.physical().violations_since(after), [])

    def test_guard_channel_change_and_lost_anchor(self):
        self.add("AN", Box(0, 0, 6000, 6000))
        self.add("M1", Box(-6000, 0, -4000, 2000), "A")
        before = self.physical()
        self.add("GC", Box(2500, -1200, 3500, 7000), "B")
        for k in ("M1", "GC"):
            self.add(k, Box(1700, 6700, 4300, 9300))
        self.add("CO", Box(2500, 7500, 3500, 8500))
        self.top.shapes(self.layout.layer(48, 0)).insert(pya.Text("B", 3000, 8000))
        self.add("WN", Box(16000, 0, 30000, 15000))
        self.assertEqual(self.physical().violations_since(before), [])
        self.assertEqual(self.physical().violations_since(before, allow_device_moves=True), [])
        self.top.shapes(self.layout.layer(13, 0)).clear()
        self.assertIn("INVALID", rules(self.physical().violations_since(before, drc=False)))

    def test_scaled_dbu(self):
        self.layout.dbu = 0.005
        x = self.physical()
        self.assertEqual(x.grid, 10)
        self.assertEqual(x.rules["M1"].width, 360)
        self.assertEqual(x.check("Y", x.via(Point(0, 0))), [])

    def test_notch_and_minimum_corner_area(self):
        for delta in (-50, 0, 50):
            for layer, gap in (("M1", 1400), ("M2", 2000), ("WN", 7000)):
                reg = rect(0, 0, 30000, 30000) - rect(10000, 10000, 10000 + gap + delta, 30000)
                shapes = self.top.shapes(self.layout.layer(*LAYERS[layer]))
                shapes.insert(reg)
                faults = self.physical().report(True)
                code = "WN.N1" if layer == "WN" else layer + ".S1"
                self.assertEqual(code in rules(faults), delta < 0, (layer, delta))
                if delta < 0:
                    self.assertIn("notch", next(v for v in faults if v.rule == code).message)
                shapes.clear()

            # Cut one 0.5 µm² corner just below/at/above AR.XY.
            corner = 1000 + delta
            octagon = pya.Polygon([Point(0, corner), Point(0, 5000), Point(1000, 6000),
                                  Point(9000, 6000), Point(10000, 5000), Point(10000, 1000),
                                  Point(9000, 0), Point(1000, 0)])
            shapes = self.top.shapes(self.layout.layer(*LAYERS["AR"]))
            shapes.insert(octagon)
            trimmings = [v for v in self.physical().report(True) if v.rule == "AR.XY"]
            self.assertEqual(len(trimmings), int(delta < 0))
            if delta < 0:
                self.assertIn("0.475 < 0.5 µm²", trimmings[0].message)
            shapes.clear()

    def test_rule_boundaries_and_guidance(self):
        self.add("M1", Box(-5000, 0, 0, 5000), "VSS")
        x = self.physical()
        for offset in (-50, 0, 50):
            for layer in ("M1", "M2", "GC"):
                w = x.rules[layer].width + offset
                found = x.check("Y", {layer: rect(5000, 0, 5000+w, 5000)})
                self.assertEqual(layer + ".W1" in rules(found), offset < 0)
            found = x.check("Y", {"M1": rect(1400+offset, 0, 5000, 2000)})
            self.assertEqual("M1.S1" in rules(found), offset < 0)
            if offset < 0:
                self.assertIn("1.35 < 1.4 µm", found[0].message)
                self.assertIn("Separate by ≥ 0.05 µm", found[0].message)
            via = x.via(Point(10000, 0))
            via["M2"] = rect(8300, -1700, 11700 + offset, 1700)
            self.assertEqual("M2.V1" in rules(x.check("Y", via)), offset < 0)

        bad_angle = pya.Polygon([Point(5000, 0), Point(5000, 5000),
                                 Point(10000, 4000), Point(10000, 0)])
        problem, = [item for item in x.check("Y", {"M1": Region(bad_angle)}) if item.rule == "ERR03"]
        self.assertEqual(problem.rule, "ERR03")
        self.assertIn("11.310°", problem.message)
        self.assertEqual(problem.box, Box(5000, 4000, 10000, 5000))

    def test_seeded_edit_sequence_against_fresh_extraction(self):
        """Apply only legal edits. Compare each preview to a complete temporary layout."""
        rng = random.Random(14333)
        accepted = shorts = drc = 0
        for i in range(180):
            old = self.physical()
            net = rng.choice(("Y", "A", "VDD", "VSS"))
            layer = rng.choice(("M1", "M2"))
            start = Point(rng.randrange(-20, 21) * 1000, rng.randrange(-20, 21) * 1000)
            w = old.rules[layer].width + rng.choice((-50, 0, 0, 0, 1000))
            if i % 4 == 0:
                additions = old.via(start)
            elif i % 4 == 1:
                additions = {layer: rect(start.x, start.y, start.x + w, start.y + 6000)}
            else:
                bend = Point(start.x + rng.randint(3, 15)*1000, start.y)
                end = Point(bend.x, bend.y + rng.randint(3, 15)*1000)
                additions = {layer: Region(pya.Path([start, bend, end], w).polygon())}
            prediction = rules(old.check(net, additions))
            trial = self.layout.dup()
            top = trial.cell("TOP")
            anchors = self.anchors.copy()
            for k, region in additions.items():
                top.shapes(trial.layer(*LAYERS[k])).insert(region)
                if k != "V1":
                    anchors.append(Anchor(net, k, next(region.each()).point_hull(0), f"trial {i}"))
            actual = rules(Physical(top, anchors).report(True)) - {"OPEN"}
            self.assertEqual(prediction, actual, f"edit {i}: {net} {additions}")
            shorts += int("SHORT" in actual)
            drc += int(bool(actual - {"SHORT"}))
            if not actual:
                self.layout, self.top, self.anchors = trial, top, anchors
                accepted += 1
        self.assertGreater(min(accepted, shorts, drc), 10)
        print(f"Seed 14333, 180 edits: {accepted} legal, {shorts} short, {drc} DRC (overlap possible)")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestPhysical)
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        raise RuntimeError("Physical tests failed")
