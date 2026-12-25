# SPDX-License-Identifier: GPL-3.0-or-later
"""Protected TR-1um scribe edits and the deck's inside-to-outside metal spacing."""
from collections import Counter
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, router, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import draw
from test_gate_completion import bridge, codes, shapes, window
from test_gate_trim import official

B, R = pya.Box, pya.Region
DIE = B(-10000, -10000, 240000, 80000)
SOLID = B(-30000, -35000, -24000, -29000)


def ring(interior=DIE, width=4000):
    return R(interior.enlarged(width)) - R(interior)


class Scribe(unittest.TestCase):
    def top(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        top = cv.layout().create_cell("SCRIBE")
        cv.cell = top
        return top

    def attach(self, top, mode):
        ed = editor.Editor(window.current_view(), top)
        self.addCleanup(ed.close)
        ed.mode = mode
        return ed

    def edit(self, ed, change, rejection=None):
        before = verify.revision(ed.top)
        ed.rejected = ""
        ed.view.transaction("Scribe control")
        change()
        ed.view.commit()
        self.assertFalse(ed.view.is_transacting())
        after = verify.revision(ed.top)
        if rejection:
            self.assertIn(rejection, ed.rejected)
            self.assertEqual(after, before)
        else:
            self.assertFalse(ed.rejected)
            self.assertNotEqual(after, before)
            window.cm_undo()
            self.assertEqual(verify.revision(ed.top), before)
            window.cm_redo()
            self.assertEqual(verify.revision(ed.top), after)
        ed.refresh()

    def test_solid_and_compound_edits(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                top = self.top()
                bridge(top)
                layer = shapes(top, "SCRB")
                ed = self.attach(top, mode)
                self.assertFalse(ed.issues)
                self.edit(ed, lambda: layer.insert(SOLID))
                self.edit(ed, layer.clear)
                self.assertFalse(ed.issues)
                self.edit(ed, lambda: layer.insert(ring()), "SCRB changes verification area")

                def prohibited():
                    layer.insert(SOLID)
                    shapes(top, "PTECT").insert(R(shapes(top, "M1")).bbox())
                self.edit(ed, prohibited, "ERR00" if mode == "Enforce" else None)

                def sever():
                    layer.insert(SOLID)
                    shapes(top, "V1").clear()
                self.edit(ed, sever, "GC.ANT" if mode == "Enforce" else None)
                expected = {} if mode == "Enforce" else {"GC.ANT": 1}
                self.assertEqual(codes(ed.issues), expected)

    def test_recursive_ring(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                top = self.top()
                bridge(top)
                child = top.layout().create_cell("SCRIBE_RING")
                tr = pya.Trans(pya.Trans.R90, 17000, 5000)
                top.insert(pya.CellInstArray(child.cell_index(), tr))
                layer = shapes(child, "SCRB")

                def replace(region):
                    layer.clear()
                    layer.insert(region.transformed(tr.inverted()))

                replace(ring())
                ed = self.attach(top, mode)
                original = ed.issues.copy()
                self.assertEqual(codes(original), {"GC.ANT": 1})
                # Growing only the outer edge leaves the checked area identical.
                self.edit(ed, lambda: replace(ring(width=6000)))
                self.assertEqual(ed.issues, original)
                for proposal in (ring(DIE.enlarged(100)), ring(DIE.enlarged(-100)),
                                 ring() + R(B(-3000, -3000, 3000, 3000)),
                                 ring() - R(B(-20000, 0, 0, 1000)), R()):
                    self.edit(ed, lambda: replace(proposal), "SCRB changes verification area")
                    self.assertEqual(ed.issues, original)

    def test_mixed_properties_and_waiver(self):
        top = self.top()
        bridge(top)
        before = editor.snapshot(top, None)
        self.assertFalse(before.report(True))
        # Per-piece drawing attributes do not change the electrical scope.
        for i, poly in enumerate(ring().decompose_trapezoids_to_region().each()):
            shapes(top, "SCRB").insert(poly).set_property(70, str(i))
        inside = editor.snapshot(top, None)
        self.assertEqual(codes(inside.report(True)), {"GC.ANT": 1})
        self.assertEqual([v.rule for v in inside.violations_since(before, False)], ["UNSUPPORTED"])
        # The local check never grants a 63/0 DRC waiver.
        top.shapes(top.layout().layer(63, 0)).insert(DIE)
        self.assertEqual(editor.snapshot(top, None).report(True), inside.report(True))

    def test_spacing_and_crossing_against_deck(self):
        # Inner edge x=0. The rule measures from exterior metal, not SCRB.
        with tempfile.TemporaryDirectory() as tmp:
            root = os.environ.get("PENGUIN_RESULTS", tmp)
            for gap in (4950, 5000, 5050, "cross", "no_outer"):
                with self.subTest(gap=gap):
                    top = self.top()
                    shapes(top, "SCRB").insert(ring(B(0, 0, 80000, 80000), 10000))
                    additions = {}
                    for k, y in (("M1", 20000), ("M2", 40000)):
                        if gap != "no_outer":
                            owner = k if gap == "cross" else "OUT_" + k
                            editor.put(top, owner, {k: R(B(-6500, y, -2500, y+8000))})
                        x = -3500 if gap == "cross" else 50 if gap == "no_outer" else gap-2500
                        additions[k] = R(B(x, y, 12000, y+8000))
                    before = editor.snapshot(top, None)
                    self.assertFalse(before.report(True))
                    preview = []
                    for layer, geom in additions.items():
                        preview.extend(before.check(layer, {layer: geom}))
                        editor.put(top, layer, {layer: geom})
                    after = editor.snapshot(top, None)
                    folder = Path(tempfile.mkdtemp(dir=root, prefix=f"scribe-{gap}-"))
                    found = official(top, folder)
                    print("SCRB", gap, "all official", dict(found), folder, flush=True)
                    expected = Counter({"M1.SCR": 1, "M2.SCR": 1} if gap in (4950, "cross") else {})
                    self.assertEqual(found, expected)
                    for results in (preview, after.report(True), after.violations_since(before)):
                        self.assertEqual(Counter(v.rule for v in results), expected, results)
                        for v in results:
                            self.assertIn("4.95" if gap == 4950 else "0 <", v.message)
                            self.assertIn("5 µm", v.message)
                            self.assertTrue(v.box.left <= 0 <= v.box.right)

    def test_native_metal_extension(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                top = self.top()
                shapes(top, "SCRB").insert(ring(B(0, 0, 80000, 80000), 10000))
                editor.put(top, "OUT", {"M1": R(B(-6500, 20000, -2500, 28000))})
                editor.put(top, "IN", {"M1": R(B(2550, 20000, 12000, 28000))})
                ed = self.attach(top, mode)
                self.assertFalse(ed.issues)
                layer = shapes(top, "M1")
                self.edit(ed, lambda: layer.insert(B(2500, 20000, 6000, 28000)))
                self.assertFalse(ed.issues)
                self.edit(ed, lambda: layer.insert(B(2450, 20000, 6000, 28000)),
                          "M1.SCR" if mode == "Enforce" else None)
                self.assertEqual([v.rule for v in ed.issues], [] if mode == "Enforce" else ["M1.SCR"])

    def test_automatic_clearance_both_sides(self):
        for layer, width in (("M1", 1800), ("M2", 3000)):
            for sign in (1, -1):
                with self.subTest(layer=layer, direction=sign):
                    top = self.top()
                    shapes(top, "SCRB").insert(ring(B(0, 0, 80000, 80000), 10000))

                    def rect(a, b, low=31000, high=39000):
                        left, right = sorted((sign*a, sign*b))
                        return R(B(left, low, right, high))

                    editor.put(top, "Y", {layer: rect(-6500, -2500, 30000, 40000)})
                    snap = editor.snapshot(top, None)
                    half = width // 2
                    target = 2500 + half
                    # The opposite metal is outside the regular search radius.
                    for net in ("Y", "OTHER"):
                        result = snap.snap(net, layer, pya.Point(sign*(target-50), 35000), 100, half)
                        self.assertEqual(result, pya.Point(sign*target, 35000))
                        # Leave enough length for a flush-ended first leg.
                        start, end = (pya.Point(sign*2000, y) for y in (10000, 60000))
                        path = router.route(snap, net, layer, start, end, width)
                        self.assertGreaterEqual(len(path), 4, path)
                        self.assertEqual(max(sign*p.x for p in path), target)
                        self.assertFalse(snap.check(net, {layer: R(pya.Path(path, width).polygon())}))
                    # An exact-width lane between scribe and regular obstacles.
                    limit = 2500 + width + snap.rules[layer].space
                    editor.put(top, "Z", {layer: rect(limit, limit+4000)})
                    lane = editor.snapshot(top, None)
                    a, b = (pya.Point(sign*target, y) for y in (10000, 60000))
                    obstacles = lane.route_obstacles("Y", layer, B(a, b), width, walk=True)
                    self.assertFalse(any(p.inside(pya.Point(a.x, 35000)) for p in obstacles.each()))
                    self.assertEqual(router.route(lane, "Y", layer, a, b, width), [a, b])

    def test_diagonal_endpoint_and_crossing(self):
        top = self.top()
        shapes(top, "SCRB").insert(ring(B(0, 0, 80000, 80000), 10000))
        editor.put(top, "OUT", {"M1": R(B(-6500, 20000, -2500, 28000))})
        ed = self.attach(top, "Enforce")
        # 3 µm across and 4 µm up gives exactly 5 µm Euclidean distance.
        start, end = pya.Point(500, 32000), pya.Point(7500, 40000)
        draw.box(ed, "IN", "M1", start, end)
        self.assertFalse(ed.issues)
        self.assertEqual(ed.base.region("IN", "M1").bbox(), B(start, end))
        # No existing metal nearby. The new shape itself would cross.
        before = verify.revision(top)
        with self.assertRaisesRegex(ValueError, "M1.SCR"):
            draw.box(ed, "IN", "M1", pya.Point(-5000, 50000), pya.Point(5000, 60000))
        self.assertEqual(verify.revision(top), before)

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Scribe)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Scribe controls failed")
