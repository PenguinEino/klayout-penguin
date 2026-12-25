# SPDX-License-Identifier: GPL-3.0-or-later
"""Offscreen Delete and Cut through the real menu, dock and transaction guard."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, stock_delete, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
from test_move_veto import Witness, gui, hooks, window, B, P, R
import examples
from test_stock_hierarchy import StockHierarchy

panel = ui.panel
BRIDGE = B(-9000, -1000, -3000, 1000)
TIP = B(-3000, -1000, 3000, 1000)


class Delete(unittest.TestCase):
    mouse, mode, command = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="delete-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()
        panel.timer.stop()
        cls.addClassCleanup(panel.timer.start, 160)

    def fixture(self, *, linked=False, extra=None):
        if linked:
            panel.demo()
            panel.call(channels.place_and_route, panel)
            self.ed = panel.require()
            self.top = self.ed.top
        else:
            cv = window.create_layout("TR-1um", 1)
            self.top = cv.layout().create_cell("DELETE")
            cv.cell = self.top
            editor.put(self.top, "A", {"M1": R(B(-15000, -2000, -9000, 2000))})
            editor.put(self.top, "B", {"M1": R(B(9000, -2000, 15000, 2000))})
            metal = self.top.shapes(cv.layout().find_layer(*editor.LAYERS["M1"]))
            metal.insert(BRIDGE)
            metal.insert(TIP)
            if extra is not None:
                metal.insert(extra)
            self.ed = panel.add_editor(window.current_view(), self.top)
        self.view = self.ed.view
        self.addCleanup(window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.layer = self.top.layout().find_layer(*editor.LAYERS["M1"])
        self.metal = self.top.shapes(self.layer)
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        self.mode("select")
        panel.protected.checked = True
        panel.mode.currentText = "Enforce"
        gui.settle()
        panel.tick()
        self.canvas, = (w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        path = self.folder / (self._testMethodName + ".gds")
        self.view.save_as(self.view.active_cellview_index, str(path), pya.SaveLayoutOptions())
        self.view.clear_transactions()
        gui.settle()
        self.assertFalse(self.view.is_dirty())
        self.observe()

    def observe(self):
        self.witness = Witness()
        self.witness.watch(self.top.layout())
        self.addCleanup(self.witness.detach)
        self.view.on_geometry_changed += self.witness.changed
        self.addCleanup(self.stop_observing)

    def stop_observing(self):
        self.view.on_geometry_changed -= self.witness.changed

    def state(self):
        manager = window.manager()
        return (verify.revision((self.ed.parent or self.ed).top), self.view.is_dirty(),
                self.view.active_cellview().is_dirty(), self.ed.dirty, manager.has_undo(),
                manager.has_redo(), self.witness.counts(), self.view.selection_size())

    def select(self, *xs):
        objects = []
        for x in xs:
            self.view.clear_object_selection()
            self.mouse(x, -1.2 if self.ed.project else 0)
            obj, = self.view.object_selection
            self.assertEqual(obj.layer, self.layer)
            objects.append(obj)
        self.view.object_selection = objects
        self.assertEqual(self.view.selection_size(), len(xs))

    def bridges(self, count=1):
        paths = []
        for shape in self.metal.each():
            if shape.bbox() == BRIDGE:
                obj = pya.ObjectInstPath()
                obj.cv_index = self.view.active_cellview_index
                obj.top, obj.layer, obj.shape = self.top.cell_index(), self.layer, shape
                paths.append(obj)
        self.view.object_selection = paths[:count]
        self.assertEqual(self.view.selection_size(), count)

    def reject(self, command, reason="lost its A assignment"):
        before, base = self.state(), self.ed.base
        selection = sorted(self.view.object_selection)
        self.ed.guard.vetoed = False
        self.command(command)
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertIn("Rejected", panel.status.text)
        self.assertIn(reason, panel.status.text)
        self.assertTrue(panel.focus)
        self.assertFalse(self.ed.rejected or self.view.is_transacting())
        self.assertIsNone(hooks.ed)
        self.assertIs(self.ed.base, base)
        self.assertEqual(self.state(), before)
        self.assertEqual(sorted(self.view.object_selection), selection)
        gui.record(rejected=command, mode=self.ed.mode, unchanged=before, status=panel.status.text)

    def test_detached(self):
        self.fixture()
        self.select(-6)
        before = self.state()
        objects = self.view.object_selection
        fault, parent = stock_delete.assess(self.ed, objects)
        self.assertEqual((fault.rule, fault.nets, parent), ("UNKNOWN", ("A",), False))
        self.assertEqual(fault.box, TIP)
        self.assertEqual(stock_delete.assess(self.ed, objects * 2), (None, False))
        self.select(-6, 0)
        self.assertEqual(stock_delete.assess(self.ed, objects), (None, False))
        self.assertEqual(stock_delete.assess(self.ed, self.view.object_selection), (None, False))
        self.select(-6)
        self.assertEqual(before, self.state())

    def test_delete_cut(self):
        self.fixture()
        self.select(12)
        self.command("cm_copy")
        self.select(-6)
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.assertEqual(self.ed.mode, mode)
            for cmd in ("cm_delete", "cm_cut"):
                self.reject(cmd)
        # KLayout has its own clipboard. Paste the pre-existing B pad.
        self.command("cm_paste")
        self.assertEqual(self.metal.size(), 5)
        self.assertEqual(sum(editor.tag(s, editor.NET) == "B" for s in self.metal.each()), 2)

    def test_ports(self):
        self.fixture(linked=True)
        for xs in ((-1.2,), (-1.2, 5.2)):
            self.select(*xs)
            ports = {p["net"] for p in self.ed.project["ports"]
                     for o in self.view.object_selection
                     if o.shape.property(schematic._ID) == schematic._uid(p["name"], "port")}
            self.assertEqual(ports, {"A"} if len(xs) == 1 else {"A", "Y"})
            for cmd in ("cm_delete", "cm_cut"):
                self.reject(cmd, "pad and label")

    def test_required_bindings(self):
        self.fixture(linked=True)
        obj = pya.ObjectInstPath()
        obj.cv_index, obj.top = self.view.active_cellview_index, self.top.cell_index()
        obj.layer = self.top.layout().find_layer(*schematic._PIN)
        obj.shape = next(iter(schematic._ports(self.top, self.ed.project).values()))
        self.view.object_selection = [obj]
        self.reject("cm_delete", "pad and label")
        inst = next(iter(schematic._instances(self.top, self.ed.project).values()))
        obj = pya.ObjectInstPath()
        obj.cv_index, obj.top = self.view.active_cellview_index, self.top.cell_index()
        obj.append_path(pya.InstElement.new_i(inst))
        self.view.object_selection = [obj]
        self.reject("cm_cut", schematic.instance_name(inst))

    def test_select_all(self):
        self.fixture(linked=True)
        self.command("cm_select_all")
        self.assertTrue(any(any(o.each_inst()) for o in self.view.object_selection))
        for cmd in ("cm_delete", "cm_cut"):
            self.reject(cmd, "pad and label")

    def test_parent_stub(self):
        case = StockHierarchy("test_move")
        self.addCleanup(case.doCleanups)
        case.project = schematic.read(examples.make(self.folder)["hierarchy"])
        case.fixture()
        self.ed, self.top, self.view = case.ed, case.cell, case.view
        # Only the second occurrence supplies ownership to this root stub.
        layer = case.root.layout().find_layer(*editor.LAYERS["M1"])
        case.root.shapes(layer).insert(case.two * B(91000, 99000, 97000, 101000))
        case.parent.refresh()
        self.observe()
        self.mode("select")
        case.mouse(88, 100)
        self.reject("cm_delete", case.root.name + "/x2")
        self.assertTrue(case.parent.guard.vetoed)
        self.assertIn("lost its MID assignment", panel.status.text)

    def test_legal_and_undo(self):
        self.fixture()
        self.select(0)
        self.command("cm_delete")
        self.assertEqual(self.metal.size(), 3)
        self.assertEqual((self.witness.starts, self.witness.checks), (1, 1))
        # Without the tip, removing the bridge is now legal. Undo brings
        # back the tip while the dock still holds the tip-less extraction.
        self.command("cm_undo")
        self.select(-6)
        self.reject("cm_cut")
        self.command("cm_redo")
        self.select(-6)
        self.command("cm_cut")
        self.assertFalse(self.ed.guard.vetoed)
        self.assertEqual(self.metal.size(), 2)
        self.command("cm_paste")
        self.assertEqual(self.metal.size(), 3)
        self.assertEqual(self.ed.base.probe("M1", P(-6000, 0)), {"A"})
        self.command("cm_undo")
        self.command("cm_undo")
        self.command("cm_undo")
        # Paste zoomed to the bridge. Bring the tip back onto the canvas.
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        self.select(-6, 0)
        self.command("cm_delete")
        self.assertFalse(self.ed.guard.vetoed)
        self.assertEqual(self.metal.size(), 2)

    def test_coincident(self):
        self.fixture(extra=BRIDGE)
        self.bridges(2)
        self.reject("cm_delete")
        self.bridges()
        self.command("cm_cut")
        self.assertFalse(self.ed.guard.vetoed)
        self.assertEqual(self.metal.size(), 4)
        self.bridges()
        self.reject("cm_cut")

    def test_exposed_narrow_path(self):
        self.fixture(extra=pya.Path([P(-9000, 0), P(-3000, 0)], 1000))
        self.bridges()
        self.reject("cm_delete", "M1.W1")
        for mode in ("Notify", "Post Edit"):
            panel.mode.currentText = mode
            self.bridges()
            self.command("cm_delete")
            self.assertFalse(self.ed.guard.vetoed)
            self.assertEqual(self.metal.size(), 4)
            self.assertIn("M1.W1", [v.rule for v in editor.snapshot(self.top, None).report(True)])
            self.command("cm_undo")

    def test_guard_fallback(self):
        self.fixture()
        self.select(-6)
        with patch.object(stock_delete, "assess", side_effect=ValueError("No exact replay")) as trial:
            self.command("cm_delete")
            trial.assert_called_once()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertIn("assignment", self.ed.rejected)
        self.assertEqual(self.witness.starts, 1)
        self.assertGreater(self.witness.changes, 0)
        self.assertEqual(self.metal.size(), 4)
        self.select(-6)
        panel.protected.checked = False
        self.command("cm_delete")
        self.assertEqual(self.metal.size(), 3)
        self.assertFalse(self.ed.guard.vetoed)
        panel.protected.checked = True


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Delete)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Delete preflight failed")
