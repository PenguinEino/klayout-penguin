# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare live TR-1um measurements to geometry and the original deck.

The deck fixture intentionally includes bare cuts. Compare the named
categories at each site, and retain the complete report (including Z rules).
"""
from collections import Counter
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, reports, verify
from penguin.physical import Physical

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gate_trim import official

B, P, R = pya.Box, pya.Point, pya.Region
pitch = 200000


def selected(faults, code):
    return [v for v in faults if v.rule == code]


def cuts():
    for gap in (1550, 1600, 1650):
        for height in (1450, 1500, 1550):
            shapes = R(B(0, 0, 1000, height)) + R(B(1000+gap, 0, 2000+gap, 1000))
            yield "CO", shapes, "CO.CL", gap < 1600 and height >= 1500
    yield "CO", R(B(0, 0, 1000, 1500)), "CO.CL", False
    twins = R(B(0, 0, 1000, 1500)) + R(B(2550, 0, 3550, 1500))
    yield "CO", twins, "CO.CL", True
    for width in (96950, 97000, 97050):
        for x, y in ((width, 100000), (100000, width)):
            yield "CO", R(B(0, 0, x, y)), "CO.W1", width > 97000
    yield "CO", R(B(0, 0, 100000, 2000)), "CO.W1", False
    ring = R(B(0, 0, 10000, 10000)) - R(B(2000, 2000, 8000, 8000))
    yield "CO", ring, "CO.W1", True


def sites():
    yield from cuts()
    for gap in (1350, 1400, 1450):
        hole = R(B(8000, 4000, 8000+gap, 16000))
        yield "M1", R(B(0, 0, 20000, 20000)) - hole, "M1.S1", gap < 1400
    for gap in (1950, 2000, 2050):
        metal = R(B(0, 0, 12000, 12000)) + R(B(12000+gap, 0, 20000, 6000))
        yield "M1", metal, "M1.SW", gap < 2000
    for width in (44950, 45000, 45050):
        yield "M2", R(B(0, 0, width, 60000)), "M2.W3", width > 45000
    for y in (1399, 1400):
        pair = R(B(-3000, -3000, 0, 0)) + R(B(50, y, 4050, y+3000))
        yield "M1", pair, "M1.S1", y == 1399
    tip = pya.Polygon([P(0, 0), P(10000, 0), P(10000, 10000)])
    yield "M1", R(tip), "M1.W1", True


class Measurements(unittest.TestCase):
    def setUp(self):
        self.ly = pya.Layout()
        self.top = self.ly.create_cell("GAUGES")
        self.state = Physical(self.top, [])

    def test_deck_sites(self):
        cases = list(sites())
        for i, (layer, region, code, expected) in enumerate(cases):
            preview = self.state.check("A", {layer: region})
            self.assertEqual(bool(selected(preview, code)), expected, (i, code, preview))
            self.top.shapes(self.ly.layer(*editor.LAYERS[layer])).insert(region.moved(i*pitch, 0))
        for outer, code in (("M1", "V1.M1"), ("M2", "M2.V1")):
            for gap in (950, 1000, 1050):
                site = len(cases)
                adds = {"V1": R(B(0, 0, 1400, 1400)),
                        "M1": R(B(-2000, -2000, 3400, 3400)),
                        "M2": R(B(-2000, -2000, 3400, 3400))}
                adds[outer] = R(B(-gap, -2000, 3400, 3400))
                faults = selected(self.state.check("A", adds), code)
                self.assertEqual(bool(faults), gap < 1000)
                if faults:
                    self.assertIn("Δ ≥ 0.05 µm", faults[0].message)
                for layer, region in adds.items():
                    self.top.shapes(self.ly.layer(*editor.LAYERS[layer])).insert(region.moved(site*pitch, 0))
                cases.append((outer, adds[outer], code, gap < 1000))
        with tempfile.TemporaryDirectory() as tmp:
            root = os.environ.get("PENGUIN_RESULTS", tmp)
            path = Path(tempfile.mkdtemp(prefix="drd-gauges-", dir=root))
            counts = official(self.top, path)
            print("Official TR-1um, all markers", dict(counts), path, flush=True)
            db = pya.ReportDatabase("TR-1um")
            db.load(str(path / "drc.lyrdb"))
            actual = Counter()
            for item in db.each_item():
                rule = db.category_by_id(item.category_id()).name().partition(":")[0]
                box = B()
                for value in item.each_value():
                    for shape in reports._geometry(value):
                        obj = shape.to_itype(self.ly.dbu)
                        box += obj if isinstance(obj, B) else obj.bbox()
                if not box.empty():
                    actual[(box.center().x + 10000) // pitch, rule] += 1
        full = Physical(self.top, []).report(True)
        local = Counter(((v.box.center().x + 10000) // pitch, v.rule) for v in full)
        for i, (_, _, code, expected) in enumerate(cases):
            with self.subTest(site=i, code=code):
                print(i, code, "original", actual[i, code], "local", local[i, code])
                self.assertEqual(bool(actual[i, code]), expected)
                self.assertEqual(bool(local[i, code]), expected)
                if code == "CO.CL":
                    self.assertEqual(local[i, code], int(expected))

    def test_distance_corner_and_tip(self):
        for y in (1399, 950):
            x = 50 if y == 1399 else 1000
            region = R(B(-3000, -3000, 0, 0)) + R(B(x, y, x+4000, y+3000))
            pairs = selected(self.state.check("A", {"M1": region}), "M1.S1")
            self.assertEqual(len(pairs), 2)
            for issue in pairs:
                self.assertIn({1399: "1.39989321", 950: "1.379"}[y] + " < 1.4 µm", issue.message)
                self.assertIn("Separate to ≥ 1.4", issue.message)
                self.assertTrue(issue.box.contains(P(0, 0)) and issue.box.contains(P(x, y)))
        # Corner-to-finite-segment, projection outside the opposite edge.
        a = pya.Edge(0, 0, 500, 0)
        for b in (pya.Edge(1500, 950, 1500, 950), pya.Edge(1500, 950, 2100, 1550)):
            pair = pya.EdgePair(a, b)
            v = self.state.process._gauge("M1.S1", "M1", "space", pair, 1.4)
            self.assertIn(" 1.379 < 1.4", v.message)
        triangle = list(sites())[-1][1]
        tips = selected(self.state.check("A", {"M1": triangle}), "M1.W1")
        self.assertEqual({v.box.center() for v in tips}, {P(), P(10000, 10000)})
        self.assertTrue(all("Blunt tip" in v.message for v in tips))

    def test_readable_numbers(self):
        """A diagonal distance has no end of digits. The text rounds it, and the missing part upwards."""
        for a, b, words in ((P(0, 0), P(500, 600), ("0.781 < 1 µm", "Δ ≥ 0.219 µm")),
                            (P(0, 0), P(707, 707), (" 0.9998489886 < 1 µm", "Δ ≥ 0.001 µm"))):
            pair = pya.EdgePair(pya.Edge(a, a), pya.Edge(b, b))
            text = self.state.process._gauge("GC.W1", "GC", "width", pair, 1.0).message
            for word in words:
                self.assertIn(word, text)
            self.assertNotIn(" 1 < 1", text)

    def test_grid_angle_notch_width_and_overlaps(self):
        x = -123456789
        region = R(B(x, 0, x+3000, 3000))
        errors = selected(self.state.check("A", {"M1": region}), "ERR01")
        self.assertTrue(any("(-123456.789, 0)" in v.message and "(-123456.8, 0)" in v.message for v in errors))
        for end in (1, 2000001):
            poly = pya.Polygon([P(0, 0), P(2000000, end), P(2000000, -2000), P(0, -2000)])
            issue, = selected(self.state.check("A", {"M1": R(poly)}), "ERR03")
            self.assertIn("Align to", issue.message)
            self.assertNotRegex(issue.message, r"edge (0|45|90)\.000°")
        hole = R(B(8000, 4000, 9350, 16000))
        ring = R(B(0, 0, 20000, 20000)) - hole
        issue, = selected(self.state.check("A", {"M1": ring}), "M1.S1")
        self.assertIn("notch 1.35 < 1.4", issue.message)
        self.assertIn("Fill notch", issue.message)
        rect = R(B(0, 0, 45050, 60000))
        issue, = selected(self.state.check("A", {"M2": rect}), "M2.W3")
        self.assertIn("45.05 > 45", issue.message)
        bend = rect + R(B(20000, 10000, 50000, 14000))
        issue, = selected(self.state.check("A", {"M2": bend}), "M2.W3")
        self.assertIn("residual area", issue.message)
        via = self.state.via(P())
        via["M2"] -= R(B(0, 0, 500, 500))
        issue, = selected(self.state.check("A", via), "V1.Z2")
        self.assertIn("0.25 µm²", issue.message)
        self.assertIn("Extend M2", issue.message)
        self.assertEqual(issue.box, B(0, 0, 500, 500))
        via["CO"] = R(B(-500, -500, 500, 500))
        issue, = selected(self.state.check("A", via), "V1.CO")
        self.assertIn("overlap 1 µm²", issue.message)
        self.assertIn("Separate by ≥ 1", issue.message)
        cut = list(cuts())[-1][1]
        faults = selected(self.state.check("A", {"CO": cut}), "CO.W1")
        issue, = [v for v in faults if "holes 1" in v.message]
        self.assertEqual(sum("no width pair" in v.message for v in faults), 4)
        self.assertTrue(all("width > 97" not in v.message for v in faults))
        self.assertTrue(any(p.inside(issue.box.center()) for p in cut.each()))

    def test_normal_width_and_cut_coverage(self):
        t = 31900
        path = pya.Polygon([P(), P(65000, 65000), P(65000-t, 65000+t), P(-t, t)])
        for layer in ("M1", "M2"):
            issue, = selected(self.state.check("A", {layer: R(path)}), layer + ".W3")
            self.assertIn(f"{math.sqrt(2)*t*.001:.10g} > 45", issue.message)
        via = self.state.via(P(700, 700))
        for points, width, area in (([P(0, 50), P(0, 1400), P(1400, 1400), P(1400, 0), P(50, 0)], 1.35, 1.95875),
                                    ([P(0, 700), P(700, 1400), P(1400, 700), P(700, 0)], math.sqrt(.98), .98)):
            issues = self.state.check("A", dict(via, V1=R(pya.Polygon(points))))
            self.assertTrue(any(f"{round(width, 3):.10g} < 1.4" in v.message for v in issues), issues)
            self.assertTrue(any(f"area {area:g} < 1.96" in v.message for v in issues))
            self.assertTrue(all("1.4 × 1.4 µm square" in v.message for v in issues))
        for layer, code in (("M1", "V1.Z1"), ("M2", "V1.Z2")):
            for d in (50, 200):
                for diagonal in (True, False):
                    pad = (R(pya.Polygon([P(-4000, 4000+d), P(-4000, 8000), P(8000, 8000),
                                          P(8000, -4000), P(4000+d, -4000)])) if diagonal
                           else R(B(d, -2400, 3800, 3800)))
                    issues = self.state.check("A", {**via, layer: pad})
                    marker, = selected(issues, code)
                    area = (d*d/2 if diagonal else d*1400) * 1e-6
                    self.assertIn(f"{area:g} µm²", marker.message)
                    self.assertIn("enclose by ≥ 1 µm", marker.message)
                    self.assertEqual(marker.box, B(0, 0, d, d if diagonal else 1400))

    def test_long_contact_crosses_area_threshold(self):
        # The old 0.10 µm cut is itself too narrow. Extending its far end
        # also activates the large-cut rule at the other end.
        metal = self.top.shapes(self.ly.layer(*editor.LAYERS["CO"]))
        for box in (B(-2550, 0, -1550, 1000), B(0, 0, 14950, 100)):
            metal.insert(box)
        base = Physical(self.top, [])
        self.assertFalse(selected(base.report(True), "CO.CL"))
        delta = R(B(14950, 0, 15000, 100))
        preview = selected(base.check("A", {"CO": delta}), "CO.CL")
        metal.insert(delta)
        full = selected(Physical(self.top, []).violations_since(base), "CO.CL")
        self.assertTrue(full)
        self.assertEqual(preview, full)
        self.assertIn("1.55 < 1.6", full[0].message)
        # Leaving a damaged site alone must not block a distant legal edit.
        self.assertFalse(Physical(self.top, []).check("A", {"M1": R(B(50000, 0, 53000, 5000))}))

    def test_native_cut_commits(self):
        window = pya.MainWindow.instance()
        for maximum in (False, True):
            cv = window.create_layout("TR-1um", 1)
            self.addCleanup(window.close_current_view)
            top = cv.layout().create_cell("NATIVE")
            cv.cell = top
            # Already anchored diffusion. Use the same metal for all trials,
            # so unrelated W3 on the large carrier is unchanged.
            # Every active class also fixes the cut size (CO.WB is 1 µm on
            # this tap). A 97 µm cut passes CO.W1 but is still refused.
            if maximum:
                seed = B(-4000, 0, -3000, 1000)
                trials = ((B(0, 0, 97050, 100000), ["CO.W1", "CO.WB"]),
                          (B(0, 0, 97000, 100000), ["CO.WB"]), (B(-2000, 0, -1000, 1000), []))
            else:
                seed = B(0, 0, 1000, 1500)
                trials = ((B(2550, 0, 3550, 1000), ["CO.CL"]), (B(2600, 0, 3600, 1000), []))
            extent = sum((box for box, _ in trials), seed)
            editor.put(top, "A", {"M1": R(extent.enlarged(1300))})
            top.shapes(cv.layout().layer(*editor.LAYERS["AP"])).insert(extent.enlarged(1000))
            layer = top.shapes(cv.layout().layer(*editor.LAYERS["CO"]))
            layer.insert(seed)
            ed = editor.Editor(window.current_view(), top)
            self.addCleanup(ed.close)
            original = verify.revision(top)
            for box, rules in trials:
                trial = editor._trial_layout(top)
                trial.cell(top.cell_index()).shapes(trial.find_layer(*editor.LAYERS["CO"])).insert(box)
                preview = ed.base.check("A", {"CO": R(box)})
                self.assertEqual(preview, editor.snapshot(trial.cell(top.cell_index()), None).violations_since(ed.base))
                self.assertEqual([v.rule for v in preview], rules)
                ed.view.transaction("Native CO control")
                layer.insert(box)
                ed.view.commit()
                if rules:
                    self.assertIn(rules[0], ed.rejected)
                    self.assertEqual(verify.revision(top), original)
                else:
                    after = verify.revision(top)
                    self.assertNotEqual(after, original)
                    window.cm_undo()
                    self.assertEqual(verify.revision(top), original)
                    window.cm_redo()
                    self.assertEqual(verify.revision(top), after)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Measurements)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("TR-1um gauge regression")
