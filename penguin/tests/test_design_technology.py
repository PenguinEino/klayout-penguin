# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic wiring only. No PCells, physical input or foundry signoff."""
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

import pya
from penguin import connected, editor, native_via, schematic, stock_draw, streams, tech, ui, verify

sys.path.insert(0, str(Path(__file__).parent))
import draw

P, B, R = pya.Point, pya.Box, pya.Region
STACK = tech.Technology(
    name="synthetic-3M", grid_um=.02, bare_dimension_um=1, device_step_um=.06,
    routing=("lo", "mid", "hi"),
    layers={"lo": (70, 1), "a": (71, 0), "mid": (72, 3), "b": (73, 0), "hi": (74, 5)},
    labels={"lo": (70, 9), "mid": (72, 9), "hi": (74, 9)},
    widths_spaces={"lo": (.24, .2), "a": (.2, .2), "mid": (.4, .2),
                   "b": (.32, .24), "hi": (.48, .32)},
    connections=(("lo", "a"), ("a", "mid"), ("mid", "b"), ("b", "hi")),
    via_names=("first", "second"),
    landings={"first": (("lo", .24), ("a", .1), ("mid", .32)),
              "second": (("mid", .36), ("b", .16), ("hi", .4))})
tech.register(STACK)
dock = ui.panel
window = dock.window


