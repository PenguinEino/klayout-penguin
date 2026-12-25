# SPDX-License-Identifier: GPL-3.0-or-later
"""Changing the layer of a stock Path: check, snap, width, history and sign-off.

Synthetic Qt input, offscreen. The DRC and LVS decks are the official ones.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, native_via, physical, schematic, stock_preview, stock_via, streams, ui, verify, wording

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import examples
from busy_clock import busy
import shards
import test_native_snap as native
import test_stock_gui as gui
from test_gate_trim import official

window, panel, hooks = gui.window, ui.panel, stock_preview.hooks
B, P, R = pya.Box, pya.Point, pya.Region


class Spy(pya.EditorHooks):
    def create_shape(self, shape, view_trans):
        if shape.is_path():
            self.path = shape.path.dup()


class PathVia(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key
    state = gui.StockGui.state

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        cls.spy = Spy()
        cls.spy.register("penguin.test-path-via")

    def setUp(self):
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        native.NativeSnap.setUp(self)
        self.mode("path")
        self.width("2")  # KLayout recalls the last width per layer.
        self.before = verify.revision(self.top)

    def add(self, net, layer, *box):
        editor.put(self.top, net, {layer: R(B(*box))})
        gui.settle()
        panel.tick()
        self.before = verify.revision(self.top)

    def via(self, x=0, y=0, action="via_up", start=False):
        """The key shows the via at the pointer, the click places it. Without a wire the key places it."""
        self.mouse(x, y, click=False)
        window.menu().action("@secrets." + action).trigger()
        gui.settle()
        if not start:
            self.mouse(x, y)

    def width(self, value):
        """Set the width like the toolbox does, for the whole application."""
        gui.no_width_yet()
        main = pya.Dispatcher.instance()
        self.addCleanup(main.set_config, "edit-path-width", main.get_config("edit-path-width"))
        main.set_config("edit-path-width", value)
        gui.settle()

    def vias(self):
        return [(i.trans.disp.x, i.trans.disp.y) for i in self.top.each_inst()]

    def wire(self, layer):
        shapes = self.top.shapes(self.top.layout().layer(*editor.LAYERS[layer]))
        return [s.path for s in shapes.each() if s.is_path()]

    def signoff(self, *allowed):
        """The local and the official check of the finished metal."""
        self.assertFalse(self.ed.guard.vetoed, panel.status.text)
        self.assertFalse([f for f in editor.snapshot(self.top, None).report(True)
                          if f.rule not in ("OPEN", *allowed)])
        folder = Path(tempfile.mkdtemp(dir=os.environ.get("PENGUIN_RESULTS")))
        codes = official(self.top, folder)
        gui.record(case=self._testMethodName, codes=dict(codes))
        self.assertFalse({c for c in codes if c.startswith(("M1", "M2", "V1"))}, codes)

    def test_library(self):
        """One choice from Penguin. The PDK and a second call add nothing."""
        native_via.install()
        name, = [n for n in pya.Library.library_names() if n.startswith("Penguin ")]
        library = pya.Library.library_by_name(name, "TR-1um")
        self.assertEqual(library.technologies(), ["TR-1um"])
        via, = library.layout().pcell_declaration("Via").via_types()
        self.assertEqual([(v.layer, v.datatype) for v in (via.bottom, via.cut, via.top)],
                         [editor.LAYERS[k] for k in ("M1", "V1", "M2")])
        self.assertIn((editor.LAYERS["M1"], editor.LAYERS["M2"]), native_via._provided(editor.PROCESS))

    def test_legal(self):
        self.mouse(-12, 0)
        self.via()
        self.assertEqual((hooks.layer, self.vias()), ("M2", [(0, 0)]))
        self.mouse(0, 10, double=True)
        self.assertEqual([len(self.wire(k)) for k in ("M1", "M2")], [1, 1])
        self.signoff()

    def test_enter_after_a_click(self):
        """Enter right after a click draws what was shown, also when the click was off the axis."""
        self.view.set_config("edit-connect-angle-mode", "ortho")
        for snap, grid in ((True, "0.5"), (False, "0.5"), (True, "0.05")):
            panel.snap.checked = snap
            self.view.set_config("edit-grid", grid)
            for off in (0, .5, 1, 1.5):
                with self.subTest(snap=snap, grid=grid, off=off):
                    native_layer(self.view, "M1")
                    self.width("3")
                    self.mouse(-12, 0)
                    self.via()
                    self.assertEqual(hooks.layer, "M2")
                    self.mouse(off, 10, click=False)
                    shown = self.spy.path.polygon()
                    self.assertEqual(shown.bbox().top, 10000)
                    self.mouse(off, 10)
                    self.key(gui.qt.Key_Return)
                    self.assertFalse(self.ed.guard.vetoed, panel.status.text)
                    path, = self.wire("M2")
                    self.assertEqual(path.polygon(), shown)
                    window.cm_undo()
                    gui.settle()
                    self.assertEqual(self.wire("M2"), [])
                    while self.vias():
                        window.cm_undo()
                        gui.settle()

    def press(self, action="via"):
        window.menu().action("@secrets." + action).trigger()
        gui.settle()

    def undo(self):
        window.cm_undo()
        gui.settle()

    def design(self):
        """Everything that is stored, and the steps that Undo knows."""
        layout = self.top.layout()
        shapes = {(str(layout.get_info(i)), str(s)) for i in layout.layer_indexes() for s in self.top.shapes(i).each()}
        return shapes, self.vias(), window.manager().transaction_for_undo()

    def test_key_changes_nothing(self):
        """The key only shows the via. The same key takes it away."""
        before = self.design()
        self.mouse(-12, 0)
        self.mouse(0, 0, click=False)
        for _ in range(2):
            self.press()
            self.assertEqual((self.design(), hooks.layer), (before, "M1"))
            self.mouse(0, 4, click=False)
            self.assertEqual(self.design(), before)
            self.press()
        # Without the via the click is a bend again.
        self.mouse(0, 0)
        self.mouse(0, 6, double=True)
        self.assertEqual(([str(p) for p in self.wire("M1")], self.vias()),
                         (["(-12000,0;0,0;0,6000) w=2000 bx=0 ex=0 r=false"], []))

    def test_cancel(self):
        before = self.design()
        self.mouse(-12, 0)
        self.mouse(0, 0, click=False)
        self.press()
        self.key(gui.qt.Key_Escape)
        self.assertEqual(self.design(), before)
        self.assertIsNone(hooks.ed)
        self.mouse(-12, 0)
        self.mouse(0, 0)
        self.assertEqual(self.design(), before)  # The next wire starts without the via.

    def test_undo_while_drawing(self):
        """One straight at a time, never the design before the drawing."""
        self.mouse(-9.5, 12)
        self.mouse(-3, 12, double=True)
        before = self.design()
        self.assertEqual(len(self.wire("M1")), 1)
        for step in (self.undo, lambda: self.key(gui.qt.Key_Backspace)):
            with self.subTest(step=step):
                native_layer(self.view, "M1")
                self.width("2")
                self.mouse(-12, 0)
                self.mouse(-4, 0)
                self.via()
                self.assertEqual((hooks.layer, self.spy.path.width, self.vias()), ("M2", 3000, [(0, 0)]))
                self.mouse(0, 8)
                self.mouse(6, 8, click=False)
                step()  # The bend at (0, 8)
                self.assertEqual((hooks.layer, self.vias()), ("M2", [(0, 0)]))
                step()  # The via with the straight before it. It is at the pointer again.
                self.assertEqual((self.design(), hooks.layer, self.spy.path.width), (before, "M1", 2000))
                self.mouse(-4, 5)
                self.assertEqual((hooks.layer, self.vias()), ("M2", [(-4000, 5000)]), panel.status.text)
                step()
                self.press()
                self.mouse(-4, 6, click=False)
                self.assertEqual(list(self.spy.path.each_point()), [P(-12000, 0), P(-4000, 0), P(-4000, 6000)])
                step()  # The bend at (-4, 0)
                self.assertIsNotNone(hooks.ed)
                step()  # Only the start is left.
                self.assertIsNone(hooks.ed)
                self.assertEqual(self.design(), before)
        self.undo()  # Now it is the design.
        self.assertEqual(self.wire("M1"), [])

    def test_one_step_after_the_end(self):
        """Undo and Redo take the whole drawing, however it ended."""
        self.add("C", "M1", -20000, 12000, -16000, 16000)
        before = self.design()

        def enter():
            self.mouse(4, 14, click=False)
            self.key(gui.qt.Key_Return)

        def enter_with_via():
            self.mouse(4, 14, click=False)
            self.press("via_down")
            self.key(gui.qt.Key_Return)

        def enter_on_via():
            self.via(4, 14, "via_down")
            self.key(gui.qt.Key_Return)

        def double_click_on_via():
            self.mouse(4, 14, click=False)
            self.press("via_down")
            self.mouse(4, 14, double=True)

        for end, vias in ((enter, 1), (lambda: self.mouse(4, 14, double=True), 1), (enter_with_via, 2),
                          (enter_on_via, 2), (double_click_on_via, 2)):
            with self.subTest(end=end):
                native_layer(self.view, "M1")
                self.width("2")
                self.mouse(-12, 0)
                self.via(0, 0)
                self.mouse(0, 14)
                end()
                self.assertIsNone(hooks.ed)
                self.assertFalse(self.view.is_transacting())
                done = self.design()[:2]
                self.assertEqual((len(done[1]), len(self.wire("M1")), len(self.wire("M2"))), (vias, 1, 1),
                                 panel.status.text)
                self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule != "OPEN"])
                for back in (True, False):
                    if back:
                        self.undo()
                        self.assertEqual(self.design(), before)
                    else:
                        window.cm_redo()
                        gui.settle()
                        self.assertEqual(self.design()[:2], done)
                    # The next click must draw, not ask for a layer.
                    self.assertFalse(self.view.current_layer.is_null())
                    self.assertIn(self.view.current_layer.current().source.split("@")[0], ("13/0", "20/0"))
                self.undo()
                self.assertEqual(self.design(), before)

    def test_there_and_back(self):
        """Pass over a foreign M1 wire and return to M1 behind it."""
        self.add("C", "M1", 500, -9000, 2500, 9000)
        self.mouse(-12, 0)
        self.via(-5)
        self.mouse(7, 0, click=False)
        # The right hand M1 of B starts at 9 µm.
        self.via(5.5, action="via_down")
        self.assertEqual((hooks.layer, len(self.vias())), ("M1", 2))
        # The landing moves 0.1 µm away from C.
        self.assertIn((5600, 0), self.vias())
        self.mouse(5.6, 6, double=True)
        self.signoff()

    def test_stops_before_a_short(self):
        """Over metal of another net the via waits on the wire, at the last legal place."""
        self.add("B", "M2", -1000, -6000, 3000, 6000)
        for x, y in ((0, 0), (2, 0), (-4, 0)):
            with self.subTest(x=x):
                self.mouse(-12, 0)
                self.via(x, y)
                self.assertNotIn("Rejected", panel.status.text)
                # 1.7 µm landing and 2 µm clearance
                self.assertEqual((hooks.layer, self.vias()), ("M2", [(-4700, 0)]))
                self.view.cancel()
                window.cm_undo()
                gui.settle()
                self.assertEqual((verify.revision(self.top), self.vias()), (self.before, []))
                native_layer(self.view, "M1")

    def test_short_above(self):
        """Without Smart snap nothing moves. The click names the place that then works."""
        self.addCleanup(setattr, panel.snap, "checked", True)
        panel.snap.checked = False
        self.add("B", "M2", -1000, -6000, 3000, 6000)
        self.mouse(-12, 0)
        with patch.object(editor.Guard, "validate", autospec=True) as guard:
            self.via()
            guard.assert_not_called()
        status = panel.status.text
        self.assertIn("Rejected · Short: A, B · Nearest legal via (-4.7, 0) µm", status)
        self.assertTrue(hooks.via_marks)
        self.assertEqual((verify.revision(self.top), self.vias()), (self.before, []))
        self.mouse(-4.7, 0)  # The via is still at the pointer.
        self.assertNotIn("Rejected", panel.status.text)
        self.assertFalse(hooks.via_marks)
        self.assertEqual((hooks.layer, self.vias()), ("M2", [(-4700, 0)]))
        self.mouse(-4.7, 10, double=True)
        self.signoff()

    def test_clearance(self):
        """M2 needs 2 µm. The landing is 0.2 µm too close and moves back."""
        self.add("B", "M2", 3500, -6000, 7000, 6000)
        self.mouse(-12, 0)
        self.via()
        self.assertEqual(self.vias(), [(-200, 0)])
        self.mouse(-0.2, 10, double=True)
        self.signoff()

    def test_clearance_of_an_unconnected_wire(self):
        """A wire that starts on no metal keeps the same distance, and its via can be the first contact."""
        self.add("B", "M2", 3500, -6000, 7000, 6000)
        for x, y, at in ((0, 0, -200), (1.6, 0, -200), (5, 0, 5200)):  # The wire below the metal of B goes to its center line.
            with self.subTest(x=x):
                self.mouse(-7, 0)
                self.via(x, y)
                self.assertNotIn("Rejected", panel.status.text)
                self.assertEqual((hooks.layer, self.vias()), ("M2", [(at, 0)]))
                self.view.cancel()
                window.cm_undo()
                gui.settle()
                native_layer(self.view, "M1")
        self.mouse(-7, 0)
        self.via()
        self.mouse(-.2, 10, double=True)
        self.signoff("UNCONNECTED")

    def test_narrow_place(self):
        """Between two pieces of its own net the via has 0.1 µm of room. The way back does not step over it."""
        for box in ((-9000, -6000, -5000, 6000), (2500, -6000, 7000, 6000)):
            self.add("A", "M2", *box)
        self.mouse(-12, 0)
        self.via(.1, 0)
        self.assertNotIn("Rejected", panel.status.text)
        self.assertEqual((hooks.layer, self.vias()), ("M2", [(-1200, 0)]))

    def test_short_bend(self):
        """A last segment too short for its bend has no outline on the grid. The via is checked all the same."""
        self.add("B", "M2", 3500, -6000, 7000, 6000)
        path = pya.Path([P(-12000, 0), P(1500, 0), P(1700, 200)], 2000)
        self.mouse(-12, 0)
        self.mouse(0, 0, click=False)
        hooks._prepare()
        self.assertRaises(ValueError, hooks._path_outline, path)
        fault, _, _ = stock_via.assess(hooks, next(iter(hooks.work.tech.transitions)), path)
        self.assertEqual(fault.rule, "M2.S1")
        self.view.cancel()

    def test_no_place(self):
        """Too narrow all along the wire. The landing is red with one distance before the click, which is refused."""
        def red():
            return [m for m in hooks.guides if not m._destroyed() and m.color & 0xffffff == ui.RED]

        for y in (-6000, 2300):
            self.add("B", "M2", -20000, y, 10000, y + 3700)
        self.mouse(-12, 0)
        self.mouse(0, 0, click=False)
        self.assertEqual(red(), [])  # The wire itself fits.
        window.menu().action("@secrets.via_up").trigger()
        gui.settle()
        self.mouse(.1, 0, click=False)
        self.assertNotIn("Rejected", panel.status.text)
        pad, figure = red()
        self.assertEqual((pad.line_style, figure.fault.rule), (2, "M2.S1"))
        self.assertIsNotNone(figure.gauge)
        self.assertEqual(figure.gauge[2:4], ("0.6", "≥ 2"))
        self.mouse(.1, 0)
        self.assertIn("M2.S1", panel.status.text)
        self.assertEqual(red(), [])
        self.assertEqual((verify.revision(self.top), self.vias()), (self.before, []))
        self.mouse(2, 0, click=False)
        self.assertEqual(len(red()), 2)
        self.view.cancel()
        gui.settle()
        self.assertEqual(red(), [])

    def test_clearance_without_snap(self):
        self.addCleanup(setattr, panel.snap, "checked", True)
        panel.snap.checked = False
        self.add("B", "M2", 3500, -6000, 7000, 6000)
        self.mouse(-12, 0)
        self.via()
        self.assertIn("M2.S1", panel.status.text)
        self.assertIn("Nearest legal via (-0.2, 0) µm", panel.status.text)
        self.assertEqual((verify.revision(self.top), self.vias()), (self.before, []))

    def test_busy_computer(self):
        """Other programs change neither the place of the via nor the hint (#426)."""
        with busy(wall=.12):
            self.test_clearance_without_snap()

    def test_busy_computer_snap(self):
        with busy():
            self.test_wire_below()

    def test_search_ends(self):
        """At either limit the click is still refused. It does not claim that there is no place."""
        self.addCleanup(setattr, panel.snap, "checked", True)
        panel.snap.checked = False
        self.add("B", "M2", 3500, -6000, 7000, 6000)
        self.mouse(-12, 0)
        for clock in ({"cpu": 1}, {"wall": 10}):
            with self.subTest(clock), busy(**clock):
                self.via()
                self.assertIn("Rejected · M2.S1", panel.status.text)
                self.assertIn("Not all places nearby could be checked", panel.status.text)
                self.assertEqual((verify.revision(self.top), self.vias()), (self.before, []))
                self.view.cancel()
                self.mouse(-12, 0)

    def test_exact_clearance(self):
        self.add("B", "M2", 3700, -6000, 7000, 6000)
        self.mouse(-12, 0)
        self.via()
        self.assertEqual(self.vias(), [(0, 0)])

    def test_wire_below(self):
        """The M1 landing is wider than the wire and counts as well."""
        self.add("C", "M1", 2400, 2500, 6000, 6000)
        self.mouse(-12, 0)
        self.mouse(0, 0, click=False)
        self.assertFalse(hooks.faults, panel.status.text)
        self.via()
        (x, y), = self.vias() or [(None, None)]
        self.assertEqual(y, 0, panel.status.text)
        self.assertLess(x, 0)
        self.signoff()

    @shards.split
    def test_center_of_the_wire_below(self):
        """#271: down onto a thin wire that is only a few pixels wide, the via sits on its center line."""
        for pixels, mode in shards.part([(p, m) for p in (7, 25) for m in ("While drawing", "Enforce")]):
            for off in (0, .4, -.7):
                with self.subTest(pixels=pixels, mode=mode, off=off):
                    self.setUp()
                    panel.mode.currentText = mode
                    self.view.set_config("edit-grid", "0.1")
                    self.add("C", "M1", -900, -7000, 900, 7000)
                    self.add("C", "M2", -8000, 1500, -5000, 4500)
                    w, h = (n() / pixels for n in (self.view.viewport_width, self.view.viewport_height))
                    self.view.zoom_box(pya.DBox(-w / 2, 3 - h / 2, w / 2, 3 + h / 2))
                    node, index = self.view.begin_layers(), self.top.layout().layer(*editor.LAYERS["M2"])
                    while node.current().layer_index() != index:
                        node.next()
                    self.view.current_layer = node
                    gui.settle()
                    self.mouse(-6.5, 3)
                    self.via(off, 3, "via_down")
                    self.assertEqual((hooks.layer, self.vias()), ("M1", [(0, 3000)]), panel.status.text)
                    self.key(gui.qt.Key_Escape)
                    self.signoff()
                self.doCleanups()
        self.setUp()

    def test_enclosure(self):
        """A short landing is refused exactly where the official deck reports it."""
        self.mouse(-12, 0)
        self.mouse(0, 0, click=False)
        path = pya.Path([P(-12000, 0), P(0, 0)], 2000)
        landing = physical.Physical.landing
        for half, legal in ((1200, False), (1650, False), (1700, True)):
            def short(work, kind, point):
                return {**landing(work, kind, point), "M2": R(B(point, point).enlarged(half))}

            with self.subTest(half=half), patch.object(physical.Physical, "landing", short):
                fault, _, _ = stock_via.assess(hooks, "Via", path)
                self.assertEqual(fault is None, legal, fault)
                layout = pya.Layout()
                cell = layout.create_cell("ENCLOSURE")
                for k, region in stock_via._additions(hooks, "Via", path).items():
                    cell.shapes(layout.layer(*editor.LAYERS[k])).insert(region)
                folder = Path(tempfile.mkdtemp(dir=os.environ.get("PENGUIN_RESULTS")))
                codes = official(cell, folder)
                self.assertEqual("M2.V1" in codes, not legal, codes)
                if not legal:
                    self.assertIn(fault.rule, codes)

    def test_backspace(self):
        """Via, layer and width come back together."""
        self.width("4")
        self.mouse(-12, 0)
        self.via()
        self.mouse(0, 5, click=False)
        self.assertEqual((hooks.layer, self.spy.path.width), ("M2", 4000))
        self.width("6")
        self.key(gui.qt.Key_Backspace)
        self.assertEqual((verify.revision(self.top), self.vias()), (self.before, []))
        self.assertEqual((hooks.layer, pya.Dispatcher.instance().get_config("edit-path-width")), ("M1", "4"))
        self.mouse(0, 5, click=False)
        self.assertEqual(self.spy.path.width, 4000)

    def test_inherited_width(self):
        """The recalled width of the new layer does not replace the current one."""
        self.width("7")
        self.mouse(-12, 0)
        self.via()
        self.mouse(0, 12, double=True)
        self.assertEqual([p.width for p in self.wire("M2")], [7000])
        # The new wire is one step, the first wire with its via the other.
        for _ in range(2):
            window.cm_undo()
        gui.settle()
        self.assertEqual((verify.revision(self.top), self.vias()), (self.before, []))
        for width, expected in (("4", 4000), ("2", 3000)):
            self.view.cancel()
            native_layer(self.view, "M1")
            self.width(width)
            self.mouse(-12, 0)
            self.via()
            self.mouse(0, 6, click=False)
            self.assertEqual(self.spy.path.width, expected)
            self.key(gui.qt.Key_Backspace)

    def test_array_boundary(self):
        """The choices change exactly where the next pads fit into the wire."""
        for width, sides in (("6.2", [1]), ("6.3", [2, 1]), ("9.1", [2, 1]), ("9.2", [3, 2, 1])):
            self.width(width)
            panel.tick()
            hooks._tick()
            self.assertEqual([v.side for v in panel.via_options], sides, width)
            box = panel.route_via  # A tab that was closed took the last one along.
            self.assertEqual([box.itemText(i).split(" · ")[1] for i in range(box.count)],
                             [f"{n}×{n}" for n in sides])
            self.assertEqual(box.currentIndex, 0)

    def cuts(self):
        return pya.Region(self.top.begin_shapes_rec(self.top.layout().layer(*editor.LAYERS["V1"]))).count()

    def test_array(self):
        self.width("10")
        self.mouse(-12, 0)
        self.via()
        self.assertEqual((self.vias(), self.cuts()), ([(0, 0)], 9), panel.status.text)
        self.mouse(0, 14, double=True)
        self.assertEqual([p.width for k in ("M1", "M2") for p in self.wire(k)], [10000, 10000])
        # The narrow end of A in this fixture is not a part of the array.
        self.signoff()
        name, = [i.pcell_parameters_by_name()["via"] for i in self.top.each_inst()]
        self.assertEqual(name, "Via 3x3")

    def test_single_on_wide(self):
        """One cut can be chosen. Another width starts with the largest array."""
        self.width("10")
        self.mouse(-12, 0)
        hooks._tick()
        panel.route_via.currentIndex = panel.route_via.count - 1
        hooks._tick()
        self.via()
        self.assertEqual(self.cuts(), 1)
        self.key(gui.qt.Key_Backspace)
        self.assertEqual((self.vias(), verify.revision(self.top)), ([], self.before))
        self.width("7")
        self.mouse(0, 0)  # The step back leaves the via at the pointer.
        self.assertEqual(self.cuts(), 4)

    def test_array_refused(self):
        """The whole array is checked, and the named place then works."""
        self.addCleanup(setattr, panel.snap, "checked", True)
        panel.snap.checked = False
        self.add("B", "M2", 4000, -6000, 7000, 6000)
        self.width("10")
        self.mouse(-12, 0)
        self.via()
        self.assertIn("Short: A, B · Nearest legal via (", panel.status.text)
        self.assertEqual((hooks.layer, self.vias(), verify.revision(self.top)), ("M1", [], self.before))
        x, y = map(float, panel.status.text.split("via (")[1].split(")")[0].split(", "))
        self.mouse(x, y)
        self.assertEqual((len(self.vias()), self.cuts()), (1, 9), panel.status.text)
        self.key(gui.qt.Key_Backspace)
        self.assertEqual(verify.revision(self.top), self.before)

    def test_array_snap(self):
        """A gap that is too small moves the array to the exact clearance."""
        self.add("C", "M2", 6400, -6000, 9000, 6000)
        self.width("10")
        self.mouse(-12, 0)
        self.via()
        self.assertEqual((self.vias(), self.cuts()), ([(-200, 0)], 9), panel.status.text)
        self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule == "M2.S1"])

    def test_initial(self):
        """A via as the first point is checked before anything is created."""
        self.add("C", "M2", -11000, -2000, -9500, 2000)
        self.via(-12, 0, start=True)
        self.assertIn("Short: A, C · Nearest legal via", panel.status.text)
        self.assertEqual((verify.revision(self.top), self.vias()), (self.before, []))
        self.assertIsNone(hooks.ed)
        self.via(-12, 5.7, start=True)
        self.assertEqual((hooks.layer, self.vias()), ("M2", [(-12000, 5700)]))

    def test_unprotected(self):
        """Without protection KLayout places the via as usual."""
        self.add("B", "M2", -1000, -6000, 3000, 6000)
        self.addCleanup(setattr, panel.protected, "checked", True)
        panel.protected.checked = False
        gui.settle()
        self.mouse(-12, 0)
        self.via()
        self.assertEqual(self.vias(), [(0, 0)])


