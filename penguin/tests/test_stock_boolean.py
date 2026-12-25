# SPDX-License-Identifier: GPL-3.0-or-later
"""Drive native Box combine modes through the Qt canvas, including actual commit."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui

if os.environ.get("PENGUIN_RESULTS"):
    gui.results = Path(tempfile.mkdtemp(prefix="boolean-", dir=os.environ["PENGUIN_RESULTS"]))

dock, window = ui.panel, gui.window
P, B, R = pya.Point, pya.Box, pya.Region
LEFT = B(-15000, -4000, -4000, 4000)
RIGHT = B(4000, -4000, 15000, 4000)
BRIDGE = B(-5000, -2000, 5000, 2000)
HOLE = B(-12000, -2000, -8000, 2000)


def attributes(net):
    return {editor.NET: editor.PREFIX + net, 42: "keep." + net, 53: "route"}


def state(top):
    """Compare individual shapes, holes, text, properties and multiplicity."""
    layout = top.layout()
    def props(obj):
        return tuple(sorted(obj.properties().items()))
    return sorted((cell.name, props(cell),
                   sorted((str(i.cell_inst), props(i)) for i in cell.each_inst()),
                   sorted((li, str(s), props(s)) for li in layout.layer_indexes()
                          for s in cell.shapes(li).each())) for cell in layout.each_cell())


class Boolean(unittest.TestCase):
    mouse = gui.StockGui.mouse

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        # Read the guard's exact reason before the dock consumes it.
        dock.timer.stop()
        cls.addClassCleanup(dock.timer.start, 160)

    @contextmanager
    def design(self, mode, right="B", owners=("tag", "tag"), project=False, protect=True, empty=False):
        if project:
            dock.demo()
            self.ed = dock.require()
            self.top = self.ed.top
            self.metal = self.top.shapes(self.top.layout().find_layer(*editor.LAYERS["M1"]))
        else:
            cv = window.create_layout("TR-1um", 1)
            layout = cv.layout()
            self.top = layout.create_cell("BOOLEAN")
            cv.cell = self.top
            self.metal = self.top.shapes(layout.layer(*editor.LAYERS["M1"]))
            inputs = () if empty else ((LEFT, "A", owners[0]), (RIGHT, right, owners[1]))
            for box, name, source in inputs:
                shape = self.metal.insert(box)
                if source in ("label", "both"):
                    text = pya.Text(name, pya.Trans(box.left + 1000, 0))
                    label = self.top.shapes(layout.layer(*editor.LABELS["M1"])).insert(text)
                    label.set_property(31, "label." + str(box.left))
                if source in ("tag", "both", "extra"):
                    for key, value in attributes(name).items():
                        shape.set_property(key, value)
                    if source == "extra":
                        shape.set_property(70, "external")
            self.ed = dock.add_editor(window.current_view(), self.top)
        self.view = self.ed.view
        try:
            dock.mode.currentText = mode
            dock.protected.checked = protect
            self.assertEqual((self.ed.mode, self.ed.protect), (mode, protect))
            self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
            layer = self.view.begin_layers()
            while not layer.at_end():
                node = layer.current()
                if (node.source_layer, node.source_datatype) == editor.LAYERS["M1"]:
                    self.view.current_layer = layer
                    break
                layer.next()
            self.assertFalse(layer.at_end())
            self.view.set_config("edit-grid", "0.1" if project else "0.5")
            self.view.set_config("edit-snap-to-objects", "false")
            gui.settle()
            self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
            self.canvas.setFocus()
            self.before = state(self.top)
            gui.record(case=self._testMethodName, mode=mode, protected=protect, owners=owners, right=right)
            yield
        finally:
            self.view.cancel()
            self.view.set_config("combine-mode", "add")
            window.close_current_view()
            dock.tick()

    def draw(self, operation, box):
        self.view.cancel()  # a rejected drawing stays on the canvas
        self.view.set_config("combine-mode", operation)
        self.view.switch_mode("box")
        gui.settle()
        self.assertEqual(self.view.mode_name(), "box")
        self.assertEqual(self.view.get_config("combine-mode"), operation)
        start, end = box.p1.to_dtype(self.ed.dbu), box.p2.to_dtype(self.ed.dbu)
        self.mouse(start.x, start.y)
        self.mouse(end.x, end.y, click=False)
        if self.ed.protect:
            self.assertIn("+blue −violet", dock.status.text)
            self.preview = list(stock_preview.hooks.faults)
            gui.record(preview=dock.status.text)
        self.assertEqual(state(self.top), self.before)
        # Early veto displays and consumes the diagnostic synchronously.
        with patch.object(dock, "present_rejection", wraps=dock.present_rejection) as show:
            self.mouse(end.x, end.y)
        self.fault = next((call.kwargs["immediate"] for call in show.call_args_list
                           if call.kwargs.get("immediate")), self.ed.last_fault)
        self.reason = self.ed.rejected or (self.fault.message if self.fault else "")
        self.assertFalse(self.view.is_transacting())
        self.assertFalse(stock_preview.hooks.markers)
        gui.record(operation=operation, veto=self.ed.guard.vetoed, reason=self.reason)

    def legal(self, expected):
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertFalse(self.ed.rejected)
        self.assertTrue((R(self.metal) ^ expected).is_empty(), str(R(self.metal)))
        after = state(self.top)
        self.assertNotEqual(after, self.before)
        window.cm_undo()
        gui.settle()
        self.assertEqual(state(self.top), self.before)
        window.cm_redo()
        gui.settle()
        self.assertEqual(state(self.top), after)
        return editor.snapshot(self.top, self.ed.project)

    def veto(self):
        self.assertTrue(self.ed.guard.vetoed, str(R(self.metal)))
        self.assertTrue(self.reason)
        self.assertTrue(self.ed.rejected or self.reason in dock.status.text)
        self.assertEqual(state(self.top), self.before)
        self.assertFalse(self.view.has_selection())

    def test_isolated_box_multiplicity(self):
        # No net is available on empty M1. Exercise the stock insertion
        # without protection and separately inspect the native preview.
        for op in ("merge", "diff"):
            with self.subTest(op=op), self.design("Enforce", protect=False, empty=True):
                scratch = pya.Shapes()
                sources = pya.EditorHooks.preview_boolean(self.metal, pya.Polygon(BRIDGE), op, scratch)
                self.assertFalse(sources)
                self.draw(op, BRIDGE)
                committed = self.metal.size()
                self.legal(R(BRIDGE))
                counts = scratch.size(), committed, self.metal.size()
                gui.record(operation=op, preview_commit_redo=counts)
                self.assertEqual(counts, (1, 1, 1))
                for shapes in (scratch, self.metal):
                    shape, = shapes.each()
                    self.assertEqual(shape.polygon, pya.Polygon(BRIDGE))
                    self.assertEqual(shape.properties(), {})

    def test_merge_same_net(self):
        for mode in editor.MODES:
            for owners in (("label", "label"), ("tag", "tag"), ("both", "both"),
                           ("tag", "extra"), ("extra", "tag")):
                with self.subTest(mode=mode, owners=owners), self.design(mode, "A", owners):
                    scratch = pya.Shapes()
                    sources = pya.EditorHooks.preview_boolean(self.metal, pya.Polygon(BRIDGE), "merge", scratch)
                    self.assertEqual((len(sources), scratch.size()), (2, 1))
                    self.draw("merge", BRIDGE)
                    self.assertEqual(self.metal.size(), 1)
                    restored = self.legal(R(LEFT) | R(RIGHT) | R(BRIDGE))
                    self.assertEqual(self.metal.size(), 1)
                    expected = {} if owners == ("label", "label") else attributes("A")
                    self.assertEqual(next(scratch.each()).properties(), expected)
                    self.assertEqual(next(self.metal.each()).properties(), expected)
                    self.assertEqual(restored.probe("M1", P()), {"A"})
                    self.assertEqual(restored.report(True), [])

    def test_erase_hole(self):
        for mode in editor.MODES:
            for source in ("label", "tag", "both"):
                with self.subTest(mode=mode, source=source), self.design(mode, owners=(source, source)):
                    self.draw("erase", HOLE)
                    restored = self.legal((R(LEFT) - R(HOLE)) | R(RIGHT))
                    self.assertEqual(self.metal.size(), 2)
                    ring = next(s for s in self.metal.each() if s.bbox() == LEFT)
                    self.assertEqual(ring.properties(), {} if source == "label" else attributes("A"))
                    self.assertFalse(restored.has_conductor("M1", HOLE.center()))
                    self.assertEqual(restored.probe("M1", P(-10000, 3000)), {"A"})
                    self.assertEqual(restored.report(True), [])

    def test_short(self):
        for mode in editor.MODES:
            for owners in (("label", "label"), ("tag", "tag"), ("label", "tag"), ("both", "tag")):
                with self.subTest(mode=mode, owners=owners), self.design(mode, owners=owners):
                    self.draw("merge", BRIDGE)
                    self.veto()
                    self.assertEqual(self.preview[0].rule, "SHORT")
                    fault = self.fault
                    self.assertEqual(fault.rule, "SHORT", self.ed.rejected)
                    self.assertEqual(set(fault.nets), {"A", "B"})
                    self.assertEqual(fault.layer, "M1")
                    self.assertTrue(fault.box.touches(BRIDGE))

    def test_metal_without_a_net(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode), self.design(mode, owners=("label", "bare")):
                self.draw("merge", BRIDGE)
                restored = self.legal(R(LEFT) | R(RIGHT) | R(BRIDGE))
                self.assertEqual(restored.probe("M1", P(10000, 0)), {"A"})

    def test_tag_cannot_claim_bare_metal(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode), self.design(mode, "A", ("tag", "bare")):
                self.draw("merge", BRIDGE)
                self.veto()
                self.assertEqual(self.fault.rule, "UNKNOWN")
                self.assertLessEqual(set(self.fault.nets), {"A"})

    def test_each_subject_keeps_its_own_properties(self):
        cut = B(-16000, 1000, 16000, 6000)
        clip = B(-14000, -3000, 14000, 3000)
        # Branch through both original shapes. The symmetric difference
        # below removes a strip from each and adds an unowned center.
        original = R(LEFT) | R(RIGHT)
        for op, tool, result in (("erase", cut, original - R(cut)),
                                 ("mask", clip, original & R(clip)),
                                 ("diff", BRIDGE, original ^ R(BRIDGE))):
            with self.subTest(op=op), self.design("Enforce", protect=op != "diff"):
                self.draw(op, tool)
                self.legal(result)
                self.assertEqual(self.metal.size(), 3 if op == "diff" else 2)
                for s in self.metal.each():
                    if s.bbox().contains(P()):
                        self.assertEqual(op, "diff")
                        self.assertEqual(s.properties(), {})
                    else:
                        self.assertEqual(s.properties(), attributes("A" if s.bbox().left < 0 else "B"))

    def test_split_tags_each_surviving_piece(self):
        strip = B(-11000, -5000, -9000, 5000)
        with self.design("Enforce"):
            self.draw("erase", strip)
            after = self.legal((R(LEFT) - R(strip)) | R(RIGHT))
            self.assertEqual(self.metal.size(), 3)
            self.assertEqual(self.preview[0].rule, "OPEN")
            self.assertEqual([issue.rule for issue in after.report(True)], ["OPEN"])
            for shape in self.metal.each():
                self.assertEqual(shape.properties(), attributes("A" if shape.bbox().left < 0 else "B"))

    def test_merge_intersects_properties_without_inventing_net(self):
        for owners, common in ((("tag", "tag"), {53: "route"}),
                               (("tag", "bare"), {}), (("bare", "tag"), {})):
            with self.subTest(owners=owners), self.design("Enforce", owners=owners, protect=False):
                self.draw("merge", BRIDGE)
                restored = self.legal(R(LEFT) | R(RIGHT) | R(BRIDGE))
                self.assertEqual(self.metal.size(), 1)
                self.assertEqual(next(self.metal.each()).properties(), common)
                self.assertFalse(restored.probe("M1", P()))

    def test_corner_touch_does_not_copy_properties(self):
        extra = B(-4000, 4000, -1000, 7000)
        with self.design("Enforce", protect=False):
            self.draw("merge", extra)
            self.legal(R(LEFT) | R(RIGHT) | R(extra))
            self.assertEqual({s.bbox(): s.properties() for s in self.metal.each()},
                             {LEFT: attributes("A"), RIGHT: attributes("B"), extra: {}})

    def test_split_cannot_duplicate_port(self):
        for mode in editor.MODES:
            with self.subTest(mode=mode), self.design(mode, project=True):
                pad = next(s for s in self.metal.each() if s.property(schematic._ID))
                self.view.zoom_box(pad.bbox().to_dtype(self.ed.dbu).enlarged(4))
                center = pad.bbox().center()
                self.draw("erase", B(center.x - 500, center.y - 2000,
                                     center.x + 500, center.y + 2000))
                self.veto()
                self.assertIn("duplicated port", self.preview[0].message)
                self.assertIn("duplicated port", self.reason)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Boolean)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native Boolean regression")
