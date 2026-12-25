# SPDX-License-Identifier: GPL-3.0-or-later
"""Legal snaps common to every caller placement and selected shape (#63).

Synthetic offscreen Qt input on a shared definition placed rotated (x1)
and mirrored (x2), and on a top-level well and wire selection. Each case
compares the hover preview, the commit, both extractions, Undo/Redo and a
GDS/OASIS reload. ``test_routed_signoff`` reloads a complete routed chain
and runs the official DRC and strict LVS.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic, stock_preview, streams, ui, verify

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import draw
import examples
import test_stock_gui as gui

B, P, T, R = pya.Box, pya.Point, pya.Trans, pya.Region
panel, hooks = ui.panel, stock_preview.hooks
EDGE = B(85000, 98000, 91000, 102000)


def findings(physical):
    """Unrouted synthetic nets stay OPEN. Every other finding is an error."""
    report = physical.report(True)
    return sorted(v.nets for v in report if v.rule == "OPEN"), [v for v in report if v.rule != "OPEN"]


def reload_clean(test, top, project=None):
    """Write GDS and OASIS, read them back and compare the extraction."""
    expected = editor.snapshot(top, project)
    opens, errors = findings(expected)
    test.assertFalse(errors)
    with tempfile.TemporaryDirectory() as folder:
        for suffix in ("gds", "oas"):
            path = Path(folder) / f"shared.{suffix}"
            top.layout().write(str(path))
            layout = pya.Layout()
            layout.read(str(path))
            again = editor.snapshot(layout.cell(top.name), project)
            test.assertEqual(findings(again), (opens, []), suffix)
            for name in ("M1", "M2", "WN"):
                test.assertTrue((again.layers[name] ^ expected.layers[name]).is_empty(), (suffix, name))


class SharedLandmarks(unittest.TestCase):
    mouse, mode, command, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        if os.environ.get("PENGUIN_RESULTS"):
            root = Path(os.environ["PENGUIN_RESULTS"])
            root.mkdir(parents=True, exist_ok=True)
            gui.results = Path(tempfile.mkdtemp(prefix="shared-landmarks-", dir=root))
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.project = schematic.read(examples.make(folder.name)["hierarchy"])

    def fixture(self, *, x1=None, x2=None, overlap=False, group=False, diagonal=False, joined=(), via=False):
        """Parent GND obstacles limit the child's right edge per placement.

        ``x1``/``x2`` give the obstacle's left edge in child DBU. ``joined``
        adds unselected M1 of the same net to the child. ``via`` puts a V1
        with its M2 landing in the edited shape.
        """
        cv = gui.window.create_layout("TR-1um", 1)
        self.addCleanup(gui.window.close_current_view)
        self.view = gui.window.current_view()
        self.addCleanup(self.view.cancel)
        layout = cv.layout()
        self.root = layout.create_cell(self.project["cell"])
        cv.cell = self.root
        schematic.apply(self.root, self.project)
        blocks = schematic._instances(self.root, self.project)
        one, two = (blocks["pg1:" + name + ":block"] for name in ("x1", "x2"))
        one.trans = T(3, False, -500000, 500000)
        two.trans = T(1, True, 500000, 500000)
        self.one, self.two = one.trans, two.trans
        self.cell = one.cell
        self.assertEqual(two.cell, self.cell)
        self.assertTrue(self.two.is_mirror() and self.one.rot == 3)
        editor.put(self.cell, "A", {"M1": R(EDGE)})
        if overlap:
            # An unselected overlapping record keeps its own attribute.
            metal = self.cell.shapes(layout.layer(*editor.LAYERS["M1"]))
            shape = metal.insert(B(86000, 99000, 90000, 101000))
            shape.set_property(editor.NET, editor.PREFIX + "A")
            shape.set_property(91, "under")
        for box in joined:
            metal = self.cell.shapes(layout.layer(*editor.LAYERS["M1"]))
            metal.insert(box).set_property(editor.NET, editor.PREFIX + "A")
        if via:
            for name, box in (("V1", B(86000, 99300, 87400, 100700)), ("M2", B(85000, 98300, 88400, 101700))):
                shape = self.cell.shapes(layout.layer(*editor.LAYERS[name])).insert(box)
                if name == "M2":
                    shape.set_property(editor.NET, editor.PREFIX + "A")
        for trans, left in ((self.one, x1), (self.two, x2)):
            if left is not None:
                editor.put(self.root, "GND", {"M1": R(trans * B(left, 96000, left + 5000, 104000))})
        if group:
            shapes = self.cell.shapes(layout.layer(*editor.LAYERS["M2"]))
            wire = shapes.insert(B(85000, 104000, 91000, 108000))
            wire.set_property(editor.NET, editor.PREFIX + "A")
            wire.set_property(91, "group")
            editor.put(self.root, "GND", {"M2": R(self.one * B(group, 104000, group + 5000, 108000))})
        if diagonal:
            # A corner-to-corner M1 neighbour outside the common projection.
            editor.put(self.root, "GND", {"M1": R(self.one * B(108400, 102800, 112000, 106000))})
        self.parent = panel.add_editor(self.view, self.root, self.project)
        panel.scope.currentText = self.cell.name
        panel.buttons["Edit cell"].click()
        self.ed = panel.ed
        self.assertIs(self.ed.parent, self.parent)
        self.view.zoom_box(pya.DBox(80, 88, 120, 112))
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.snap.checked = True
        gui.settle()
        panel.tick()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.before = verify.revision(self.root)
        self.original = self.state()
        self.opens = {ed: findings(ed.base) for ed in (self.ed, self.parent)}
        for opens, errors in self.opens.values():
            self.assertFalse(errors)
        gui.record(case=self._testMethodName, original=self.before, x1=str(self.one), x2=str(self.two))

    def state(self):
        layout = self.root.layout()
        return {cell.name: (sorted((inst.cell_index, str(inst.cell_inst), inst.prop_id)
                                   for inst in cell.each_inst()),
                            sorted((layer, str(s), s.prop_id) for layer in layout.layer_indexes()
                                   for s in cell.shapes(layer).each()))
                for cell in layout.each_cell()}

    def select(self, name):
        context = panel.context
        context.choice.currentIndex = next(i for i, item in enumerate(context.items)
                                           if item.path.endswith("/" + name))
        self.assertEqual(context.current().transform.is_mirror(), name == "x2")

    def start(self, *points):
        self.mode("partial")
        for x, y in points[:-1]:
            self.mouse(x, y, mods=gui.qt.ShiftModifier)
        self.mouse(*points[-1])

    def hover(self, x, y=100):
        self.mouse(x, y, click=False)
        status = panel.status.text
        self.assertIs(hooks.ed, self.ed, status)
        self.assertNotIn("unavailable", status)
        self.assertEqual(verify.revision(self.root), self.before)
        gui.record(status=status, guides=len(hooks.guides), markers=len(hooks.markers))
        return status

    def preview(self):
        return {key[0]: poly.bbox() for key, poly in hooks.move.final[2].items()}

    def checked(self, x, y=100):
        """Commit, compare both extractions, Undo/Redo and the reload."""
        self.mouse(x, y)
        self.assertFalse(self.parent.guard.vetoed, self.parent.rejected)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertFalse(self.view.is_transacting())
        for ed in (self.ed, self.parent):
            current = editor.snapshot(ed.top, ed.project)
            self.assertTrue(current.same_inputs(ed.base))
            self.assertEqual(findings(current), self.opens[ed])
        reload_clean(self, self.root, self.parent.project)
        after = self.state()
        self.assertNotEqual(after, self.original)
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)
        self.command("cm_redo")
        self.assertEqual(self.state(), after)
        gui.record(committed=verify.revision(self.root))
        return after

    def shape(self, layer, prop=None):
        """Records of the edited stub, or those carrying attribute ``prop``.

        The generated block has its own device metal elsewhere in the cell.
        """
        shapes = self.cell.shapes(self.cell.layout().find_layer(*editor.LAYERS[layer]))
        if prop is None:
            return [s for s in shapes.each() if s.bbox().left == EDGE.left]
        return [s for s in shapes.each() if s.property(91) == prop]

    def test_mirrored_common_edge(self):
        # x2 (mirrored) limits the right edge to 107.4 µm, x1 to 107.5 µm.
        self.fixture(x1=108900, x2=108800)
        self.start((91, 100))
        seen = None
        for name in ("x1", "x2"):
            self.select(name)
            status = self.hover(107.2)
            self.assertIn("M1.S1 1.4 µm · " + self.root.name + "/x2", status)
            self.assertIn("Common Δx from original ≤ 16.4 µm", status)
            self.assertIn("snapped", status)
            self.assertTrue(hooks.guides)
            self.assertFalse(hooks.faults)
            self.assertEqual(self.preview(), {"M1": B(85000, 98000, 107400, 102000)})
            if seen:
                self.assertEqual(status, seen)
            seen = status
        self.checked(107.2)
        self.assertEqual([s.bbox() for s in self.shape("M1")], [B(85000, 98000, 107400, 102000)])


    def test_parent_only_violation(self):
        # The raw pointer is legal in the child and in x1, only x2 fails.
        self.fixture(x1=108900, x2=108800)
        self.start((91, 100))
        panel.snap.checked = False
        status = self.hover(107.5)
        self.assertTrue(hooks.faults, status)
        self.assertEqual({f.rule for f in hooks.faults}, {"M1.S1"})
        self.assertTrue(all(self.root.name + "/x2" in f.message for f in hooks.faults), status)
        self.assertFalse(any("/x1" in f.message for f in hooks.faults), status)
        self.assertFalse(self.ed.base.check("A", {"M1": R(B(85000, 98000, 107500, 102000))}))
        panel.snap.checked = True
        status = self.hover(107.5)
        self.assertIn("Shared Δx", status)
        self.assertIn("snapped", status)
        self.assertFalse(hooks.faults)
        self.assertEqual(self.preview(), {"M1": B(85000, 98000, 107400, 102000)})
        self.checked(107.5)
        self.assertEqual([s.bbox() for s in self.shape("M1")], [B(85000, 98000, 107400, 102000)])

    def test_no_common_range(self):
        # x2 already sits at the minimum space. No outward edge is legal.
        self.fixture(x1=108900, x2=92400)
        self.start((91, 100))
        seen = None
        for name in ("x1", "x2"):
            self.select(name)
            status = self.hover(91.3)
            self.assertIn("No shared snap within range", status)
            self.assertIn("No common range from original · " + self.root.name
                          + "/x2 · M1 M1.S1 1.4 µm needs Δx ≤ 0 µm · Drag side needs Δx ≥ 0.1 µm"
                          + " · short by 0.1 µm", status)
            self.assertNotIn("/x1 · M1 M1.S1", status)
            self.assertTrue(hooks.faults)
            self.assertFalse(hooks.guides)
            self.assertEqual(self.preview(), {"M1": B(85000, 98000, 91300, 102000)})
            if seen:
                self.assertEqual(status, seen)
            seen = status
        self.mouse(91.3, 100)
        self.assertTrue(self.parent.guard.vetoed)
        self.assertEqual(self.state(), self.original)
        panel.tick()
        self.key(gui.qt.Key_Escape)
        # Legal control in the same layout: shrinking the edge commits.
        self.start((91, 100))
        status = self.hover(90.5)
        self.assertFalse(hooks.faults, status)
        self.assertNotIn("No common", status)
        self.checked(90.5)
        self.assertEqual([s.bbox() for s in self.shape("M1")], [B(85000, 98000, 90500, 102000)])

    def test_wrong_connection_withheld(self):
        # 107.4 µm clears x2 but comes 1.28 µm from a diagonal x1 corner.
        self.fixture(x2=108800, diagonal=True)
        self.start((91, 100))
        status = self.hover(107.2)
        self.assertIn("No common snap · At Δ (0.2, 0) µm", status)
        self.assertIn(self.root.name + "/x1", status)
        self.assertIn("M1.S1", status)
        self.assertNotIn("snapped", status)
        self.assertFalse(hooks.guides)
        self.assertFalse(hooks.faults)
        self.assertEqual(self.preview(), {"M1": B(85000, 98000, 107200, 102000)})
        self.checked(107.2)
        self.assertEqual([s.bbox() for s in self.shape("M1")], [B(85000, 98000, 107200, 102000)])

    def test_overlapping_shape(self):
        self.fixture(x1=108900, x2=108800, overlap=True)
        self.start((91, 100))
        status = self.hover(107.2)
        self.assertIn("M1.S1 1.4 µm · " + self.root.name + "/x2", status)
        self.assertIn("snapped", status)
        self.assertFalse(hooks.faults)
        self.assertEqual(self.preview(), {"M1": B(85000, 98000, 107400, 102000)})
        self.checked(107.2)
        under, = self.shape("M1", "under")
        self.assertEqual(under.bbox(), B(86000, 99000, 90000, 101000))
        self.assertEqual([s.bbox() for s in self.shape("M1")], [B(85000, 98000, 107400, 102000)])

    def test_joined_metal(self):
        # Unselected metal across or against the dragged edge is no obstacle.
        for left in (88000, 91000):
            with self.subTest(left=left):
                self.fixture(x1=108900, x2=108800, joined=[B(left, 99000, 95000, 101000)])
                self.start((91, 98.5))
                status = self.hover(108.3, 98.5)
                self.assertEqual({f.rule for f in hooks.faults}, {"M1.S1"})
                self.assertNotIn("No common range", status)
                status = self.hover(107.2, 98.5)
                self.assertIn("Common Δx from original ≤ 16.4 µm · snapped", status)
                self.assertEqual(self.preview(), {"M1": B(85000, 98000, 107400, 102000)})
                self.checked(107.2, 98.5)

    def test_joined_metal_inward(self):
        self.fixture(x1=108900, x2=108800, joined=[B(88000, 99000, 95000, 101000)])
        self.start((91, 98.5))
        status = self.hover(89.7, 98.5)
        self.assertNotIn("snapped", status)
        self.assertNotIn("Common", status)
        self.assertFalse(hooks.faults)
        self.assertEqual(self.preview(), {"M1": B(85000, 98000, 89700, 102000)})
        self.checked(89.7, 98.5)
        self.assertEqual([s.bbox() for s in self.shape("M1")], [B(85000, 98000, 89700, 102000)])

    def test_joined_metal_left(self):
        """M1.S1 only counts once the edge has left the joined metal.

        Its limit (≤ -3.4) and V1.M1 (≥ -2.6) have no common range, but the
        edge can also stay in the joined metal, up to -2.0.
        """
        self.fixture(joined=[B(89000, 97000, 95000, 103000)], via=True)
        self.start((91, 100))
        self.mouse(88.2, 100, click=False)
        self.assertNotIn("No common range", panel.status.text)
        self.assertIn("M1.S1", panel.status.text)
        self.mouse(89.1, 100, click=False)
        self.assertIn("snapped", panel.status.text)
        self.assertNotIn("≤ -3.4", panel.status.text)
        self.checked(89.1)
        self.assertIn(B(85000, 98000, 89000, 102000), [s.bbox() for s in self.shape("M1")])

    def test_joined_metal_left_illegal(self):
        self.fixture(joined=[B(89000, 97000, 95000, 103000)], via=True)
        self.start((91, 100))
        self.mouse(88.2, 100)
        self.assertTrue(self.parent.guard.vetoed)
        self.assertEqual(self.state(), self.original)

    def test_joined_notch(self):
        # A same-net arm ahead of the edge is still a real M1.S1 notch.
        arm = B(85000, 90000, 88000, 99000), B(85000, 90000, 109000, 93000), B(105000, 90000, 109000, 104000)
        self.fixture(joined=arm)
        self.start((91, 101))
        panel.snap.checked = False
        self.hover(104, 101)
        self.assertIn("M1.S1", {f.rule for f in hooks.faults})
        self.mouse(104, 101)
        self.assertTrue(self.parent.guard.vetoed)
        self.assertEqual(self.state(), self.original)
        panel.tick()
        self.key(gui.qt.Key_Escape)
        panel.snap.checked = True
        self.start((91, 101))
        status = self.hover(103.4, 101)
        self.assertIn("M1.S1 1.4 µm", status)
        self.assertIn("Common Δx from original ≤ 12.6 µm · snapped", status)
        self.assertFalse(hooks.faults)
        self.checked(103.4, 101)
        self.assertIn(B(85000, 98000, 103600, 102000), [s.bbox() for s in self.shape("M1")])

    def test_selected_fixed_edge(self):
        # The left edge of the second selected shape does not move.
        self.fixture(joined=[B(100000, 98000, 104000, 102000)])
        self.start((91, 100), (104, 100), (91, 100))
        status = self.hover(98.5)
        self.assertIn("M1.S1 1.4 µm", status)
        self.assertIn("Common Δx from original ≤ 7.6 µm · snapped", status)
        self.assertFalse(hooks.faults)
        self.checked(98.5)
        self.assertEqual([s.bbox() for s in self.shape("M1")], [B(85000, 98000, 98600, 102000)])

    def test_attributed_multi_selection(self):
        # x2 limits M1 to 107.4 µm, x1 the selected M2 edge to 107.3 µm.
        self.fixture(x2=108800, group=109300)
        self.start((91, 100), (91, 106), (91, 100))
        status = self.hover(107.2)
        self.assertIn("M2.S1 2 µm · " + self.root.name + "/x1", status)
        self.assertIn("Common Δx from original ≤ 16.3 µm", status)
        self.assertIn("snapped", status)
        self.assertFalse(hooks.faults)
        self.assertEqual(self.preview(), {"M1": B(85000, 98000, 107300, 102000),
                                          "M2": B(85000, 104000, 107300, 108000)})
        self.checked(107.2)
        wire, = self.shape("M2", "group")
        self.assertEqual(wire.bbox(), B(85000, 104000, 107300, 108000))
        self.assertEqual(editor.tag(wire, editor.NET), "A")
        self.assertEqual([s.bbox() for s in self.shape("M1")], [B(85000, 98000, 107300, 102000)])

    def test_legal_control(self):
        # No landmark within reach: the pointer commits unchanged.
        self.fixture(x1=108900, x2=108800)
        self.start((91, 100))
        status = self.hover(100)
        self.assertNotIn("snapped", status)
        self.assertNotIn("No common", status)
        self.assertFalse(hooks.faults)
        self.assertFalse(hooks.guides)
        self.assertEqual(self.preview(), {"M1": B(85000, 98000, 100000, 102000)})
        self.checked(100)
        self.assertEqual([s.bbox() for s in self.shape("M1")], [B(85000, 98000, 100000, 102000)])


class MixedSelection(unittest.TestCase):
    """A top-level well and wire selection, with an unselected overlap."""
    mouse, mode, command = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()

    def setUp(self):
        cv = gui.window.create_layout("TR-1um", 1)
        self.addCleanup(gui.window.close_current_view)
        self.view = gui.window.current_view()
        self.addCleanup(self.view.cancel)
        layout = cv.layout()
        self.top = layout.create_cell("MIXED")
        cv.cell = self.top
        self.wells = self.top.shapes(layout.layer(*editor.LAYERS["WN"]))
        well = self.wells.insert(B(-6000, 4000, 6000, 16000))
        well.set_property(91, "well")
        self.wells.insert(B(-6000, -24000, 6000, -14000))
        self.metal = self.top.shapes(layout.layer(*editor.LAYERS["M1"]))
        wire = self.metal.insert(B(8000, 4000, 12000, 11000))
        wire.set_property(editor.NET, editor.PREFIX + "A")
        wire.set_property(91, "wire")
        fixed = self.metal.insert(B(8500, 6500, 11500, 10000))
        fixed.set_property(editor.NET, editor.PREFIX + "A")
        fixed.set_property(91, "fixed")
        editor.put(self.top, "B", {"M1": R(B(8000, -12000, 12000, -3300))})
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(-20, -26, 20, 18))
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.snap.checked = True
        panel.mode.currentText = "Enforce"
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.original = self.state()
        self.mode("partial")
        self.mouse(0, 4, mods=gui.qt.ShiftModifier)
        self.mouse(10, 4, mods=gui.qt.ShiftModifier)
        self.mouse(0, 4)

    def state(self):
        return sorted((str(s), s.prop_id) for shapes in (self.wells, self.metal) for s in shapes.each())

    def test_mixed_legal_landmark(self):
        # The wire's M1.S1 (−1.9 µm) binds before the well's WN.S7 (−2 µm).
        self.mouse(0.4, -1.8, click=False)
        status = panel.status.text
        gui.record(status=status)
        self.assertEqual(self.state(), self.original)
        self.assertIn("M1.S1 1.4 µm · Common Δy from original ≥ -5.9 µm · snapped", status)
        self.assertFalse(hooks.faults)
        self.assertTrue(hooks.guides)
        self.assertEqual({k[0]: p.bbox().bottom for k, p in hooks.move.final[2].items()},
                         {"WN": -1900, "M1": -1900})
        self.mouse(0.4, -1.8)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        for shapes, prop in ((self.wells, "well"), (self.metal, "wire")):
            shape, = [s for s in shapes.each() if s.property(91) == prop]
            self.assertEqual(shape.bbox().bottom, -1900)
        fixed, = [s for s in self.metal.each() if s.property(91) == "fixed"]
        self.assertEqual(fixed.bbox(), B(8500, 6500, 11500, 10000))
        current = editor.snapshot(self.top, None)
        self.assertTrue(current.same_inputs(self.ed.base))
        self.assertFalse(current.report(True))
        reload_clean(self, self.top)
        after = self.state()
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)
        self.command("cm_redo")
        self.assertEqual(self.state(), after)


class DerivedLimits(unittest.TestCase):
    """Rules against another mask, for a top-level multiple selection."""
    mouse, mode, command = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()

    def build(self, shapes, view, *points):
        cv = gui.window.create_layout("TR-1um", 1)
        self.addCleanup(gui.window.close_current_view)
        self.view = gui.window.current_view()
        self.addCleanup(self.view.cancel)
        self.top = cv.layout().create_cell("DERIVED")
        cv.cell = self.top
        for layer, box, net in shapes:
            shape = self.top.shapes(cv.layout().layer(*editor.LAYERS[layer])).insert(box)
            if net:
                shape.set_property(editor.NET, editor.PREFIX + net)
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(view)
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.snap.checked = True
        panel.mode.currentText = "Enforce"
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.original = self.state()
        self.mode("partial")
        for point in points:
            self.mouse(*point, mods=gui.qt.ShiftModifier)
        self.mouse(*points[0])

    def state(self):
        return sorted((layer, str(s), s.prop_id) for layer in self.top.layout().layer_indexes()
                      for s in self.top.shapes(layer).each())

    def hover(self, x, y):
        self.mouse(x, y, click=False)
        self.assertIs(hooks.ed, self.ed, panel.status.text)
        self.assertEqual(self.state(), self.original)
        gui.record(status=panel.status.text)
        return panel.status.text

    def test_well_enclosure_under_wire(self):
        # The selected well and wire both cover the AP that limits the well.
        self.build([("WN", B(-12000, 4000, 12000, 24000), None), ("AP", B(-2000, 13000, 2000, 17000), None),
                    ("M1", B(-3000, 4000, 3000, 18000), "A")], pya.DBox(-20, -20, 20, 26), (8, 4), (0, 4))
        status = self.hover(8, 5.8)
        self.assertIn("AP.WN 7 µm · Common Δy from original ≤ 2 µm · snapped", status)
        self.assertFalse(hooks.faults)
        self.assertEqual({k[0]: p.bbox().bottom for k, p in hooks.move.final[2].items()},
                         {"WN": 6000, "M1": 6000})
        self.mouse(8, 5.8)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertFalse(editor.snapshot(self.top, None).report(True))
        after = self.state()
        self.assertNotEqual(after, self.original)
        self.command("cm_undo")
        self.assertEqual(self.state(), self.original)
        self.command("cm_redo")
        self.assertEqual(self.state(), after)

    def test_enclosure_by_joined_metal(self):
        # The A wire ends short of the margin, but unselected A metal fills
        # it. Only the via of B limits the common drag, by more than the
        # search range, so there is a common range and no clash to report.
        wires = {
            "via": ([("M1", B(0, -6000, 3900, 2000), "A"), ("V1", B(2000, -700, 3400, 700), None),
                     ("M2", B(0, -2000, 4600, 2000), "A"), ("M1", B(500, -1800, 9000, 1800), "A"),
                     ("M1", B(0, 8000, 3900, 16000), "B"), ("V1", B(1300, 9300, 2700, 10700), None),
                     ("M2", B(-300, 8000, 4600, 12000), "B")],
                    pya.DBox(-20, -20, 20, 26), (3.9, -5), (3.9, 15), 2.8),
            "pad": ([("M1", B(-20000, -20000, 104900, 20000), "A"), ("M1", B(-10000, -65000, 120000, 65000), "A"),
                     ("M2", B(-10000, -65000, 120000, 65000), "A"), ("V1", B(10000, -45000, 100000, 45000), None),
                     ("PO", B(10000, -45000, 100000, 45000), None), ("M1", B(96000, 82000, 104900, 92000), "B"),
                     ("V1", B(98500, 83300, 99900, 84700), None), ("M2", B(96000, 82000, 101000, 86000), "B")],
                    pya.DBox(80, -30, 110, 95), (104.9, -19), (104.9, 90), 100),
        }
        for name, (shapes, view, first, second, x) in wires.items():
            with self.subTest(name):
                self.build(shapes, view, first, second)
                self.assertFalse([v for v in self.ed.base.report(True) if v.rule != "OPEN"])
                status = self.hover(x, first[1])
                self.assertEqual({f.rule for f in hooks.faults}, {"V1.M1"}, status)
                self.assertIn("No shared snap within range", status)
                self.assertNotIn("No common range", status)
                self.mouse(x, first[1])
                self.assertTrue(self.ed.guard.vetoed)
                self.assertEqual(self.state(), self.original)


class RoutedSignoff(unittest.TestCase):
    """The legal landmark on a complete routed chain passes official checks."""
    mouse, mode, command = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()

    def test_routed_signoff(self):
        folder = Path(tempfile.mkdtemp(prefix="shared-signoff-", dir=os.environ.get("PENGUIN_RESULTS")))
        parent = panel.generate(examples.make(folder)["hierarchy"])
        self.addCleanup(gui.window.close_current_view)
        second = schematic._instances(parent.top, parent.project)["pg1:x2:block"]
        second.trans = T(2, True, 0, 0)
        parent.refresh()
        channels.place_and_route(panel)
        # A mirrored parent-only GND stop limits the child's A stub.
        for box in (B(-16000, 54000, 15000, 57400), B(-16000, 48000, -12000, 57400)):
            placed = second.trans * box
            draw.box(parent, "GND", "M2", placed.p1, placed.p2)
        panel.scope.currentText = second.cell.name
        panel.buttons["Edit cell"].click()
        child = panel.ed
        self.assertIs(child.parent, parent)
        box = min((p.bbox() for p in child.base.layers["M2"].each_merged()), key=lambda b: b.left)
        a = P(box.left + 1000, box.center().y)
        b = P(box.left - 4000, a.y)
        name, = child.base.probe("M2", a)
        draw.wire(child, name, "M2", [a, b], 3000)
        panel.tick()
        self.view = child.view
        self.view.zoom_box(pya.DBox(-26, 38, 10, 62))
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        panel.snap.checked = True
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.mode("partial")
        before = verify.revision(parent.top)
        y = b.y * child.dbu
        self.mouse(b.x * child.dbu, y)
        # A legal pointer 0.1 µm short of the x2 limit snaps onto it.
        self.mouse(-9.9, y, click=False)
        status = panel.status.text
        gui.record(status=status)
        self.assertIn("M2.S1", status)
        self.assertIn("/x2", status)
        self.assertIn("Common Δx from original", status)
        self.assertIn("snapped", status)
        self.assertFalse(hooks.faults)
        poly, = hooks.move.final[2].values()
        self.assertEqual(poly.bbox().left, -10000)
        self.assertEqual(verify.revision(parent.top), before)
        self.mouse(-9.9, y)
        self.assertFalse(parent.guard.vetoed, parent.rejected)
        after = verify.revision(parent.top)
        self.assertNotEqual(after, before)
        for ed in (child, parent):
            self.assertFalse(editor.snapshot(ed.top, ed.project).report(True))
        index = child.top.layout().find_layer(*editor.LAYERS["M2"])
        self.assertTrue(any(s.polygon == poly for s in child.top.shapes(index).each()))
        self.command("cm_undo")
        self.assertEqual(verify.revision(parent.top), before)
        self.command("cm_redo")
        self.assertEqual(verify.revision(parent.top), after)
        panel.scope.currentText = parent.top.name
        panel.buttons["Edit cell"].click()
        self.assertIs(panel.ed, parent)
        for suffix in ("gds", "oas"):
            path = folder / f"shared.{suffix}"
            streams.export(parent, path)
            layout = pya.Layout()
            layout.read(str(path))
            top = layout.top_cell()
            project = schematic.load(streams.sidecar(path), top)
            self.assertFalse(editor.snapshot(top, project).report(True))
            result = verify.run(top, project, folder / f"official-{suffix}")
            gui.record(suffix=suffix, drc=result["drc_count"], lvs=result["lvs_match"],
                       sha256=result["layout_sha256"])
            print("Official", suffix, result["layout_sha256"], result["drc_count"], result["lvs_match"],
                  flush=True)
            self.assertEqual(result["drc_count"], 0, result)
            self.assertTrue(result["lvs_match"], result)
            self.assertFalse(result.get("port_error"), result)

if __name__ == "__main__":
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(case)
                               for case in (SharedLandmarks, MixedSelection, DerivedLimits, RoutedSignoff))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Shared landmark snaps failed")