def native_layer(view, name):
    it = view.begin_layers()
    while not it.at_end():
        node = it.current()
        if (node.source_layer, node.source_datatype) == editor.LAYERS[name]:
            view.current_layer = it
            return
        it.next()


class Signoff(unittest.TestCase):
    """A schematic net drawn with the stock Path passes the official DRC and LVS."""
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key

    def test_official(self):
        self.official("2", 1)

    def test_official_array(self):
        self.official("7", 4)

    def official(self, width, cuts):
        gui.StockGui.setUpClass()
        folder = Path(tempfile.mkdtemp(prefix="path-via-", dir=os.environ["PENGUIN_RESULTS"]))
        examples.make(folder)
        sheet = examples._Sheet(dict.fromkeys(("IN", "OUT"), "iopin"))
        sheet.part("RS", 0, "R1", "model=F_RS w=4u l=20u", "IN", "OUT")
        ed = panel.generate(sheet.write(folder / "One.sch"))
        self.addCleanup(window.close_current_view)
        self.view = ed.view
        channels.place_and_route(panel)
        # Draw IN again by hand: M1, over the M1 of OUT on M2, and back to M1.
        for index in ed.top.layout().layer_indexes():
            for shape in list(ed.top.shapes(index).each()):
                box = shape.bbox()
                cut = ed.top.layout().get_info(index) == pya.LayerInfo(*editor.LAYERS["V1"])
                if shape.property(editor.NET) == editor.PREFIX + "IN" or cut and box.top == 13500:
                    shape.delete()
        ed.refresh()
        gui.settle()
        panel.tick()
        points = {label: p.to_dtype(ed.dbu) for _, _, p, label, _ in schematic.anchors(ed.top, ed.project)}
        start, end = points["port.IN"], points["R1.PLUS"]
        self.assertFalse(verify.run(ed.top, ed.project, folder / "open")["lvs_match"])
        self.view.zoom_box(pya.DBox(-6, -4, 58, 24))
        for key, value in (("edit-grid", "0.1"), ("edit-snap-to-objects", "false"),
                           ("combine-mode", "add"), ("edit-connect-angle-mode", "any")):
            self.view.set_config(key, value)
        native_layer(self.view, "M1")
        panel.snap.checked = True
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.mode("path")
        PathVia.width(self, width)  # KLayout recalls the last width of the layer with the tool.
        self.mouse(start.x, start.y)
        PathVia.via(self, start.x, 8 if cuts == 1 else 9)
        self.assertEqual(hooks.layer, "M2", panel.status.text)
        # The via can align with a nearby shape. Continue straight from there.
        y, = (i.dtrans.disp.y for i in ed.top.each_inst() if i.is_pcell() and i.cell.basic_name() == "Via")
        PathVia.via(self, end.x, y, "via_down")
        self.assertEqual(hooks.layer, "M1", panel.status.text)
        self.view.set_config("edit-path-width", "2")
        self.mouse(end.x, end.y, double=True)
        panel.tick()
        self.assertFalse(ed.guard.vetoed, ed.rejected)
        self.assertEqual(len([i for i in ed.top.each_inst() if i.is_pcell() and i.cell.basic_name() == "Via"]), 2)
        v1 = ed.top.layout().layer(*editor.LAYERS["V1"])
        self.assertEqual([i.cell.shapes(v1).size() for i in ed.top.each_inst()
                          if i.is_pcell() and i.cell.basic_name() == "Via"], [cuts, cuts])
        self.assertFalse(editor.snapshot(ed.top, ed.project).report(True))
        for suffix in ("gds", "oas"):
            path = folder / f"via.{suffix}"
            streams.export(ed, path)
            layout = pya.Layout()
            layout.read(str(path))
            top = layout.top_cell()
            project = schematic.load(streams.sidecar(path), top)
            result = verify.run(top, project, folder / f"official-{suffix}")
            self.assertEqual((result["drc_count"], result["lvs_match"]), (0, True), suffix)


if __name__ == "__main__":
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(c) for c in (PathVia, Signoff))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Path via failed")
