# SPDX-License-Identifier: GPL-3.0-or-later
"""Metal without a net can be drawn first and connected later, but never bridges two nets."""
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, occurrences, schematic, unconnected, wording

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import examples
from test_keep_drawing import KeepDrawing, gui, hooks, panel, qt, window

B, P, R = pya.Box, pya.Point, pya.Region
T = pya.Trans


class Unconnected(KeepDrawing):
    """Uses the fixture only: pads of net A at x = -12 and of net B at x = 12."""

    def tearDown(self):
        self.key(qt.Key_Escape)

    def settle(self):
        gui.settle()
        panel.tick()

    def rows(self):
        self.settle()
        found = [v for v in self.ed.notices if v.rule == "UNCONNECTED"]
        shown = [panel.issues.item(i).text for i in range(panel.issues.count)]
        self.assertEqual(len([t for t in shown if t.startswith("UNCONNECTED")]), len(found), shown)
        return [(v.layer, str(v.box)) for v in found]

    def draw(self, tool, *points, layer=None):
        if layer:
            node = self.view.begin_layers()
            while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[layer]:
                node.next()
            self.view.current_layer = node
        self.mode(tool)
        for point in points[:-1]:
            self.mouse(*point)
        self.mouse(*points[-1], double=tool != "box")
        return panel.status.text

    def edit(self, operation, reject=None):
        """One transaction that no preview saw, checked by the guard."""
        before = self.content()
        self.view.transaction("Control")
        operation()
        self.view.commit()
        # The dock takes the message over on its next tick.
        rejected, vetoed = self.ed.rejected, self.ed.guard.vetoed
        self.settle()
        self.assertEqual(vetoed, bool(reject), rejected)
        if reject:
            self.assertIn(reject, rejected)
            self.assertEqual(self.content(), before)

    def probe(self, x, y, layer="M1"):
        self.settle()
        return set(self.ed.base.probe(layer, P(round(x * 1000), round(y * 1000))))

    def test_draw_then_connect(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode):
                self.addCleanup(setattr, panel.mode, "currentText", panel.mode.currentText)
                panel.mode.currentText = mode
                self.assertEqual(self.rows(), [])
                before = self.content()
                self.draw("box", (-2, -1), (2, 1))
                self.assertEqual(len(self.content()), len(before) + 1, panel.status.text)
                self.assertEqual(self.probe(0, 0), set())
                self.assertEqual(self.rows(), [("M1", "(-2000,-1000;2000,1000)")])
                # The first connection decides the net.
                self.draw("path", (-12, 0), (0, 0))
                self.assertEqual(self.probe(1, 0), {"A"}, panel.status.text)
                self.assertEqual(self.rows(), [])
                # The second one would join A and B.
                state = self.content()
                self.assertIn("Short: A, B", self.draw("path", (12, 0), (0, 0)))
                self.assertEqual(self.content(), state)
                self.key(qt.Key_Escape)
                self.edit(lambda: self.shapes.insert(B(0, -1000, 12000, 1000)), "Short: A, B")
                self.undo()
                self.assertEqual(self.rows(), [("M1", "(-2000,-1000;2000,1000)")])
                window.call_menu("cm_redo")
                self.assertEqual(self.probe(1, 0), {"A"})
                self.assertEqual(self.rows(), [])
                self.undo()
                self.undo()
                self.assertEqual(self.content(), before)
                self.assertEqual(self.rows(), [])

    def test_chain_and_single_bridge(self):
        """Several loose pieces in a row do not hide the short either."""
        self.edit(lambda: self.shapes.insert(B(-6000, -1000, -2000, 1000)))
        self.edit(lambda: self.shapes.insert(B(2000, -1000, 6000, 1000)))
        self.assertEqual(len(self.rows()), 2)
        self.edit(lambda: self.shapes.insert(B(-2000, -1000, 2000, 1000)))
        self.assertEqual(self.rows(), [("M1", "(-6000,-1000;6000,1000)")])
        self.edit(lambda: self.shapes.insert(B(-9000, -1000, 9000, 1000)), "Short: A, B")
        self.edit(lambda: (self.shapes.insert(B(-9000, -1000, -6000, 1000)),
                           self.shapes.insert(B(6000, -1000, 9000, 1000))), "Short: A, B")
        self.edit(lambda: editor.put(self.top, "B", {"M1": R(B(6000, -1000, 9000, 1000))}))
        self.assertEqual(self.probe(-5, 0), {"B"})
        self.edit(lambda: self.shapes.insert(B(-9000, -1000, -6000, 1000)), "Short: A, B")

    def test_other_layers(self):
        """The same through a via, where no metal of the layer touches."""
        m2, v1 = (self.top.shapes(self.top.layout().layer(*editor.LAYERS[k])) for k in ("M2", "V1"))
        self.view.set_config("edit-path-width", "4")
        self.assertNotIn("Rejected", self.draw("path", (-14, 0), (14, 0), layer="M2"))
        self.assertEqual([r[0] for r in self.rows()], ["M2"])
        self.edit(lambda: v1.insert(B(-12700, -700, -11300, 700)))
        self.assertEqual(self.probe(5, 0, "M2"), {"A"})
        self.assertEqual(self.rows(), [])
        self.edit(lambda: v1.insert(B(11300, -700, 12700, 700)), "Short: A, B")
        self.assertEqual((m2.size(), v1.size()), (1, 1))
        self.draw("box", (-2, 4), (2, 6), layer="GC")
        self.assertEqual([r[0] for r in self.rows()], ["GC"], panel.status.text)
        # The missing contact stays listed.
        self.assertIn("GA.CO", {v.rule for v in self.ed.issues})

    def test_bent_gate_poly(self):
        """The missing contact waits for any outline, not only for a box."""
        gc, m1, co = (self.top.shapes(self.top.layout().layer(*editor.LAYERS[k])) for k in ("GC", "M1", "CO"))
        self.view.set_config("edit-path-width", "2")
        before = self.content()
        self.assertNotIn("Rejected", self.draw("path", (-4, 4), (4, 4), (4, -4), layer="GC"))
        self.assertEqual(([r[0] for r in self.rows()], gc.size()), (["GC"], 1), panel.status.text)
        self.undo()
        self.assertNotIn("Rejected", self.draw("polygon", (-4, 4), (4, 4), (4, -4), (2, -4), (2, 2), (-4, 2), layer="GC"))
        self.assertEqual(([r[0] for r in self.rows()], gc.size()), (["GC"], 1), panel.status.text)
        self.undo()
        self.assertEqual(self.content(), before)

        ring = pya.Polygon(B(-5000, -5000, 5000, 5000))
        ring.insert_hole(B(-3000, -3000, 3000, 3000))
        self.edit(lambda: gc.insert(ring))
        self.undo()
        # A strip, then a second one that touches it.
        self.edit(lambda: gc.insert(B(-5000, 3000, 5000, 5000)))
        self.edit(lambda: gc.insert(B(3000, -5000, 5000, 3000)))
        self.assertEqual(len(self.rows()), 1)
        self.undo()
        self.undo()
        # With its contact landing the poly is floating, but still unconnected.
        def landing():
            gc.insert(B(-1700, -1700, 1700, 1700))
            gc.insert(B(-1000, 1700, 1000, 6000))
            co.insert(B(-500, -500, 500, 500))
            m1.insert(B(-1500, -1500, 1500, 1500))
        self.edit(landing)
        self.assertIn("GC.ANT", {v.rule for v in self.ed.issues})
        self.assertEqual(len(self.rows()), 1)

    def test_rules_still_apply(self):
        before = self.content()
        self.assertIn("M1.W1", self.draw("box", (0, 0), (4, 1)))
        self.key(qt.Key_Escape)
        self.assertIn("M1.S1", self.draw("box", (0, 0), (8, 2)))
        self.assertEqual(self.content(), before)

    def test_move_and_delete(self):
        self.draw("box", (-2, -1), (2, 1))
        piece, = [s for s in self.shapes.each() if not editor.tag(s, editor.NET) and s.bbox().center() == P()]
        self.mode("move")
        self.mouse(0, 0)
        self.mouse(0, -4)
        self.assertEqual(self.rows(), [("M1", "(-2000,-5000;2000,-3000)")], panel.status.text)
        self.undo()
        self.assertEqual(self.rows(), [("M1", "(-2000,-1000;2000,1000)")])
        # Onto the pad of net A: it takes the net. Across both nets: a short.
        piece, = [s for s in self.shapes.each() if s.bbox().center() == P() and not editor.tag(s, editor.NET)]
        self.edit(lambda: piece.transform(T(-8000, 0)))
        self.assertEqual((self.probe(-7, 0), self.rows()), ({"A"}, []))
        self.undo()
        self.edit(lambda: self.shapes.insert(B(2000, -1000, 9000, 1000)))
        self.assertEqual(self.probe(0, 0), {"B"})
        self.undo()
        piece, = [s for s in self.shapes.each() if s.bbox().center() == P() and not editor.tag(s, editor.NET)]
        self.edit(piece.delete)
        self.assertEqual(self.rows(), [])

    def test_save_and_reopen(self):
        self.edit(lambda: self.shapes.insert(B(-2000, -1000, 2000, 1000)))
        expected = self.rows()
        with tempfile.TemporaryDirectory() as folder:
            for suffix in ("gds", "oas"):
                path = str(Path(folder) / ("saved." + suffix))
                self.top.layout().write(path)
                copy = pya.Layout()
                copy.read(path)
                state = editor.snapshot(copy.cell(self.top.name), None)
                found = [(v.layer, str(v.box)) for v in unconnected.find(state)[0]]
                self.assertEqual(found, expected)

    def test_unknown_devices_stay_protected(self):
        """The terminals of a transistor without labels are not plain metal."""
        layout = self.top.layout()

        def add(layer, box):
            self.top.shapes(layout.layer(*editor.LAYERS[layer])).insert(box)

        panel.protected.checked = False
        self.addCleanup(setattr, panel.protected, "checked", True)
        add("AN", B(-6000, -26000, 6000, -20000))
        add("GC", B(-500, -28000, 500, -18000))
        for x in (-4000, 4000):
            add("M1", B(x - 1300, -24300, x + 1300, -21700))
            add("CO", B(x - 500, -23500, x + 500, -22500))
        self.settle()
        panel.protected.checked = True
        self.settle()
        self.assertEqual(self.rows(), [])
        base = self.ed.base
        self.assertFalse(base.loose("GC", P(0, -19000)))
        self.assertFalse(base.loose("M1", P(4000, -23000)))
        self.edit(lambda: self.shapes.insert(B(-4000, -24000, 4000, -22000)), "Unassigned M1")
        self.edit(lambda: editor.put(self.top, "A", {"M1": R(B(4000, -24000, 9000, -22000))}), "unassigned M1")
        # Without the rules, the missing owner alone has to stop it.
        self.ed.mode = "Post Edit"
        self.addCleanup(setattr, self.ed, "mode", "Enforce")
        self.edit(lambda: add("GC", B(-500, -18000, 500, -14000)), "Unassigned GC")

    def test_summary(self):
        def summary():
            return unconnected.summary(self.ed, dict(lvs_match=True))
        self.assertEqual(summary(), "")
        self.edit(lambda: self.shapes.insert(B(-2000, -1000, 2000, 1000)))
        self.assertIn("1 unconnected metal shape,", summary())
        self.assertEqual(unconnected.summary(self.ed, dict(lvs_match=None)), "")
        # A result can arrive after Undo or Redo and before the dock extracts again.
        for symbol, before, now in (("cm_undo", 1, ""), ("cm_redo", 0, "1 unconnected metal shape,")):
            window.call_menu(symbol)
            self.assertEqual(len(unconnected.find(self.ed.base)[0]), before)
            self.assertIn(now, summary())
            self.assertEqual(bool(summary()), bool(now))
            self.settle()


