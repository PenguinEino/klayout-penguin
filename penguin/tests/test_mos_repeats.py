# SPDX-License-Identifier: GPL-3.0-or-later
"""Ordinary TR-1um gate and contact rules on translated groups of complete polygons."""
from collections import Counter
from itertools import groupby
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin import tr1um
from penguin.physical import Physical, pya
from penguin.tech import Violation
from penguin.tr1um import LAYERS, TR1UM

B = pya.Box


def contact_runs(contacts):
    # KLayout's isolated_check can swap simultaneous CO.SM pairs even
    # between two full extractions. Keep each run in place and compare
    # every directed edge and occurrence before drc orders the markers.
    def spacing(v):
        return (v.rule, v.layer, v.kind) == ("CO.SM", "CO", "space")

    return [Counter(run) if pairs else tuple(run) for pairs, run in groupby(contacts, spacing)]


def history(after, before, undo):
    issues = after.new_issues(before, True, undo=undo)
    return issues, after.lasting(issues, before, undo=undo)


class RepeatedMasks(unittest.TestCase):
    def shapes(self, layer):
        return self.top.shapes(self.layout.layer(*LAYERS[layer]))

    def bank(self, *, gap=23400, delta=0, shift=0, extra=0):
        self.layout = pya.Layout()
        self.layout.dbu = .001
        self.top = self.layout.create_cell("BANK")
        for j in range(-2, 3):
            y = j * (6600 + gap) if j else shift
            self.shapes("GC").insert(B(-1300, y - 1300, 127300, y + 1300))
            for i in range(64):
                self.shapes("CO").insert(B(i * 2000 - 500, y - 500, i * 2000 + 500, y + 500 + extra))
            bottom = y + 1700 + (0 if j else delta)
            active = self.shapes("AN").insert(B(-1300, bottom, 2300, bottom + 3600))
            if not j:
                self.middle = active
            self.shapes("M1").insert(B(-1300, y - 1700, 181700, y + 1700))
            self.shapes("M2").insert(B(178300, y - 1700, 302000, y + 1700))
            labels = self.top.shapes(self.layout.layer(*TR1UM.labels["M2"]))
            labels.insert(pya.Text(f"Y{j + 2}", 300000, y))

    def before_contact(self):
        cuts = self.shapes("CO")
        cut = next(cuts.each())
        box = cut.box.dup()
        cut.delete()
        prior = Physical(self.top, [])
        prior._dimensions()
        cuts.insert(box)
        return prior

    def compare(self, *counts, prior=None):
        # Check every marker in order, then verify which gates the checks actually saw.
        prior = prior or self.before_contact()
        whole, current = Physical(self.top, []), Physical(self.top, [])
        current.take_checks(prior)
        with patch.object(whole.process, "_repeated_masks", return_value=None):
            expected = whole.report(True)
        rules = current.process
        with patch.object(rules, "_endcaps", wraps=rules._endcaps) as gates:
            actual = current.report(True)
        self.assertEqual(actual, expected)
        self.assertEqual(current._dimensions(), whole._dimensions())
        _, gaps, contacts = rules._mos_result
        _, all_gaps, all_contacts = whole.process._mos_result
        self.assertEqual(gaps, all_gaps)
        self.assertEqual(contact_runs(contacts), contact_runs(all_contacts))
        self.assertEqual(current.violations_since(prior), whole.violations_since(prior))
        self.assertEqual(prior.violations_since(current), prior.violations_since(whole))
        for undo in (False, True):
            self.assertEqual(history(current, prior, undo), history(whole, prior, undo))
            self.assertEqual(history(prior, current, undo), history(prior, whole, undo))
        self.assertEqual(tuple(call.args[0]["GC"].count() for call in gates.call_args_list), counts)
        return Counter(v.rule for v in actual)

    def test_only_simultaneous_contact_pairs_can_trade_places(self):
        a = Violation("CO.SM", "space", "CO", B(0, 0, 900, 1000), kind="space",
                      edges=(pya.Edge(0, 1000, 0, 0), pya.Edge(900, 0, 900, 1000)))
        b = a._replace(box=a.box.moved(0, 2000), edges=tuple(e.moved(0, 2000) for e in a.edges))
        support = a._replace(kind="", edges=())
        gate = support._replace(rule="CO.GG")
        expected = contact_runs((a, b, support, gate, a))
        self.assertEqual(contact_runs((b, a, support, gate, a)), expected)
        reversed_edge = a._replace(edges=(pya.Edge(0, 0, 0, 1000), a.edges[1]))
        for changed in ((a, a, support, gate, b), (a, b, gate, support, a),
                        (a._replace(message="changed"), b, support, gate, a),
                        (reversed_edge, b, support, gate, a),
                        (a, support, gate, a), (a, b, b, support, gate, a)):
            self.assertNotEqual(contact_runs(changed), expected)

    def test_one_active_at_gate_spacing_limit(self):
        for dbu, counts in ((0, (1,)), (-1, (5,)), (1, (5,)), (-50, (2, 5)), (50, (2,))):
            with self.subTest(offset=dbu):
                self.bank(delta=dbu)
                found = self.compare(*counts)
                self.assertEqual(found["GA.AN"], int(dbu < 0))
                self.assertEqual(bool(found["ERR01"]), abs(dbu) == 1)

    def test_one_grid_unit_is_one_dbu(self):
        # Same count and outer bounds, even the group with a different gap.
        for offset, counts in ((-1, (2, 5)), (0, (1,)), (1, (2,))):
            with self.subTest(offset=offset):
                self.bank(delta=50 * offset)
                for j in range(-2, 3):
                    self.shapes("AN").insert(B(20000, 2500, 23600, 6100).moved(0, j * 30000))
                self.top.transform(pya.ICplxTrans(.02, 0, False, 0, 0))
                self.layout.dbu = .05
                found = self.compare(*counts)
                self.assertEqual(found["GA.AN"], int(offset < 0))
                self.assertFalse(found["ERR01"])

    def test_translation_phase_and_layer(self):
        self.bank(shift=1)
        self.assertTrue(self.compare(5)["ERR01"])
        self.bank()
        self.shapes("AP").insert(self.middle.box)
        self.middle.delete()
        self.compare(2)

    def test_every_contact_marker(self):
        self.bank(extra=50)
        # Only the CO.GC rule needs all five copies. Endcaps still pass on one.
        self.assertEqual(self.compare(1)["CO.GC"], 5 * 64)

    def test_first_check_multiple_masks_and_existing_faults(self):
        self.bank()
        state = Physical(self.top, [])
        with patch.object(state.process, "_endcaps", wraps=state.process._endcaps) as gates:
            state._dimensions()
        self.assertEqual(gates.call_count, 1)
        self.assertEqual(gates.call_args.args[0]["GC"].count(), 5)
        prior = self.before_contact()
        self.shapes("GC").insert(B(10000, 3200, 16000, 4200))
        self.compare(6, prior=prior)
        self.bank(delta=-50, extra=50)
        counts = self.compare(5)
        self.assertEqual((counts["GA.AN"], counts["CO.GC"]), (1, 320))

    def test_one_route_or_many_faults_in_a_single_layer(self):
        self.layout = pya.Layout()
        self.layout.read(str(Path(os.environ["PDK_ROOT"]) / "TR-1um/STDLIB/LogicCells/gds/DFFS.gds"))
        cell = self.layout.cell("DFFS")
        self.top = self.layout.create_cell("BANK")
        for x in range(-2, 3):
            self.top.insert(pya.CellInstArray(cell.cell_index(), pya.Trans(x * 150000, 0)))
        prior = Physical(self.top, [])
        self.assertFalse(prior._dimensions())
        gates = prior.layers["GC"].count()
        per_cell = gates // 5
        # A new wire outside the active area needs one ordinary and one changed group.
        path = pya.Path([pya.Point(-20000, 20000), pya.Point(-20000, 4200), pya.Point(4400, 4200)], 1000)
        wire = self.shapes("GC").insert(path)
        self.compare(2 * per_cell + 1, prior=prior)
        wire.delete()
        # The first stripe joins two gates. The next adds a disjoint gate
        # but crosses active. One CO alone can also break several rules.
        for layer, x, delta, rules in (
                ("GC", 71000, -1, {"CO.GG", "GA.BG", "GA.AP"}),
                ("GC", 82700, 1, {"CO.GG", "GA.BG", "AP.LM"}),
                ("CO", 31900, 0, {"CO.WB", "CO.WM", "CO.GG"})):
            with self.subTest(layer=layer, x=x):
                stripe = self.shapes(layer).insert(B(x, -1000, x + 400, 55200))
                try:
                    found = self.compare(gates + delta, prior=prior)
                    self.assertTrue(rules <= found.keys(), found)
                finally:
                    stripe.delete()

    def contact_rows(self, layer, gap, shift=0):
        self.layout = pya.Layout()
        self.layout.dbu = .001
        self.top = self.layout.create_cell("ROWS")
        right = 63 * 5000 + 1300
        for row in range(5):
            y = row * 30000
            for i in range(64):
                x = i * 5000
                self.shapes("GC").insert(B(x - 1300, y - 1300, x + 1300, y + 1300))
                if row == 2 and i in (1, 2):
                    x += shift if i == 1 else -shift
                self.shapes("CO").insert(B(x - 500, y - 500, x + 500, y + 500))
            self.shapes("M1").insert(B(-1800, y - 1800, right + 500, y + 1800))
            left = right + gap
            self.shapes(layer).insert(B(left, y, left + 2050 + row * 50, y + 2000))
        prior = Physical(self.top, [])
        prior._dimensions()
        self.shapes("GC").insert(B(-30000, 0, -27000, 3000))
        return prior

    def test_different_shapes_outside_or_inside_each_row(self):
        # Each row has a neighbour of a different width. Only the larger
        # gap leaves both margins clear and the five rows identical.
        for layer in ("GC", "CO"):
            for gap, rows in ((7200, 5), (7250, 1)):
                with self.subTest(layer=layer, gap=gap):
                    prior = self.contact_rows(layer, gap)
                    gates = rows * 64 + 1 + (5 if layer == "GC" else 0)
                    with patch.object(tr1um, "_mos_pieces", wraps=tr1um._mos_pieces) as pieces:
                        counts = self.compare(gates, prior=prior)
                    # Only the distant shapes warrant grouping the complete masks.
                    masks = [("GC", "WN", "CO")]
                    if gap == 7250:
                        masks.append(tr1um._MOS_MASKS)
                    self.assertEqual([tuple(call.args[0]) for call in pieces.call_args_list], masks)
                    self.assertEqual(counts["CO.Z1"], 5 if layer == "CO" else 0)

    def test_square_contacts_can_make_grouping_worthwhile(self):
        # Each gate row has 128 cuts. The four active rows have another
        # 256 square cuts, all absent from the first pass.
        for layer in ("GC", "CO"):
            with self.subTest(layer=layer):
                self.layout = pya.Layout()
                self.layout.dbu = .001
                self.top = self.layout.create_cell("MIXED")
                for row in range(6):
                    y = 30000 * row
                    pitch, count, half = (5000, 128, 500) if row < 2 else (2400, 64, 600)
                    right = (count - 1) * pitch + 1800
                    self.shapes("M1").insert(B(-1800, y - 1800, right, y + 1800))
                    if row >= 2:
                        self.shapes("AN").insert(B(-1800, y - 1800, right, y + 1800))
                    for i in range(count):
                        x = i * pitch
                        if row < 2:
                            self.shapes("GC").insert(B(x - 1300, y - 1300, x + 1300, y + 1300))
                        self.shapes("CO").insert(B(x - half, y - half, x + half, y + half))
                prior = Physical(self.top, [])
                prior._dimensions()
                extra = B(-50000, -2500, -47000, 500) if layer == "GC" else B(-50000, -2500, -48950, -1500)
                self.shapes(layer).insert(extra)
                counts = self.compare(129 if layer == "GC" else 128, prior=prior)
                self.assertEqual(counts["CO.Z1"], int(layer == "CO"))

    def test_cut_that_reaches_two_groups_counts_once(self):
        # Two unique gates and a cut that reaches both. Three other
        # polygons make that exactly half, so keep looking for repeats.
        for cut in (B(6000, 0, 7000, 1000), B(500, 0, 13500, 1000)):
            for others in (2, 3, 4):
                with self.subTest(cut=cut, others=others):
                    layers = {k: pya.Region() for k in tr1um._MOS_MASKS}
                    layers["GC"].insert(B(0, 0, 2000, 2000))
                    layers["GC"].insert(B(12000, 0, 14100, 2000))
                    layers["CO"].insert(cut)
                    for i in range(others):
                        layers["AN"].insert(B(0, 30000, 2000, 32000).moved(4000 * i, 0))
                    masks = {k: tuple(p.dup() for p in r.each()) for k, r in layers.items()}
                    self.assertEqual(tr1um._mostly_unique(masks, layers["CO"], 7202), others == 2)

    def test_opposite_contact_shifts_need_full_polygon_comparison(self):
        # Moving two square cuts in opposite directions preserves the
        # estimate, count, bounds and coordinate sums. Keep the changed row.
        prior = self.contact_rows("GC", 7250, shift=50)
        counts = self.compare(2 * 64 + 1 + 5, prior=prior)
        self.assertEqual(counts["CO.GC"], 2)

    def test_separating_band_and_special_masks(self):
        self.bank(gap=7200)
        self.compare(5)
        self.bank(gap=7250)
        self.compare(1)
        for layer in ("AR", "AC", "GR", "ESD"):
            with self.subTest(layer=layer):
                special = self.shapes(layer).insert(B(-100000, 0, -90000, 10000))
                self.compare(5)
                special.delete()

    def test_gap_at_one_dbu_resolution(self):
        # At 50 nm/DBU the reach is 72 + 1 DBU on each side of a split.
        for gap, counts in ((145, (5,)), (146, (5,)), (147, (1,))):
            with self.subTest(gap=gap):
                self.bank(gap=gap * 50)
                self.top.transform(pya.ICplxTrans(.02, 0, False, 0, 0))
                self.layout.dbu = .05
                self.compare(*counts)

    def test_long_well_holes_and_diagonals(self):
        self.bank()
        well = B(-5000, -5000, 8000, 7000)
        for shape in (B(-5000, -70000, 8000, 70000), pya.Region(well) - pya.Region(well.enlarged(-1000)),
                      pya.Polygon([pya.Point(x, y) for x, y in ((0, 0), (10000, 0), (0, 10000))])):
            self.shapes("WN").insert(shape)
            self.compare(5)
            self.shapes("WN").clear()

    def test_reading_another_layer_forces_a_full_pass(self):
        self.bank()
        prior = self.before_contact()
        state = Physical(self.top, [])
        state.take_checks(prior)
        rules = state.process
        endcaps = rules._endcaps
        counts = []

        def extra_read(r, diff):
            counts.append((r["GC"].count(), r["PTECT"].count()))
            return endcaps(r, diff)

        with patch.object(rules, "_endcaps", extra_read):
            self.assertEqual(state.report(True), Physical(self.top, []).report(True))
        self.assertEqual(counts, [(1, 0), (5, 0)])

    def test_remote_connection_and_protection_are_checked_in_full(self):
        self.bank()
        self.assertEqual(self.compare(1)["GC.ANT"], 5)
        self.shapes("V1").insert(B(179300, -700, 180700, 700))
        self.assertEqual(self.compare(1)["GC.ANT"], 4)
        self.shapes("PTECT").insert(B(-1000, -900, 1000, 900))
        self.assertTrue(self.compare(1)["ERR00"])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RepeatedMasks)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Repeated MOS checks failed")
