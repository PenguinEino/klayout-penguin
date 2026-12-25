# SPDX-License-Identifier: GPL-3.0-or-later
"""Native Via with synthetic TR-1um landings and the real Penguin guard."""
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

import pya
from penguin import editor, native_via, stock_click, stock_draw, stock_preview, ui, verify
from penguin.tr1um import TR1UM

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_native_snap as native
import test_stock_gui as gui


class TestVia(pya.PCellDeclarationHelper):
    """Expose a single native Via choice. Keep interface parameters observable."""

    def __init__(self):
        super().__init__()
        self.param("via", self.TypeString, "Via", default="V1")
        for name in ("w_bottom", "h_bottom", "w_top", "h_top"):
            self.param(name, self.TypeDouble, name, default=0.0)

    def via_types(self):
        via = pya.ViaType("V1", "Test via")
        via.bottom, via.cut, via.top = [pya.LayerInfo(*editor.LAYERS[k]) for k in ("M1", "V1", "M2")]
        return [via]

    def produce_impl(self):
        for layer, half in TR1UM.landings["Via"]:
            shapes = self.cell.shapes(self.layout.layer(*editor.LAYERS[layer]))
            shapes.insert(pya.DBox(-half, -half, half, half))


class Preview(pya.EditorHooks):
    def create_shape(self, shape, view_trans):
        if shape.is_path():
            self.path = shape.path.dup()

    def constrain(self, tool, target, grid, shape, view_trans):
        self.tools.append(tool)
        return pya.DVector()


class Veto(pya.EditorCheck):
    called = 0

    def validate(self, description):
        self.called += 1
        return False


