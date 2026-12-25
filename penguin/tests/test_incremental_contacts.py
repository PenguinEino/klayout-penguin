# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare TR-1um route feedback with a fresh extraction of the proposed geometry."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from penguin.physical import Anchor, LAYERS, Physical, pya

Box, Point, Region = pya.Box, pya.Point, pya.Region


def rect(*coords):
    return Region(Box(*coords))


class IncrementalContacts(unittest.TestCase):
    def setUp(self):
        self.layout = pya.Layout()
        self.layout.dbu = 0.001
        self.top = self.layout.create_cell("TOP")
        self.anchors = []

    def add(self, layer, geom, net=None):
        self.top.shapes(self.layout.layer(*LAYERS[layer])).insert(geom)
        if net:
            self.anchors.append(Anchor(net, layer, geom.bbox().center()))

    def compare(self, additions, expected, drc=True, *, existing=(), drawing=False):
        base = Physical(self.top, self.anchors)
        self.assertCountEqual([v.rule for v in base.report(drc) if v.rule != "OPEN"], existing)
        preview = base.check("SIG", additions, drc, drawing=drawing)
        self.assertTrue(base.matches(self.top, self.anchors))
        layout = self.layout.dup()
        trial = layout.cell("TOP")
        anchors = self.anchors.copy()
        for layer, added in additions.items():
            trial.shapes(layout.layer(*LAYERS[layer])).insert(added)
            if layer in base.tech.routing:
                anchors.extend(Anchor("SIG", layer, poly.point_hull(0), "wire")
                               for poly in added.each_merged())
        state = Physical(trial, anchors)
        full = state.violations_since(base, drc)
        found = {v.rule for v in full}
        # New poly may wait for its contact. The complete difference still has it.
        waiting = {v.rule for v in state.new_issues(base, drc)} - found
        self.assertLessEqual(waiting, {"GA.CO", "GC.ANT"} if "GC" in additions else set())
        self.assertEqual(found | waiting, expected, full)
        self.assertEqual({v.rule for v in preview}, expected, preview)
        for problems in (preview, full):
            for issue in problems:
                if issue.rule == "SHORT":
                    self.assertEqual(issue.nets, ("OTHER", "SIG"))
        return preview

    def test_stacked_via_and_cut_only(self):
        self.add("M1", rect(-30000, -2000, 30000, 2000), "SIG")
        self.add("M2", rect(-2000, -30000, 2000, 30000), "SIG")
        parts = Physical(self.top, self.anchors).via(Point())
        for other in (False, True):
            self.anchors[1] = Anchor("OTHER" if other else "SIG", "M2", Point(0, 29000))
            for adds in (parts, {"V1": parts["V1"]}):
                for drc in (False, True):
                    with self.subTest(other=other, layers=list(adds), drc=drc):
                        self.compare(adds, {"SHORT"} if other else set(), drc)

    def test_gate_contact_inside_existing_metal(self):
        self.add("M1", rect(-30000, -2000, 30000, 2000), "SIG")
        self.add("GC", rect(-2000, -30000, 2000, 30000))
        # The vertical poly already has a remote legal contact. The
        # assignment supplied to Physical is varied independently below.
        self.add("M1", rect(-2000, 25000, 2000, 30000))
        self.add("CO", rect(-500, 27000, 500, 28000))
        self.top.shapes(self.layout.layer(48, 0)).insert(pya.Text("SIG", 0, 27500))
        parts = Physical(self.top, self.anchors).contact(Point())
        # Only a direct edit may take the loose poly into its net. Routers may not.
        self.assertEqual({v.rule for v in Physical(self.top, self.anchors).check("SIG", parts)}, {"UNKNOWN"})
        self.compare(parts, set(), drawing=True)
        for net in ("SIG", "OTHER"):
            self.anchors.append(Anchor(net, "GC", Point(0, -29000)))
            self.compare(parts, set() if net == "SIG" else {"SHORT"})
            self.anchors.pop()

    def test_via_inside_hierarchical_ring(self):
        ring = rect(-14000, -14000, 14000, 14000) - rect(-7000, -7000, 7000, 7000)
        child = self.layout.create_cell("RING")
        child.shapes(self.layout.layer(*LAYERS["M1"])).insert(ring)
        self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(1, True, 30000, 0)))
        self.anchors.append(Anchor("OTHER", "M1", Point(43000, 0)))
        base = Physical(self.top, self.anchors)
        for dx, expected in [(0, set()), (3900, set()), (3950, {"M1.S1"}), (5300, {"SHORT"})]:
            with self.subTest(dx=dx):
                self.compare(base.via(Point(30000 + dx, 0)), expected)

    def test_polygon_crosses_both_sides_of_one_net(self):
        # The center of the bounding box of both hits lies in the opening.
        ring = rect(-14000, -14000, 14000, 14000) - rect(-7000, -7000, 7000, 7000)
        self.add("M1", ring)
        self.anchors.append(Anchor("OTHER", "M1", Point(13000, 0)))
        bar = rect(-18000, -1000, 18000, 1000)
        issue, = self.compare({"M1": bar}, {"SHORT"})
        self.assertTrue(any(p.inside(issue.box.center()) for p in (bar & ring).each_merged()), issue)
        self.anchors[0] = self.anchors[0]._replace(net="SIG")
        self.compare({"M1": bar}, set())

    def test_widening_changes_opposite_edge_clearance(self):
        for gap in (1950, 2000, 2050):
            self.top.clear()
            self.anchors.clear()
            self.add("M1", rect(0, 0, 8000, 25000), "SIG")
            self.add("M1", rect(-gap - 2000, 0, -gap, 25000), "OTHER")
            for width in (10000, 10050, 12000):
                with self.subTest(width=width, gap=gap):
                    expected = {"M1.SW"} if width > 10000 and gap < 2000 else set()
                    self.compare({"M1": rect(8000, 0, width, 25000)}, expected)

    def test_pad_metal_and_poly_outside_halo(self):
        for layer in ("M1", "M2"):
            self.add(layer, rect(-5000, -5000, 85000, 85000), "SIG")
        self.add("PO", rect(0, 0, 80000, 80000))
        self.add("V1", rect(10000, 10000, 70000, 70000))
        for delta in (-50, 0, 50):
            obstacle = rect(99000 + delta, 20000, 105000, 30000)
            for layer in ("M1", "M2"):
                self.compare({layer: obstacle}, {layer + "P." + layer} if delta < 0 else set())
                lead = rect(80000, 20000, 130000, 60000 + delta)
                self.compare({layer: lead}, {layer + "P.PE"} if delta < 0 else set())
            self.compare({"GC": obstacle}, {"GA.CO", "GC.ANT"} |
                         ({"M1P.GA", "M2P.GA"} if delta < 0 else set()))

    def test_distant_cut_becomes_pad_cut(self):
        # Only the new end touches PO. The opposite edge needs 15 µm on
        # both metals when the entire pre-existing cut becomes V1P.
        for layer in ("M1", "M2"):
            self.add(layer, rect(-15000, -15000, 94000, 75000), "SIG")
        self.add("PO", rect(0, 0, 40000, 60000))
        self.add("V1", rect(50000, 0, 80000, 60000))
        base = Physical(self.top, self.anchors)
        added = rect(0, 0, 51000, 60000)
        preview = base.check("SIG", {"V1": added})
        self.add("V1", added)
        full = Physical(self.top, self.anchors).violations_since(base)
        for report in (preview, full):
            self.assertEqual({v.rule for v in report}, {"M1.V1P", "M2.V1P"}, report)

    def test_remote_opening_selects_whole_via(self):
        for layer in ("M1", "M2"):
            self.add(layer, rect(-15000, -15000, 95000, 75000), "SIG")
        self.add("PO", rect(0, 0, 50000, 60000))
        self.add("V1", rect(0, 0, 60000, 60000))
        for height in (59950, 60000):
            with self.subTest(height=height):
                self.compare({"V1": rect(59500, 0, 80000, height)},
                             {"V1.WP"} if height < 60000 else set())

    def test_pad_opening_outside_route_halo(self):
        self.add("M1", rect(0, 0, 44000, 60000), "SIG")
        self.add("M2", rect(0, 0, 44000, 60000), "SIG")
        extension = rect(44000, 0, 46000, 60000)
        for layer in ("M1", "M2"):
            self.compare({layer: extension}, {layer + ".W3"})
        self.add("PO", rect(5000, 5000, 35000, 55000))
        for layer in ("M1", "M2"):
            with self.subTest(layer=layer):
                self.compare({layer: extension}, set(), existing=("PO.Z3",))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(IncrementalContacts)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Incremental routing checks failed")