class DesignTechnology(unittest.TestCase):
    def setUp(self):
        cv = window.create_layout("", 1)
        self.addCleanup(window.close_current_view)
        self.layout = cv.layout()
        self.layout.technology_name = STACK.name
        self.top = self.layout.create_cell("WIRING")
        cv.cell = self.top

    def attach(self):
        ed = dock.add_editor(window.current_view(), self.top)
        self.assertIs(ed.base.tech, STACK)
        self.assertEqual(ed.base.grid, 20)
        self.assertIs(dock.tech, STACK)
        return ed

    def history(self, before):
        after = verify.revision(self.top)
        self.assertNotEqual(after, before)
        window.cm_undo()
        self.assertEqual(verify.revision(self.top), before)
        window.cm_redo()
        self.assertEqual(verify.revision(self.top), after)
        dock.tick()

    def test_two_views(self):
        editor.put(self.top, "S", {"lo": R(B(-400, -400, 400, 400))})
        synthetic = self.attach()
        original = window.current_view_index
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        cv.cell = cv.layout().create_cell("WIRING")
        editor.put(cv.cell, "T", {"M1": R(B(-2000, -2000, 2000, 2000))})
        real = dock.add_editor(window.current_view(), cv.cell)
        second = window.current_view_index
        for tab, ed, layer, net in ((original, synthetic, "lo", "S"), (second, real, "M1", "T")):
            window.current_view_index = tab
            dock.tick()
            self.assertIs(dock.require(), ed)
            self.assertIs(dock.tech, ed.tech)
            self.assertEqual(editor.snapshot(ed.top, None).probe(layer, P()), {net})
            self.assertEqual(editor.snapshot(synthetic.top, None).grid, 20)
            self.assertEqual(editor.snapshot(real.top, None).grid, 50)

    def test_switch_preserves_native_protection(self):
        for net, x in (("A", 0), ("B", 10000)):
            editor.put(self.top, net, {"lo": R(B(x-2000, -2000, x+2000, 2000))})
        synthetic = self.attach()
        original = window.current_view_index
        dock.mode.currentText = "Notify"
        dock.protected.checked = False
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        cv.cell = cv.layout().create_cell("REAL")
        for net, x in (("A", 0), ("B", 10000)):
            editor.put(cv.cell, net, {"M1": R(B(x-2000, -2000, x+2000, 2000))})
        real = dock.add_editor(window.current_view(), cv.cell)
        second = window.current_view_index

        def policy(ed, mode, protect):
            self.assertIs(dock.require(), ed)
            self.assertEqual((ed.mode, ed.protect), (mode, protect))
            self.assertEqual((dock.mode.currentText, dock.protected.checked), (mode, protect))

        def switch(tab):
            window.current_view_index = tab
            dock.tick()

        def check_native(ed, layer):
            before = verify.revision(ed.top)
            index = ed.top.layout().layer(*ed.tech.layers[layer])
            for end in (10000, 4000):
                ed.view.transaction("Bridge" if end == 10000 else "Legal extension")
                ed.top.shapes(index).insert(B(0, -1000, end, 1000))
                ed.view.commit()
                state = editor.snapshot(ed.top, None)
                self.assertEqual(state.probe(layer, P()), {"A"})
                self.assertEqual(state.probe(layer, P(10000, 0)), {"B"})
                if end == 4000:
                    self.assertEqual(state.probe(layer, P(3500, 0)), {"A"})
                    window.cm_undo()
                self.assertEqual(verify.revision(ed.top), before)
                dock.tick()

        policy(real, "Enforce", True)
        switch(original)
        policy(synthetic, "Notify", False)
        switch(second)
        policy(real, "Enforce", True)
        check_native(real, "M1")
        switch(original)
        dock.mode.currentText = "Enforce"
        dock.protected.checked = True
        switch(second)
        dock.mode.currentText = "Post Edit"
        dock.protected.checked = False
        switch(original)
        policy(synthetic, "Enforce", True)
        check_native(synthetic, "lo")
        switch(second)
        policy(real, "Post Edit", False)

    def test_native_draw(self):
        for x, net in ((0, "A"), (2000, "B")):
            editor.put(self.top, net, {"hi": R(B(x - 400, -400, x + 400, 400))})
        ed = self.attach()
        before = verify.revision(self.top)
        index = self.layout.find_layer(*STACK.layers["hi"])
        shapes = pya.Shapes()
        for end in (1000, 2000):
            shape = shapes.insert(B(0, -300, end, 300))
            fault, parent = stock_draw.assess(ed, index, [], [shape])
            self.assertFalse(parent)
            if end == 1000:
                self.assertIsNone(fault)
            else:
                self.assertEqual(fault.rule, "SHORT")
            self.assertEqual(verify.revision(self.top), before)

    def test_reload(self):
        editor.put(self.top, "S", {"hi": R(B(-400, -400, 400, 400))})
        ed = self.attach()
        with tempfile.TemporaryDirectory() as folder:
            for fmt in ("gds", "oas"):
                path = Path(folder) / ("wiring." + fmt)
                streams.export(ed, path)
                self.assertIsNone(self.layout.meta_info_value(tech.PDK_METADATA))
                layout = pya.Layout()
                layout.read(str(path))
                top = layout.top_cell()
                self.assertEqual(editor.snapshot(top, None).probe("hi", P()), {"S"})
                layout.technology_name = "TR-1um"
                with self.assertRaisesRegex(ValueError, "synthetic-3M"):
                    editor.snapshot(top, None)
                layout.technology_name = STACK.name
                self.assertIs(editor.snapshot(top, None).tech, STACK)

    def test_process(self):
        self.assertEqual(schematic._microns(".18", STACK), .18)
        self.assertEqual(schematic._microns("180n", STACK), .18)
        with self.assertRaises(ValueError):
            schematic._microns(".2", STACK)
        with self.assertRaisesRegex(ValueError, "adjacent"):
            replace(STACK, routing=("lo", "hi", "mid"))
        with self.assertRaisesRegex(ValueError, "verification"):
            verify.Job(self.top, {}, "")
        self.layout.technology_name = "missing-PDK"
        with self.assertRaisesRegex(ValueError, "missing-PDK"):
            dock.add_editor(window.current_view(), self.top)
        self.layout.technology_name = ""
        self.assertIs(editor.snapshot(self.top, None).tech, editor.PROCESS)

    def test_new_layers_keep_history(self):
        """The first use of each layer adds its display layer to the same step."""
        def shown():
            return sorted(node.source for node in ed.view.each_layer())

        editor.put(self.top, "A", {"lo": R(B(-400, -400, 400, 400))})
        ed = self.attach()
        ed.view.clear_layers()
        ed.view.clear_transactions()
        ed.view.transaction("Older step")
        self.top.set_property("older", "step")
        ed.view.commit()
        dock.tick()
        before = verify.revision(self.top)
        self.assertEqual(shown(), [])

        # A rejected drawing keeps the older step and adds nothing.
        with self.assertRaisesRegex(ValueError, "width"):
            draw.wire(ed, "A", "lo", [P(), P(1020, 0)], 40)
        self.assertEqual((verify.revision(self.top), shown()), (before, []))
        self.assertTrue(window.manager().has_undo())

        parts = {}
        for piece in (ed.base.via(P(1020, 0), "lo"), ed.base.via(P(2020, 0), "hi"),
                      {"lo": draw.path([P(), P(1020, 0)], 240), "mid": draw.path([P(1020, 0), P(2020, 0)], 400),
                       "hi": draw.path([P(2020, 0), P(2020, 2000)], 480)}):
            for layer, region in piece.items():
                parts[layer] = parts.get(layer, R()) + region
        draw.add(ed, "A", parts)
        layers = shown()
        for name in STACK.layers:
            layer, datatype = STACK.layers[name]
            self.assertTrue(any(s.startswith(f"{layer}/{datatype}@") for s in layers), (name, layers))
        self.history(before)
        self.assertEqual(shown(), layers)
        window.cm_undo()
        self.assertEqual((verify.revision(self.top), shown()), (before, []))
        window.cm_undo()
        self.assertIsNone(self.top.property("older"))
        dock.tick()

    def test_registered_vias(self):
        self.assertIs(tech.registered()[0], editor.PROCESS)
        self.assertIn(STACK, tech.registered())
        native_via.install()
        library = pya.Library.library_by_name("Penguin " + STACK.name, STACK.name)
        self.assertEqual(set(library.layout().pcell_names()), {"first", "second"})
        for name, layers in STACK.transitions.items():
            via, = library.layout().pcell_declaration(name).via_types()
            self.assertEqual([(v.layer, v.datatype) for v in (via.bottom, via.cut, via.top)],
                             [STACK.layers[k] for k in layers])

    def test_cut_metals(self):
        self.assertEqual(STACK.cut_metals, {"a": {"lo", "mid"}, "b": {"mid", "hi"}})
        # Only the landing and the extraction together identify a contact.
        contact = replace(STACK, via_names=(), landings={"contact": STACK.landings["first"]},
                          connections=(("a", "lo"), ("a", "hi"), ("b", "mid")))
        self.assertEqual(contact.cut_metals, {"a": {"lo"}})
        self.assertEqual(contact.transitions, {})

    def test_connected_wires_follow_process_rules(self):
        class DeviceRules(tech.ProcessRules):
            def wire_exclusions(self):
                return {"a": self.layers["hi"]}

        # The same stack can be ordinary wiring or have a device contact at its bottom.
        stack = editor.snapshot(self.top, None)
        for layer in ("lo", "hi"):
            editor.put(self.top, "A", stack.via(P(), layer))
        seed = next(self.top.shapes(self.layout.layer(*STACK.layers["lo"])).each())
        for process, route, net in ((STACK, set(STACK.layers), set(STACK.layers)),
                                    (replace(STACK, rules_type=DeviceRules), {"lo"}, set(STACK.layers) - {"a"})):
            base = editor.Physical(self.top, editor.anchors(self.top, None), process)
            wires = connected.Wires(SimpleNamespace(top=self.top, base=base))
            for stage, expected in ((connected.ROUTE, route), (connected.NET, net)):
                found = wires.expand([("lo", seed)], stage)
                self.assertEqual({k for k, _ in found.values()}, expected)

    def test_bind(self):
        for layer in STACK.layers:
            half = {"a": 100, "b": 160}.get(layer, 400)
            self.top.shapes(self.layout.layer(*STACK.layers[layer])).insert(B(-half, -half, half, half))
        ed = self.attach()
        before = verify.revision(self.top)
        draw.bind(ed, "hi", P(), "A")
        self.history(before)
        state = editor.snapshot(self.top, None)
        for layer in STACK.routing:
            self.assertEqual(state.probe(layer, P()), {"A"})


if __name__ == "__main__":
    if not unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(DesignTechnology)).wasSuccessful():
        raise RuntimeError("Synthetic technology checks failed")