class PathViaWidth(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key
    state = gui.StockGui.state

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        # The native corrections also serve GC and rules outside the keepout area of M1 and M2 (#294).
        stock_preview.hooks.steer.on = False
        # Two choices would open the native menu.
        native_via._libraries[TR1UM.name].delete()
        cls.lib = pya.Library()
        cls.lib.technology = "TR-1um"
        cls.lib.layout().register_pcell("Via", TestVia())
        cls.lib.register("PenguinPathViaFixture")
        cls.spy = Preview()
        cls.spy.register("penguin.test-path-via-width")

    def setUp(self):
        native.NativeSnap.setUp(self)
        # As KLayout starts. Nobody has entered this width, so it is raised.
        gui.no_width_yet()
        self.view.set_config("edit-path-width", "0.1")
        self.mode("path")
        self.spy.tools = []
        self.before = verify.revision(self.top)

    def via(self, initial=False):
        self.mouse(-12, 0, click=not initial)
        if not initial:
            self.mouse(0, 0, click=False)
        gui.window.menu().action("@secrets.via_up").trigger()
        gui.settle()
        if not initial:
            self.mouse(0, 0)
        self.assertEqual(stock_preview.hooks.layer, "M2")
        self.assertEqual(self.spy.path.width, 3000)
        self.spy.tools.clear()
        x = -12 if initial else 0
        # A PCell variant change on the first move can invalidate the hooks.
        for y in (7, 8):
            self.mouse(x, y, click=False)
            self.assertEqual(self.spy.path.width, 3000)
            self.assertFalse(stock_preview.hooks.faults, ui.panel.status.text)
        self.assertIn("path", self.spy.tools)
        self.assertNotIn("path-first", self.spy.tools)
        self.assertNotIn("path-axis", self.spy.tools)
        inst, = self.top.each_inst()
        params = inst.pcell_parameters_by_name()
        self.assertEqual(params["h_bottom"], 0 if initial else 1.8)
        self.assertEqual(params["w_top"], 3)
        self.assertEqual(float(self.view.get_config("edit-path-width")), 3)

    def test_via_editing(self):
        self.via()
        preview = self.spy.path
        self.mouse(0, 8, double=True)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        li = self.top.layout().layer(*editor.LAYERS["M2"])
        path, = [s.path for s in self.top.shapes(li).each() if s.is_path()]
        self.assertEqual(path, preview)
        self.assertEqual(list(path.each_point()), [pya.Point(0, 0), pya.Point(0, 8000)])
        after = verify.revision(self.top)
        gui.window.cm_undo()
        self.assertTrue(self.top.shapes(li).is_empty())
        gui.window.cm_redo()
        self.assertEqual(verify.revision(self.top), after)

    def test_via_initial(self):
        self.via(initial=True)
        self.key(gui.qt.Key_Backspace)
        self.assertEqual(verify.revision(self.top), self.before)

    def test_backspace(self):
        self.via()
        self.key(gui.qt.Key_Backspace)
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertEqual(stock_preview.hooks.layer, "M1")
        self.assertEqual(self.spy.path.width, 1800)
        self.assertEqual(float(self.view.get_config("edit-path-width")), 1.8)

    def test_wider_setting(self):
        self.via()
        self.view.set_config("edit-path-width", "3.2")
        self.mouse(0, 9, click=False)
        self.assertEqual(self.spy.path.width, 3200)
        inst, = self.top.each_inst()
        params = inst.pcell_parameters_by_name()
        self.assertEqual(params["h_bottom"], 1.8)
        self.assertEqual(params["w_top"], 3.2)
        self.assertEqual(float(self.view.get_config("edit-path-width")), 3.2)

    def content(self):
        return verify.revision(self.top), [str(i) for i in self.top.each_inst()]

    def up(self):
        gui.window.menu().action("@secrets.via_up").trigger()
        gui.settle()

    def continue_after_rejection(self, early):
        """A rejection after the via keeps the via and the points."""
        editor.put(self.top, "B", {"M2": pya.Region(pya.Box(-3000, 12000, 3000, 15000))})
        gui.settle()
        ui.panel.tick()
        self.via()
        before = self.content()
        with patch.object(stock_draw, "assess", wraps=stock_draw.assess,
                          side_effect=None if early else ValueError("injected")), \
                patch.object(stock_click, "assess", return_value=None):
            self.mouse(0, 13, double=True)
        ui.panel.tick()
        self.assertIn("Rejected · Short: A, B", ui.panel.status.text)
        self.assertEqual(self.content(), before)
        self.mouse(0, 8, double=True)
        shapes = self.top.shapes(self.top.layout().layer(*editor.LAYERS["M2"]))
        path, = [s.path for s in shapes.each() if s.is_path()]
        self.assertEqual(list(path.each_point()), [pya.Point(0, 0), pya.Point(0, 8000)])

    def test_continue_after_early_veto(self):
        self.continue_after_rejection(True)

    def test_continue_after_transaction_guard(self):
        self.continue_after_rejection(False)

    def test_refused_click(self):
        """The layer after the via counts, also after Backspace returned to the first one."""
        editor.put(self.top, "B", {"M2": pya.Region(pya.Box(-3000, 12000, 3000, 15000))})
        gui.settle()
        ui.panel.tick()
        self.via()
        before = self.content()
        self.mouse(0, 13)
        self.assertIn("Rejected · Short: A, B · M2", ui.panel.status.text)
        self.assertEqual(self.content(), before)
        self.mouse(0, 8)
        self.assertNotIn("Rejected", ui.panel.status.text)
        self.key(gui.qt.Key_Backspace)
        self.key(gui.qt.Key_Backspace)
        self.assertEqual(self.content()[1], [])
        self.up()  # Take the via away again.
        self.mouse(12, 0)
        self.assertIn("Rejected · Short: A, B · M1", ui.panel.status.text)
        # M1 has nothing at the place of the M2 pad.
        self.mouse(0, 0)
        self.mouse(0, 13)
        self.assertNotIn("Rejected", ui.panel.status.text)

    def test_rejected_via(self):
        """The guard refuses the via. The path goes on from the points before."""
        before = self.content()
        self.mouse(-12, 0)
        self.mouse(0, 0)
        self.mouse(12, 0, double=True)
        self.assertIn("Rejected · Short: A, B", ui.panel.status.text)
        ui.panel.say("")
        self.up()
        self.assertEqual(self.content(), before)
        self.mouse(12, 0)
        self.assertIn("Rejected · Short: A, B", ui.panel.status.text)
        self.assertEqual(self.content(), before)
        self.up()  # Take the via away again.
        self.mouse(0, 6, click=False)
        self.assertEqual(stock_preview.hooks.layer, "M1")
        self.mouse(0, 6, double=True)
        self.assertEqual(self.content()[1], [])
        self.assertEqual([str(s.path) for s in self.shapes.each() if s.is_path()],
                         ["(-12000,0;0,0;0,6000) w=1800 bx=0 ex=0 r=false"])

    def test_rejected_initial_via(self):
        """Without a segment there is nothing to go on with."""
        # Under the landing, but not under the pointer: KLayout would ask for the layer.
        editor.put(self.top, "C", {"M2": pya.Region(pya.Box(-11000, -2000, -9500, 2000))})
        gui.settle()
        ui.panel.tick()
        before = self.content()
        self.mouse(-12, 0, click=False)
        self.up()
        ui.panel.tick()
        self.assertIn("Rejected · Short: A, C", ui.panel.status.text)
        self.assertEqual(self.content(), before)
        self.mouse(-12, 6, click=False)
        self.assertIsNone(stock_preview.hooks.ed)

    def test_rejected_via_update(self):
        """A motion can change the via. The guard can restore the previous one."""
        self.via()
        before = self.content()
        veto = Veto()
        veto.watch(self.top.layout())
        try:
            for width in ("3.2", "3.4", "3.6"):
                self.view.set_config("edit-path-width", width)
                self.mouse(0, 9, click=False)
                self.assertEqual(self.content(), before)
                # The rollback also signals a cellview change. The live check must go on.
                self.assertIs(stock_preview.hooks.ed, self.ed)
                self.assertEqual(stock_preview.hooks.layer, "M2")
        finally:
            veto.detach()
        self.assertGreaterEqual(veto.called, 3)
        self.view.set_config("edit-path-width", "3.2")
        self.mouse(0, 9, click=False)
        inst, = self.top.each_inst()
        self.assertEqual(inst.pcell_parameters_by_name()["w_top"], 3.2)
        # Not finished: KLayout would remember this width for M2 in the next test.
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)

    def test_disable_snap(self):
        self.via()
        self.addCleanup(setattr, ui.panel.snap, "checked", True)
        ui.panel.snap.checked = False
        self.mouse(0, 9, click=False)
        # The width is not a matter of snapping.
        self.assertEqual(self.spy.path.width, 3000)
        before = verify.revision(self.top)
        self.mouse(0, 9, double=True)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertNotEqual(verify.revision(self.top), before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PathViaWidth)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native Path via width regression")
