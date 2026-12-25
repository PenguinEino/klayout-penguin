# SPDX-License-Identifier: GPL-3.0-or-later
"""Integration tests for KLayout Penguin. Run with the fork's TR-1um GUI offscreen."""
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).parent))
from penguin import editor
from penguin.physical import LAYERS

import draw

P, B = pya.Point, pya.Box


class EditorTest(unittest.TestCase):
    def setUp(self):
        self.window = pya.MainWindow.instance()
        self.cellview = self.window.create_layout("TR-1um", 1)
        self.layout = self.cellview.layout()
        self.top = self.layout.create_cell("TOP")
        self.cellview.cell = self.top
        self.view = self.window.current_view()
        self.addCleanup(self.window.close_current_view)
        self.m1 = self.top.shapes(self.layout.layer(*LAYERS["M1"]))
        self.editor = editor.Editor(self.view, self.top)
        self.addCleanup(self.editor.close)

    def draw(self, net, tool, points, layer="M1", width=1800):
        region = (draw.path(points, width) if tool == "Route" else pya.Region(B(points[0], points[-1]))
                  if tool == "Box" else pya.Region(pya.Polygon(points)))
        draw.add(self.editor, net, {layer: region})

    def stock(self, box):
        self.editor.rejected = ""
        self.view.transaction("Insert native box")
        self.m1.insert(box)
        self.view.commit()
        self.assertFalse(self.view.is_transacting())
        return self.editor.rejected

    def test_stock_veto_does_not_consume_undo(self):
        self.draw("Y", "Box", [P(0, 0), P(2000, 2000)])
        self.draw("GND", "Box", [P(10000, 0), P(12000, 2000)])
        self.assertIn("Short", self.stock(B(2000, 0, 10000, 2000)))
        self.assertEqual(self.m1.size(), 2)
        self.assertIn("space", self.stock(B(2000, 0, 9000, 2000)))
        self.assertEqual(self.m1.size(), 2)
        self.assertIn("M1.W1", self.stock(B(4000, 0, 5000, 2000)))
        self.assertEqual(self.m1.size(), 2)
        self.assertEqual(self.stock(B(2000, 0, 6000, 2000)), "")
        self.assertEqual(self.m1.size(), 3)
        self.assertEqual(self.editor.base.probe("M1", P(5000, 1000)), {"Y"})
        self.window.cm_undo()
        self.assertEqual(self.m1.size(), 2)
        self.window.cm_undo()
        self.assertEqual(self.m1.size(), 1)
        self.window.cm_redo()
        self.window.cm_redo()
        self.assertEqual(self.m1.size(), 3)

    def test_stock_exception_and_internal_rollback(self):
        self.draw("Y", "Box", [P(0, 0), P(2000, 2000)])
        with self.assertRaisesRegex(ValueError, "deliberate failure"):
            with self.editor.change("bad edit"):
                self.m1.insert(B(2000, 0, 10000, 2000))
                raise ValueError("deliberate failure")
        self.assertFalse(self.view.is_transacting())
        self.assertFalse(self.editor.internal)
        self.assertEqual(self.m1.size(), 1)
        self.assertTrue(self.stock(B(5000, 0, 6000, 2000)))
        self.assertEqual(self.m1.size(), 1)

    def test_native_after_undo_revalidates_detached_conductor(self):
        self.draw("Y", "Box", [P(0, 0), P(2000, 2000)])
        self.window.cm_undo()
        self.assertTrue(self.m1.is_empty())
        # Redrawing identical coordinates does not restore the net property.
        self.assertEqual(self.stock(B(0, 0, 2000, 2000)), "")
        self.assertEqual(self.editor.base.probe("M1", P(1000, 1000)), set())
        self.editor.refresh()
        self.assertEqual([v.rule for v in self.editor.notices], ["UNCONNECTED"])

    def test_rejected_native_edit_preserves_prior_redo(self):
        self.draw("A", "Box", [P(0, 0), P(2000, 2000)])
        self.draw("B", "Box", [P(10000, 0), P(12000, 2000)])
        self.window.cm_undo()
        self.assertIn("M1.W1", self.stock(B(5000, 0, 6000, 2000)))
        self.window.cm_redo()
        self.assertEqual(self.m1.size(), 2)
        self.assertEqual(editor.snapshot(self.top, None).probe("M1", P(11000, 1000)), {"B"})
        self.window.cm_undo()
        self.assertEqual(self.stock(B(2000, 0, 6000, 2000)), "")
        self.window.cm_redo()
        self.assertFalse(editor.snapshot(self.top, None).has_conductor("M1", P(11000, 1000)))

    def test_orphaned_label_and_intentional_removal(self):
        self.m1.insert(B(0, 0, 3000, 3000))
        draw.bind(self.editor, "M1", P(1000, 1000), "Y")
        labels = self.top.shapes(self.layout.layer(48, 0))
        self.view.transaction("Remove only label")
        labels.clear()
        self.view.commit()
        self.assertIn("assignment", self.editor.rejected)
        self.assertEqual(labels.size(), 1)
        self.view.transaction("Remove metal with label")
        labels.clear()
        self.m1.clear()
        self.view.commit()
        self.assertTrue(self.m1.is_empty())
        self.assertTrue(labels.is_empty())

    def test_native_via_short_reverts_whole_transaction(self):
        self.draw("Y", "Box", [P(-5000, -2000), P(5000, 2000)])
        self.draw("VSS", "Box", [P(-2000, -5000), P(2000, 5000)], "M2")
        cut = self.top.shapes(self.layout.layer(*LAYERS["V1"]))
        self.view.transaction("Paste route and cut")
        self.m1.insert(B(5000, -1000, 10000, 1000))
        cut.insert(B(-700, -700, 700, 700))
        self.view.commit()
        self.assertIn("Short", self.editor.rejected)
        self.assertEqual(self.m1.size(), 1)
        self.assertTrue(cut.is_empty())
        self.assertEqual(editor.snapshot(self.top, None).report(True), [])

    def test_repeated_child_edit_checked_in_mirrored_context(self):
        child = self.layout.create_cell("PAIR")
        metal = child.shapes(self.layout.layer(13, 0))
        metal.insert(B(0, 0, 2000, 2000))
        self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans()))
        self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(2, True, 30000, 0)))
        draw.bind(self.editor, "M1", P(1000, 1000), "A")
        draw.bind(self.editor, "M1", P(29000, 1000), "B")
        self.draw("VSS", "Box", [P(22000, 0), P(24000, 2000)])
        self.view.transaction("Extend in both placements")
        metal.insert(B(2000, 0, 4000, 2000))
        self.view.commit()
        self.assertEqual(metal.size(), 2)
        self.assertEqual(self.editor.base.probe("M1", P(27000, 1000)), {"B"})
        self.view.transaction("Short only mirrored placement")
        metal.insert(B(4000, 0, 8000, 2000))
        self.view.commit()
        self.assertIn("Short", self.editor.rejected)
        self.assertIn("VSS", self.editor.rejected)
        self.assertIn("B", self.editor.rejected)
        self.assertEqual(metal.size(), 2)
        self.assertEqual(editor.snapshot(self.top, None).report(True), [])

    def test_hole_vertex_edit_and_concave_shape(self):
        self.draw("GND", "Box", [P(-1000, -1000), P(1000, 1000)])
        ring = pya.Polygon(B(-8000, -8000, 8000, 8000))
        ring.insert_hole(B(-4000, -4000, 4000, 4000))
        self.view.transaction("Paste tagged ring")
        shape = self.m1.insert(ring)
        shape.set_property(editor.NET, editor.PREFIX + "Y")
        self.view.commit()
        self.assertEqual(self.m1.size(), 2)
        self.assertEqual(self.editor.base.probe("M1", P(0, 0)), {"GND"})
        self.assertEqual(self.editor.base.probe("M1", P(7000, 0)), {"Y"})

        def resize_hole(right):
            item = next(s for s in self.m1.each() if editor.tag(s, editor.NET) == "Y")
            poly = pya.Polygon(B(-8000, -8000, 8000, 8000))
            poly.insert_hole(B(-4000, -4000, right, 4000))
            self.view.transaction("Edit hole vertices")
            item.polygon = poly
            self.view.commit()

        resize_hole(2400)
        self.assertEqual(self.editor.rejected, "")
        self.assertEqual(self.editor.base.probe("M1", P(3000, 0)), {"Y"})
        resize_hole(1000)
        self.assertIn("Short", self.editor.rejected)
        self.assertEqual(editor.snapshot(self.top, None).report(True), [])
        self.draw("Y", "Polygon", [P(7000, -1000), P(13000, -1000), P(13000, 6000),
                                   P(11000, 6000), P(11000, 1000), P(7000, 1000)])
        self.assertEqual(self.editor.issues, [])

    def test_native_transform_and_rejected_copy(self):
        self.draw("Y", "Box", [P(0, 0), P(7000, 2000)])
        self.draw("A", "Box", [P(15000, 0), P(17000, 7000)])

        def wire():
            return next(s for s in self.m1.each() if editor.tag(s, editor.NET) == "Y")

        self.view.transaction("Rotate and mirror wire")
        wire().transform(pya.Trans(1, True, 5000, 0))
        self.view.commit()
        self.assertEqual(wire().bbox(), B(5000, 0, 7000, 7000))
        self.view.transaction("Move onto other net")
        wire().transform(pya.Trans(10000, 0))
        self.view.commit()
        self.assertIn("Short", self.editor.rejected)
        self.assertEqual(wire().bbox(), B(5000, 0, 7000, 7000))
        self.editor.rejected = ""
        self.view.transaction("Duplicate over other net")
        copy = self.m1.insert(wire().polygon.transformed(pya.Trans(10000, 0)))
        copy.set_property(editor.NET, editor.PREFIX + "Y")
        self.view.commit()
        self.assertIn("Short", self.editor.rejected)
        self.assertEqual(self.m1.size(), 2)

    def test_pour_of_an_older_version_is_a_wire(self):
        """121 marked generated metal. It keeps its net and edits like any other shape."""
        source = 'penguin:[1,"GND","M1",true,[[0,0],[0,9000],[9000,9000],[9000,0]]]'
        self.m1.insert(B(0, 0, 9000, 9000)).set_properties({editor.NET: "penguin:GND", 121: source})
        self.m1.insert(B(20000, 0, 24000, 9000)).set_properties({editor.NET: "penguin:GND", 121: "penguin:bad"})
        self.editor.refresh()
        self.assertEqual({v.rule for v in self.editor.issues}, {"OPEN"})
        self.assertEqual(self.editor.base.probe("M1", P(1000, 1000)), {"GND"})
        with self.assertRaisesRegex(ValueError, "Short"):
            self.draw("Y", "Box", [P(8000, 0), P(12000, 2000)])
        self.view.transaction("Move old pour")
        next(self.m1.each()).transform(pya.Trans(11000, 0))
        self.view.commit()
        self.assertEqual(self.editor.rejected, "")
        self.editor.refresh()
        self.assertEqual(self.editor.issues, [])
        self.window.cm_undo()
        self.view.transaction("Delete old pour")
        next(self.m1.each()).delete()
        self.view.commit()
        self.assertEqual((self.editor.rejected, self.m1.size()), ("", 1))

    def test_label_names_a_conductor(self):
        """A marked label of an older version still names all of its metal."""
        self.m1.insert(B(0, 0, 10000, 2000))
        draw.bind(self.editor, "M1", P(1000, 1000), "Y")
        self.assertEqual(self.editor.base.probe("M1", P(9000, 1000)), {"Y"})
        self.assertFalse(self.stock(B(10000, 0, 15000, 2000)))
        self.assertEqual(self.editor.base.probe("M1", P(14000, 1000)), {"Y"})

    def test_route_preview_short_and_rule_modes(self):
        self.draw("GND", "Box", [P(0, 0), P(2000, 2000)])
        pts = [P(-4000, 1000), P(6000, 1000)]
        ed = self.editor
        for mode in editor.MODES:
            ed.mode = mode
            faults = draw.check(ed, "A", {"M1": draw.path(pts, 1800)}, drc=False)
            self.assertIn("SHORT", {v.rule for v in faults})
            with self.assertRaisesRegex(ValueError, "Short"):
                self.draw("A", "Route", pts)
            self.assertEqual(self.m1.size(), 1)
        ed.mode = "Enforce"
        narrow = [P(-7000, 0), P(-6000, 2000)]
        with self.assertRaisesRegex(ValueError, "width"):
            self.draw("Y", "Box", narrow)
        ed.mode = "Notify"
        self.draw("Y", "Box", narrow)
        self.assertIn("M1.W1", {v.rule for v in ed.issues})

    def test_wire_with_via_is_one_undo_step(self):
        ed = self.editor
        parts = ed.base.via(P(0, 0), "M1")
        parts["M1"] += draw.path([P(-15000, 0), P(0, 0)], 1800)
        parts["M2"] += draw.path([P(0, 0), P(15000, 0)], 3000)
        draw.add(ed, "Y", parts)
        self.assertEqual(ed.base.probe("M2", P(14000, 0)), {"Y"})
        self.assertEqual(ed.base.probe("M1", P(-14000, 0)), {"Y"})
        self.assertEqual(ed.issues, [])
        self.window.cm_undo()
        self.assertTrue(self.top.bbox().empty())
        self.window.cm_redo()
        self.assertEqual(editor.snapshot(self.top, None).report(True), [])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(EditorTest)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Penguin editor tests failed")