class InParent(unittest.TestCase):
    """A child cell placed several times. Only the parent may connect its metal."""

    def setUp(self):
        self.addCleanup(setattr, wording, "language", wording.language)
        wording.language = "en"
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.parent = panel.generate(examples.make(folder.name)["hierarchy"])
        self.addCleanup(window.close_current_view)
        self.view = self.parent.view
        placed = schematic._instances(self.parent.top, self.parent.project)
        self.cell = placed["pg1:x2:block"].cell
        # Far apart, one of them mirrored and rotated.
        for i, inst in enumerate(sorted((v for v in placed.values() if v.cell_index == self.cell.cell_index()),
                                        key=lambda v: schematic.instance_name(v))):
            inst.trans = T(i, bool(i), 500000 * (i + 1), 500000)
        self.parent.refresh()
        self.poses = {path: pose for path, pose in occurrences._paths(
            self.parent.top, self.cell.cell_index(), set(self.cell.caller_cells()),
            self.parent.top.name, pya.ICplxTrans())}
        self.assertGreater(len(self.poses), 1)
        self.metal = B(40000, 0, 44000, 4000)
        self.show(self.cell)
        self.edit(self.cell, self.metal)

    def show(self, cell):
        panel.scope.currentText = cell.name
        panel.buttons["Edit cell"].click()
        gui.settle()
        panel.tick()
        self.assertEqual(panel.ed.top.name, cell.name)

    def edit(self, cell, box, net=None):
        self.view.transaction("Draw")
        if net:
            editor.put(cell, net, {"M1": R(box)})
        else:
            cell.shapes(cell.layout().layer(*editor.LAYERS["M1"])).insert(box)
        self.view.commit()
        self.assertFalse(panel.ed.guard.vetoed, panel.ed.rejected)
        gui.settle()
        panel.tick()

    def rows(self):
        self.show(self.cell)
        self.assertIs(panel.ed.parent, self.parent)
        return [v for v in panel.ed.notices if v.rule in ("UNCONNECTED", "PARENT") and v.box == self.metal]

    def test_parent_connection(self):
        row, = self.rows()
        self.assertEqual(row.rule, "UNCONNECTED")
        self.assertIn("1 unconnected", panel.results.text)
        cover = B(self.metal.left + 1000, 1000, self.metal.right + 10000, 3000)
        done = []
        # Metal of the parent without a net connects nothing.
        path, pose = next(iter(self.poses.items()))
        self.show(self.parent.top)
        self.edit(self.parent.top, pose * cover)
        self.assertEqual([v.rule for v in self.rows()], ["UNCONNECTED"])
        self.show(self.parent.top)
        window.call_menu("cm_undo")
        for path, pose in self.poses.items():
            self.show(self.parent.top)
            self.edit(self.parent.top, pose * cover, "Y")
            done.append(path)
            row, = self.rows()
            self.assertEqual(row.rule, "PARENT")
            self.assertIn(", ".join(done), row.message)
            self.assertIn("net Y", row.message)
            self.assertEqual("unconnected in" in row.message, len(done) < len(self.poses), row.message)
            self.assertNotIn("unconnected", panel.results.text)
        # Undo in the parent, without waiting for its extraction.
        for _ in done:
            window.call_menu("cm_undo")
        panel.ed.refresh()
        self.assertEqual([v.rule for v in self.rows()], ["UNCONNECTED"])


if __name__ == "__main__":
    names = [n for n in Unconnected.__dict__ if n.startswith("test_")]
    cases = [*map(Unconnected, names), InParent("test_parent_connection")]
    if not unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(cases)).wasSuccessful():
        raise RuntimeError("Drawing unconnected metal failed")
