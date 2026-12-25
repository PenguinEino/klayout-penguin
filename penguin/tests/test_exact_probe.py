# SPDX-License-Identifier: GPL-3.0-or-later
"""A tag must be on the requested closed mask, even next to another cluster."""
import unittest

import pya
from penguin import editor, verify
from penguin.physical import Physical, Anchor

B, P, R, T = pya.Box, pya.Point, pya.Region, pya.Trans
window = pya.MainWindow.instance()


def shapes(top, layer, labels=False):
    table = editor.LABELS if labels else editor.LAYERS
    return top.shapes(top.layout().layer(*table[layer]))


def make_pair(top, layer, gap, tagged):
    left, right = B(0, 0, 10000, 10000), B(10000 + gap, 0, 20000, 10000)
    if tagged:
        editor.put(top, "A", {layer: R(left)})
    else:
        shapes(top, layer).insert(left)
    editor.put(top, "B", {layer: R(right)})
    return left, right


class ExactProbe(unittest.TestCase):
    def cell(self):
        self.ly = pya.Layout()
        self.ly.dbu = 0.001
        return self.ly.create_cell("PROBE")

    def test_neighbor_is_not_a_landing(self):
        for absent, other in (("M1", "CO"), ("M1", "V1"), ("M2", "V1"),
                              ("CO", "GC"), ("GC", "CO"), ("V1", "M2"), ("NTAP", "WN")):
            top = self.cell()
            shapes(top, other).insert(B(-500, -500, 500, 500))
            state = Physical(top, [Anchor("A", absent, P())])
            self.assertFalse(state.probe(absent, P()))
            self.assertFalse(state.has_conductor(absent, P()))
            self.assertTrue(state.has_conductor(other, P()))
            self.assertTrue(state.region("A", other).is_empty())
            self.assertEqual([v.rule for v in state.report()], ["MISSING"])
            self.assertIsNone(state._cluster(absent, P()))

    def test_holes_and_closed_boundaries(self):
        for layer, cut in (("M1", "CO"), ("M2", "V1")):
            top = self.cell()
            ring = R(B(-5000, -5000, 5000, 5000)) - R(B(-1000, -1000, 1000, 1000))
            editor.put(top, "A", {layer: ring + R(B(5000, 5000, 9000, 9000))})
            shapes(top, cut).insert(B(-500, -500, 500, 500))
            shapes(top, layer, True).insert(pya.Text("Lost", T()))
            state = editor.snapshot(top, None)
            self.assertEqual([v.rule for v in state.report()], ["MISSING"])
            self.assertFalse(state.probe(cut, P()))
            for point in (P(), P(999, 999), P(5001, 0), P(-5001, -5001)):
                self.assertFalse(state.has_conductor(layer, point))
            for point in (P(-1000, 0), P(1000, 1000), P(5000, 5000), P(9000, 9000)):
                self.assertEqual(state.probe(layer, point), {"A"})
                self.assertEqual(state._cluster(layer, point), state._cluster(layer, P(-5000, 0)))

    def test_shared_substrate_and_physical_tap_role(self):
        top = self.cell()
        for x in (0, 10000, 20000):
            for layer in ("M1", "AP"):
                shapes(top, layer).insert(B(x-1300, -1300, x+1300, 1300))
            shapes(top, "CO").insert(B(x-500, -500, x+500, 500))
        shapes(top, "WN").insert(B(15000, -5000, 25000, 5000))
        state = Physical(top, [Anchor("GND", "M1", P()), Anchor("D", "M1", P(20000, 0))])
        self.assertEqual(state.probe("PTAP", P(10000, 0)), {"GND"})
        self.assertFalse(state.has_conductor("PTAP", P(5000, 0)))
        self.assertFalse(state.has_conductor("PTAP", P(20000, 0)))
        self.assertEqual(state.probe("AP", P(20000, 0)), {"D"})
        self.assertFalse(state.has_conductor("WN", P(14999, 0)))
        self.assertTrue(state.has_conductor("WN", P(15000, 0)))

    def test_one_dbu_on_imported_metal(self):
        # The incoming tiny gap violates spacing. It is still a gap, so the
        # wire tags and real shorts must agree even before DRC repair.
        for layer in ("M1", "M2"):
            for gap in (1, 2):
                top = self.cell()
                left, right = make_pair(top, layer, gap, True)
                # User data on key 1 must not be confused with the detached
                # extraction index (including on the output of region()).
                for shape in list(shapes(top, layer).each()):
                    shape.set_property(1, "user")
                revision = verify.revision(top)
                state = editor.snapshot(top, None)
                self.assertFalse(state.report())
                self.assertEqual(state.probe(layer, left.p2), {"A"})
                self.assertEqual(state.probe(layer, right.p1), {"B"})
                self.assertTrue((state.region("B", layer) ^ R(right)).is_empty())
                self.assertEqual(verify.revision(top), revision)
                self.assertEqual([s.property(1) for s in shapes(top, layer).each()], ["user", "user"])
                self.assertTrue(all(not p.properties() for p in state.region("B", layer).each()))
                overlay = {layer: R(B(12000, 1000, 18000, 6000))}
                self.assertFalse(state.check("B", overlay, drc=False))
                self.assertEqual([(v.rule, v.nets) for v in state.check("C", overlay, drc=False)],
                                 [("SHORT", ("B", "C"))])
                shapes(top, layer, True).insert(pya.Text("C", T(15000, 5000)))
                changed = editor.snapshot(top, None)
                for issues in (changed.report(), changed.new_issues(state, False)):
                    self.assertEqual([(v.rule, v.nets) for v in issues], [("SHORT", ("B", "C"))])
                self.assertEqual(state.probe(layer, right.p1), {"B"})

    def test_native_label_guard(self):
        for layer in ("M1", "M2"):
            cv = window.create_layout("TR-1um", 1)
            self.addCleanup(window.close_current_view)
            top = cv.layout().create_cell("GUARD")
            cv.cell = top
            left, right = make_pair(top, layer, 1, False)
            labels = shapes(top, layer, True)
            ed = editor.Editor(window.current_view(), top)
            self.addCleanup(ed.close)
            before = verify.revision(top)
            for mode in editor.MODES:
                ed.mode = mode
                ed.view.transaction("Paste conflicting label on B")
                labels.insert(pya.Text("C", T(15000, 5000)))
                ed.view.commit()
                self.assertTrue(ed.guard.vetoed, mode)
                self.assertEqual((ed.last_fault.rule, ed.last_fault.nets), ("SHORT", ("B", "C")))
                self.assertEqual(verify.revision(top), before)
                ed.view.transaction("Paste matching label on B")
                labels.insert(pya.Text("B", T(15000, 5000)))
                ed.view.commit()
                self.assertFalse(ed.guard.vetoed, ed.rejected)
                self.assertFalse(ed.base.report())
                self.assertFalse(ed.base.probe(layer, left.center()))
                self.assertEqual(ed.base.probe(layer, right.center()), {"B"})
                after = verify.revision(top)
                self.assertNotEqual(before, after)
                window.cm_undo()
                self.assertEqual(verify.revision(top), before)
                window.cm_redo()
                self.assertEqual(verify.revision(top), after)
                window.cm_undo()
                ed.refresh()

    def test_restored_shape_ids(self):
        top = self.cell()
        m1 = shapes(top, "M1")
        first = m1.insert(B(0, 0, 10000, 10000))
        second = m1.insert(B(10001, 0, 20001, 10000))
        shapes(top, "M1", True).insert(pya.Text("B", T(10001, 0)))
        before = editor.snapshot(top, None)
        expected = before.region("B", "M1")
        first.transform(T(10001, 0))
        second.transform(T(-10001, 0))
        restored = before.after_rollback(top)
        self.assertIsNotNone(restored)
        self.assertIsNot(restored, before)
        self.assertTrue(restored.matches(top, before.anchors, identities=True))
        # Change the actual layout. Both immutable extractions still answer
        # the original question. Only the fresh state sees the joined nets.
        m1.insert(B(9900, 0, 11000, 1000))
        self.assertEqual(editor.snapshot(top, None).probe("M1", P()), {"B"})
        for state in (before, restored):
            self.assertFalse(state.probe("M1", P(10000, 0)))
            self.assertEqual(state.probe("M1", P(10001, 0)), {"B"})
            self.assertTrue((state.region("B", "M1") ^ expected).is_empty())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ExactProbe)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Conductor point probes failed")
