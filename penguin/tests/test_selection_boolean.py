# SPDX-License-Identifier: GPL-3.0-or-later
"""Drive Edit → Selection Boolean actions on real canvas selections."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, stock_draw, stock_move, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from test_move_veto import Witness
with patch.dict(os.environ, PENGUIN_RESULTS=""):
    from test_stock_boolean import LEFT, RIGHT, attributes, state

P, B, R = gui.P, gui.B, gui.R
dock, window, qt = ui.panel, gui.window, gui.qt
# The M2 stencil is selected at (0, 0), beyond the end of the primary M1.
CUT = B(-10000, -6000, 2000, 6000)
BRIDGE = B(-10000, -6000, 6000, 6000)
ISLAND = B(-1500, -3000, 1500, 3000)


def tagged(sh, net):
    for key, value in attributes(net).items():
        sh.set_property(key, value)


class SelectionBoolean(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        dock.timer.stop()
        cls.addClassCleanup(dock.timer.start, 160)
        if os.environ.get("PENGUIN_RESULTS"):
            root = Path(os.environ["PENGUIN_RESULTS"])
            root.mkdir(parents=True, exist_ok=True)
            path = Path(tempfile.mkdtemp(prefix="selection-boolean-", dir=root))
            trace = patch.object(gui, "results", path, create=True)
            trace.start()
            cls.addClassCleanup(trace.stop)
            print("Selection Boolean actions", path, flush=True)

    @contextmanager
    def design(self, mode, *, primary="tag", right="tag", other="B", tool=CUT,
               source="M2", intersection=False, protect=True):
        cv = window.create_layout("TR-1um", 1)
        self.view = window.current_view()
        layout = cv.layout()
        cv.cell = self.top = layout.create_cell("SELECTION")
        self.m1 = layout.layer(*editor.LAYERS["M1"])
        self.metal = self.top.shapes(self.m1)
        for box, owner, name in ((LEFT, primary, "A"), (RIGHT, right, other)):
            shape = self.metal.insert(box)
            if owner in ("label", "both"):
                x = (-7000 if intersection else -14000) if box == LEFT else 13000
                self.top.shapes(layout.layer(*editor.LABELS["M1"])).insert(
                    pya.Text(name, pya.Trans(x, -2500)))
            if owner in ("tag", "both"):
                tagged(shape, name)
                if box == RIGHT:
                    shape.set_property(74, "secondary")

        self.foreign = self.child = None
        if source == "child":
            # Same layer index, two placements. The nested shape itself is
            # offset from the selection's transformed polygon.
            self.child = layout.create_cell("STAMP")
            for y in (0, 30000):
                self.top.insert(pya.CellInstArray(self.child.cell_index(), pya.Trans(-2000, y)))
            self.child.shapes(self.m1).insert(tool.moved(2000, 0)).set_property(55, "child")
            self.view.max_hier()
        else:
            cell = self.top
            if source == "foreign":
                second = window.create_layout("TR-1um", 2)
                second.cell = cell = self.foreign = second.layout().create_cell("FOREIGN")
                self.view.active_cellview_index = 0
            layer = cell.layout().layer(*editor.LAYERS["M2"])
            stencil = cell.shapes(layer).insert(tool)
            if source != "bare":
                tagged(stencil, "C")
            if source == "foreign":
                self.assertEqual(layer, self.m1)
                cell.shapes(cell.layout().layer(*editor.LABELS["M2"])).insert(
                    pya.Text("C", pya.Trans(-1000, -2500)))
        self.tool_box = tool.moved(2000, 0) if source == "child" else tool
        self.hit = (0, 0) if tool.contains(P()) else (-9, 5)
        try:
            self.ed = dock.add_editor(self.view, self.top)
            dock.mode.currentText = mode
            dock.protected.checked = protect
            self.assertEqual((self.ed.mode, self.ed.protect), (mode, protect))
            self.view.add_missing_layers()
            self.view.set_config("edit-top-level-selection", "false")
            self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
            self.view.switch_mode("select")
            gui.settle()
            self.canvas, = (w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
            self.canvas.setFocus()
            self.before = self.snapshot()
            gui.record(case=self._testMethodName, mode=mode, primary=primary, right=right,
                       other=other, source=source, tool=str(tool), protect=protect)
            yield
        finally:
            self.view.cancel()
            window.close_current_view()
            dock.tick()

    def snapshot(self):
        return (state(self.top), state(self.foreign) if self.foreign is not None else None)

    def select(self, x, y, sequence):
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        mods = qt.ShiftModifier if sequence else qt.NoModifier
        for event, button, held in ((pya.QEvent.MouseMove, qt.NoButton, qt.NoButton),
                                    (pya.QEvent.MouseButtonPress, qt.LeftButton, qt.LeftButton),
                                    (pya.QEvent.MouseButtonRelease, qt.LeftButton, qt.NoButton)):
            gui.app.sendEvent(self.canvas, pya.QMouseEvent(event, pos, button, held, mods))
            gui.settle()
        paths = sorted(self.view.object_selection, key=lambda obj: obj.seq)
        self.assertEqual([obj.seq for obj in paths], list(range(sequence + 1)))
        obj = paths[-1]
        self.assertFalse(obj.is_cell_inst())
        stencil = (x, y) == self.hit
        self.assertEqual(obj.cv_index, int(stencil and self.foreign is not None))
        self.assertEqual(bool(list(obj.each_inst())), stencil and self.child is not None)
        self.assertEqual(obj.shape.bbox(), self.tool_box if stencil else LEFT if x < 0 else RIGHT)
        gui.record(um=[x, y], sequence=sequence, cv=obj.cv_index, layer=obj.layer)

    def action_state(self):
        manager = window.manager()
        return (verify.revision(self.top), self.view.is_dirty(), self.view.active_cellview().is_dirty(),
                self.ed.dirty, manager.transaction_for_undo() if manager.has_undo() else None,
                manager.transaction_for_redo() if manager.has_redo() else None,
                sorted((obj.seq, obj) for obj in self.view.each_object_selected()))

    def run_action(self, command, *, both=False, nested_first=False):
        coords = [(-13, 2), self.hit]
        if nested_first:
            coords.reverse()
        if both:
            coords.append((13, 2))
        for i, (x, y) in enumerate(coords):
            self.select(x, y, i)
        self.assertEqual(self.snapshot(), self.before)
        path = "edit_menu.selection_menu." + command
        action = window.menu().action(path)
        self.assertTrue(action and action.enabled)
        self.pre_action = self.action_state()
        self.report = dock.report
        self.witness = Witness()
        self.witness.watch(self.top.layout())
        self.view.on_geometry_changed += self.witness.changed
        try:
            with patch.object(dock, "present_rejection", wraps=dock.present_rejection) as display:
                action.trigger()
                gui.settle()
            self.faults = [c.kwargs["immediate"] for c in display.call_args_list if c.kwargs.get("immediate")]
        finally:
            self.view.on_geometry_changed -= self.witness.changed
            self.witness.detach()
        self.assertFalse(self.view.is_transacting())
        gui.record(menu=path, veto=self.ed.guard.vetoed,
                   reason=self.faults[0].message if self.faults else self.ed.rejected)

    def accepted(self, expected, props, count=1):
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertFalse(self.ed.rejected)
        self.assertTrue((R(self.metal) ^ expected).is_empty(), str(R(self.metal)))
        selected = list(self.view.object_selection)
        self.assertEqual(len(selected), count)
        for obj in selected:
            self.assertEqual((obj.cv_index, obj.layer, obj.shape.properties()), (0, self.m1, props))
        after = self.snapshot()
        self.assertNotEqual(after, self.before)
        self.assertEqual(after[1], self.before[1])
        if self.child is not None:
            self.assertEqual(after[0][1], self.before[0][1])
        for command, output in (("cm_undo", self.before), ("cm_redo", after)):
            window.call_menu(command)
            gui.settle()
            self.assertEqual(self.snapshot(), output)
            gui.record(menu=command)
        physical = editor.snapshot(self.top, self.ed.project)
        for obj in self.metal.each():
            if obj.bbox() != RIGHT:
                self.assertEqual(physical.probe("M1", obj.polygon.point_hull(0)), {"A"})

    def refused(self, reason):
        self.assertTrue(self.ed.guard.vetoed, self.snapshot())
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(self.witness.counts(), (0, 0, 0))
        self.assertEqual(self.action_state(), self.pre_action)
        self.assertTrue(all(obj.is_valid(self.view) for _, obj in self.pre_action[-1]))
        self.assertIs(dock.report, self.report)
        fault, = self.faults
        self.assertEqual(fault.rule, reason, dock.status.text)
        self.assertIn(fault.message, dock.status.text)
        self.assertFalse(self.ed.rejected)
        return fault

    def test_projected_short_and_reassignment(self):
        for mode in editor.MODES:
            for primary, right, both in (("tag", "tag", False), ("label", "label", False),
                                         ("tag", "label", True), ("tag", "tag", True)):
                with self.subTest(mode=mode, primary=primary, right=right, both=both), self.design(
                        mode, primary=primary, right=right, tool=BRIDGE):
                    self.run_action("union", both=both)
                    fault = self.refused("SHORT")
                    self.assertEqual(set(fault.nets), {"A", "B"})
                    self.assertEqual(fault.layer, "M1")
                    self.assertTrue(fault.box.touches(BRIDGE))

    def test_metal_without_a_net(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode), self.design(mode, right="bare", tool=BRIDGE):
                self.run_action("union")
                self.accepted(R(LEFT) | R(RIGHT) | R(BRIDGE), attributes("A"))
            with self.subTest(mode=mode), self.design(mode, tool=ISLAND):
                self.run_action("union")
                self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
                island, = [s for s in self.metal.each() if s.bbox() == ISLAND]
                self.assertEqual(island.properties(), {})
                physical = editor.snapshot(self.top, self.ed.project)
                self.assertEqual(physical.probe("M1", ISLAND.center()), set())

    def test_ambiguous_split_does_not_claim_the_unlabeled_piece(self):
        # Equal outer bounds, but a 3 µm strip is actually missing. Only
        # Separate preserves the entire original wire.
        strip = B(-11000, -6000, -8000, 6000)
        for mode in editor.MODES:
            with self.subTest(mode=mode), self.design(mode, primary="label", tool=strip):
                self.run_action("difference")
                fault = self.refused("UNKNOWN")
                self.assertIn("lost its A assignment", fault.message)

    def test_rejected_union_preserves_redo(self):
        with tempfile.TemporaryDirectory() as folder, self.design("Enforce", tool=BRIDGE):
            self.run_action("difference")
            self.assertFalse(self.ed.guard.vetoed)
            changed = self.snapshot()
            self.assertNotEqual(changed, self.before)
            window.call_menu("cm_undo")
            gui.settle()
            self.view.save_as(0, str(Path(folder) / "clean.gds"), pya.SaveLayoutOptions())
            gui.settle()
            self.assertFalse(self.view.is_dirty())
            self.assertTrue(window.manager().has_redo())
            self.run_action("union", both=True)
            self.refused("SHORT")
            window.call_menu("cm_redo")
            gui.settle()
            self.assertEqual(self.snapshot(), changed)

    def test_unavailable_trial_keeps_guard(self):
        with self.design("Enforce", primary="label", tool=B(-11000, -6000, -8000, 6000)):
            with patch.object(stock_draw, "assess", side_effect=ValueError("Incomplete trial")) as trial:
                self.run_action("difference")
            trial.assert_called_once()
            self.assertEqual(self.witness.starts, 1)
            self.assertGreater(self.witness.changes, 0)
            self.assertTrue(self.ed.guard.vetoed)
            self.assertFalse(self.view.has_selection())
            self.assertEqual(self.snapshot(), self.before)
            self.assertEqual(self.ed.last_fault.rule, "UNKNOWN")
            self.assertIn("Cannot identify moved wire", self.ed.rejected)

    def test_secondary_target_removal(self):
        # The M2 stencil contributes geometry. The second M1 shape is
        # deleted even for operations that inherit only primary properties.
        for name in ("difference", "intersection", "separate"):
            with self.subTest(command=name), self.design("Enforce"):
                def signature(shapes):
                    return sorted((str(s), s.prop_id) for s in shapes)

                original = signature(self.metal.each())
                batches = []
                assess = stock_draw.assess

                def capture(ed, layer, removed, added):
                    batches.append((layer, signature(removed), signature(added)))
                    return assess(ed, layer, removed, added)

                with patch.object(stock_draw, "assess", capture):
                    self.run_action(name, both=True)
                self.assertFalse(self.ed.guard.vetoed, dock.status.text)
                self.assertEqual(self.witness.starts, 1)
                self.assertEqual(batches, [(self.m1, original, signature(self.metal.each()))])
                self.assertTrue(all(s.properties() == attributes("A") for s in self.metal.each()))
                after = self.snapshot()
                window.call_menu("cm_undo")
                gui.settle()
                self.assertEqual(self.snapshot(), self.before)
                window.call_menu("cm_redo")
                gui.settle()
                self.assertEqual(self.snapshot(), after)

    def test_legal_results_and_history(self):
        for mode in editor.MODES:
            for name, expected in (("union", R(LEFT) | R(CUT)), ("difference", R(LEFT) - R(CUT)),
                                   ("intersection", R(LEFT) & R(CUT)), ("separate", R(LEFT))):
                for owner in ("tag", "label", "both"):
                    with self.subTest(mode=mode, command=name, owner=owner), self.design(
                            mode, primary=owner, intersection=name == "intersection"):
                        self.run_action(name)
                        self.accepted(expected | R(RIGHT), {} if owner == "label" else attributes("A"),
                                      2 if name == "separate" else 1)
            with self.subTest(mode=mode), self.design(mode, primary="label", source="bare"):
                self.run_action("separate")
                self.accepted(R(LEFT) | R(RIGHT), {}, 2)

    def test_same_owner_shared_properties(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode), self.design(mode, tool=BRIDGE, other="A"):
                self.run_action("union", both=True)
                self.accepted(R(LEFT) | R(RIGHT) | R(BRIDGE), attributes("A"))

    def test_no_projection_of_foreign_properties(self):
        for mode in editor.MODES:
            for owner in ("label", "tag"):
                with self.subTest(mode=mode, owner=owner), self.design(mode, primary=owner, source="foreign"):
                    self.run_action("difference")
                    props = {} if owner == "label" else attributes("A")
                    self.accepted((R(LEFT) - R(CUT)) | R(RIGHT), props)
        with self.design("Enforce", protect=False, tool=ISLAND):
            self.run_action("union")
            self.assertFalse(self.ed.guard.vetoed)
            shapes = {s.bbox(): s.properties() for s in self.metal.each()}
            self.assertEqual(shapes[ISLAND], {})
            self.assertEqual(shapes[LEFT], attributes("A"))

    def test_nested_stencil_and_nested_primary(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode), self.design(mode, source="child"):
                self.run_action("difference")
                self.accepted((R(LEFT) - R(CUT)) | R(RIGHT), attributes("A"))
            with self.subTest(mode=mode), self.design(mode, source="child"):
                self.run_action("difference", nested_first=True)
                self.assertEqual(self.snapshot(), self.before)
                self.assertFalse(self.ed.guard.vetoed)
                self.assertEqual(len(self.view.object_selection), 2)
                dock.tick()  # As after 160 ms.
                self.assertTrue(any("Edit Cell" in str(getattr(w, "text", ""))
                                    for w in gui.app.allWidgets() if w.isVisible()))

    def test_partition_rejects_missing_overlap_and_different_owners(self):
        with self.design("Enforce", primary="label"):
            source = pya.Polygon(LEFT)
            a = pya.Polygon(B(-15000, -4000, -10000, 4000))
            b = pya.Polygon(B(-10000, -4000, -4000, 4000))
            base = self.ed.base
            for pieces in ([a, b.moved(1000, 0)], [a, b, a],
                           [a, pya.Polygon(B(-9000, -4000, -4000, 4000))],
                           [a, pya.Polygon(B(-11000, -4000, -5000, 4000))]):
                self.assertFalse(stock_move._partition(base, base, "M1", source, pieces))
            with patch.object(base, "probe", side_effect=[{"A"}, {"A"}, {"A", "B"}]):
                self.assertFalse(stock_move._partition(base, base, "M1", source, [a, b]))


if __name__ == "__main__":
    tests = unittest.defaultTestLoader.loadTestsFromTestCase(SelectionBoolean)
    if not unittest.TextTestRunner(verbosity=2).run(tests).wasSuccessful():
        raise RuntimeError("Selection Boolean regression")
