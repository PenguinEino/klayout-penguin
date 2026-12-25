# SPDX-License-Identifier: GPL-3.0-or-later
"""Real Qt terminal clicks for guarded drawing and Boolean operations."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, stock_click, stock_draw, streams, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import draw
from test_move_veto import MoveVeto, Witness, B, P, examples, gui, hooks, panel, window
from test_stock_hierarchy import StockHierarchy
from test_stock_boolean import state as shape_state
import test_imported_guard as imported
from test_native_snap import NativeSnap


class DrawVeto(unittest.TestCase):
    fixture, stop_observing = MoveVeto.fixture, MoveVeto.stop_observing
    mouse, mode = MoveVeto.mouse, MoveVeto.mode
    press_here, position = NativeSnap.press_here, NativeSnap.position

    @classmethod
    def setUpClass(cls):
        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name).resolve()
        if os.environ.get("PENGUIN_RESULTS"):
            cls.folder = Path(tempfile.mkdtemp(prefix="draw-veto-", dir=os.environ["PENGUIN_RESULTS"])).resolve()
            gui.results = cls.folder
        cls.sources = examples.make(cls.folder)
        gui.StockGui.setUpClass()

    def layer(self):
        self.view.cancel()
        panel.snap.checked = False
        node = self.view.begin_layers()
        while not node.at_end():
            item = node.current()
            if (item.source_layer, item.source_datatype) == editor.LAYERS["M1"]:
                self.view.current_layer = node
                break
            node.next()
        self.assertFalse(node.at_end())
        self.view.set_config("edit-path-width", "2")
        self.view.set_config("edit-snap-to-objects", "false")
        self.view.set_config("edit-grid", "0.1")
        self.addCleanup(self.view.set_config, "combine-mode", "add")
        gui.settle()
        panel.tick()

    def observe(self, ed):
        self.ed, self.view, self.top = ed, ed.view, ed.top
        self.canvas, = (w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.witness = Witness()
        self.witness.watch(self.top.layout())
        self.addCleanup(self.witness.detach)
        self.view.on_geometry_changed += self.witness.changed
        self.addCleanup(self.stop_observing)
        self.layer()

    def state(self):
        root = self.ed.parent or self.ed
        return (verify.revision(root.top), self.view.is_dirty(), self.view.active_cellview().is_dirty(),
                self.ed.dirty, root.dirty, window.manager().has_undo(), window.manager().has_redo(),
                self.witness.counts(), sorted(str(obj.shape) for obj in self.view.each_object_selected()))

    def draw(self, points, rule="", *, tool="box", combine="add", tick=True, trials=None):
        self.view.cancel()  # A rejected drawing stays open. test_keep_drawing continues it.
        self.view.set_config("combine-mode", combine)
        self.mode(tool)
        gui.settle()
        if tick:
            panel.tick()
        self.ed.guard.vetoed = False
        before, report = self.state(), panel.report
        # test_click_veto covers the earlier refusal of a click. Here the finished shape has to be refused.
        with patch.object(panel, "present_rejection", wraps=panel.present_rejection) as display, \
                patch.object(stock_click, "assess", return_value=None):
            for i, point in enumerate(points):
                if combine != "add" and i == len(points)-1:
                    self.mouse(*point, click=False)
                    self.assertEqual(self.state(), before)
                    self.assertIn("+blue −violet", panel.status.text)
                    self.assertEqual(hooks.faults[0].rule if hooks.faults else "", rule, panel.status.text)
                    colors = {m.color & 0xffffff for m in hooks.markers}
                    if combine == "diff":
                        self.assertTrue({ui.BLUE, ui.VIOLET} <= colors)
                    if trials is not None:
                        hovered = trials[-1]
                        trials.clear()
                    gui.record(tool=tool, preview=panel.status.text, colors=sorted(colors))
                self.mouse(*point, double=(tool != "box" and i == len(points)-1))
        if trials is not None:
            self.assertEqual(hovered, trials[-1])
        self.assertFalse(self.view.is_transacting())
        self.assertIsNone(hooks.ed)
        self.assertFalse(hooks.markers)
        status = panel.status.text
        if rule:
            self.assertTrue(self.ed.guard.vetoed, status)
            self.assertEqual(self.state(), before, status)
            self.assertIs(panel.report, report)
            fault, = [call.kwargs["immediate"] for call in display.call_args_list if call.kwargs.get("immediate")]
            self.assertEqual(fault.rule, rule, status)
            self.assertIn(fault.message, status)
            self.assertTrue(panel.focus)
            self.assertFalse(fault.box.empty())
            gui.record(veto=rule, tool=tool, combine=combine, status=status, unchanged=before)
            return fault
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected or status)
        self.assertEqual(self.witness.starts, before[7][0]+1)
        self.assertEqual(self.witness.checks, before[7][2]+1)
        self.assertNotEqual(self.state()[0], before[0])

    def end_drawing(self):
        """The refused click has left the start of the drawing. Undo takes back only that."""
        before = verify.revision(self.top)
        window.cm_undo()
        gui.settle()
        self.assertEqual(verify.revision(self.top), before)

    def test_linked_report_and_retry(self):
        self.fixture(linked=True)
        self.export = self.folder / "export.gds"
        panel.save(str(self.export))
        self.hashes = {}
        self.saved_revision = hashlib.sha256(verify.snapshot.ordered(self.saved.read_bytes())).hexdigest()
        MoveVeto.signoff(self, "before draw")
        panel.show_findings()
        report = panel.report
        self.view.zoom_box(pya.DBox(-13, 10, 14, 28))
        self.layer()
        for mode in editor.MODES:
            panel.mode.currentText = mode
            for tool, combine, points in [
                    ("box", "add", [(0, 18), (6.4, 20)]),
                    ("path", "add", [(0, 19), (6.4, 19)]),
                    ("polygon", "add", [(0, 18), (0, 20), (6.4, 20), (6.4, 18)]),
                    ("polygon", "merge", [(0, 18), (0, 20), (6.4, 20), (6.4, 18)])]:
                fault = self.draw(points, "SHORT", tool=tool, combine=combine)
                self.assertEqual(fault.nets, ("A", "Y"))
                panel.tick()
                self.assertIs(panel.report, report)
                self.assertIs(panel.findings.report, report)
                self.assertTrue(panel.findings.dialog.isVisible())
                self.assertFalse(self.view.is_dirty())
        self.draw([(0, 18), (-7, 20)])
        panel.tick()
        self.assertIsNone(panel.report)
        self.assertIsNone(panel.findings.report)
        self.assertTrue(self.view.is_dirty())
        after = self.state()[0]
        window.cm_undo()
        gui.settle()
        self.assertTrue(window.manager().has_redo())
        self.draw([(0, 19), (6.4, 19)], "SHORT", tool="path")
        self.end_drawing()
        window.cm_redo()
        gui.settle()
        self.assertEqual(self.state()[0], after)

    def other_view(self):
        cv = window.create_layout("TR-1um", 1)
        view = window.current_view()
        index = window.current_view_index

        def close():
            if not view._destroyed():
                window.current_view_index = index
                window.close_current_view()
                panel.tick()

        self.addCleanup(close)
        cv.cell = cv.layout().create_cell("OTHER")
        return index, panel.add_editor(view, cv.cell)

    def test_view_switch_bridge(self):
        self.fixture()
        self.layer()
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        original = window.current_view_index
        self.other_view()
        panel.mode.currentText = "Notify"
        panel.protected.checked = False
        window.current_view_index = original
        # No timer or explicit dock refresh between switching and drawing.
        self.assertIs(panel.require(), self.ed)
        self.assertTrue(panel.protected.checked and self.ed.protect)
        self.assertEqual(panel.mode.currentText, "Enforce")
        bridge = [(-10, -1), (10, 1)]
        before = verify.revision(self.top)
        self.assertEqual(self.draw(bridge, "SHORT", tick=False).nets, ("A", "B"))
        self.draw([(-10, -1), (0, 1)], tick=False)
        after = verify.revision(self.top)
        window.cm_undo()
        gui.settle()
        self.assertEqual(verify.revision(self.top), before)
        self.assertTrue(window.manager().has_redo())
        self.draw(bridge, "SHORT")
        self.end_drawing()
        window.cm_redo()
        gui.settle()
        self.assertEqual(verify.revision(self.top), after)

    def test_settings_before_timer(self):
        self.fixture()
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        original = window.current_view_index
        second, other = self.other_view()
        panel.mode.currentText = "Notify"
        window.current_view_index = original
        self.assertIs(panel.require(), self.ed)
        window.current_view_index = second
        self.assertEqual(panel.mode.currentText, "Notify")
        panel.protected.click()
        self.assertEqual((self.ed.protect, other.protect), (True, False))
        window.current_view_index = original
        self.assertTrue(panel.protected.checked)
        panel.mode.currentText = "Post Edit"
        self.assertEqual((self.ed.mode, other.mode), ("Post Edit", "Notify"))
        panel.mode.currentText = "Enforce"
        self.layer()
        self.assertEqual(self.draw([(-10, -1), (10, 1)], "SHORT").nets, ("A", "B"))

    def test_nested_settings(self):
        self.fixture()
        panel.protected.click()
        original = window.current_view_index
        second, other = self.other_view()
        window.current_view_index = original
        observed = []

        def switch():
            window.current_view_index = second
            window.current_view_index = original
            panel.protected.click()
            observed.append((panel.protected.checked, self.ed.protect))
            window.current_view_index = second
            panel.mode.currentText = "Notify"
            panel.protected.click()
            observed.append((panel.protected.checked, other.protect))
            window.current_view_index = original
            # An older toggle delivered after a nested switch is obsolete.
            panel.settings(protect=False)
            observed.append((panel.protected.checked, self.ed.protect))

        panel.call(switch)
        panel.tick()
        self.assertEqual(observed, [(True, True), (False, False), (True, True)])
        self.assertEqual((other.mode, other.protect), ("Notify", False))
        self.assertEqual((self.ed.mode, self.ed.protect), ("Enforce", True))
        self.assertTrue(panel.protected.checked)
        self.layer()
        self.draw([(-10, -1), (10, 1)], "SHORT")

    def test_rapid_protect_click(self):
        self.fixture()
        original = window.current_view_index
        second, other = self.other_view()
        panel.mode.currentText = "Notify"
        window.current_view_index = original
        panel.timer.start(160)
        window.current_view_index = second
        gui.app.processEvents()
        time.sleep(0.050)
        gui.app.processEvents()
        panel.protected.click()
        self.assertEqual((self.ed.protect, other.protect), (True, False))
        window.current_view_index = original
        self.layer()
        self.draw([(-10, -1), (10, 1)], "SHORT")

    def test_stale_settings_and_close(self):
        self.fixture()
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        original = window.current_view_index
        second, other = self.other_view()
        panel.mode.currentText = "Notify"
        window.current_view_index = original
        # Simulate a view switch nested in another dock command.
        panel.call(setattr, window, "current_view_index", second)
        self.assertIs(panel.require(), other)
        self.assertEqual(panel.mode.currentText, "Notify")
        panel.protected.click()
        self.assertIs(panel.require(), other)
        self.assertEqual((other.mode, other.protect), ("Notify", False))
        self.assertEqual((self.ed.mode, self.ed.protect), ("Enforce", True))
        # Even a missed notification must not copy the inactive protection.
        with patch.object(panel, "sync_view"):
            window.current_view_index = original
        panel.mode.currentText = "Post Edit"
        self.assertEqual((self.ed.mode, self.ed.protect), ("Post Edit", True))
        self.assertEqual((other.mode, other.protect), ("Notify", False))
        window.current_view_index = second
        window.close_current_view()
        self.assertIs(panel.require(), self.ed)
        self.assertTrue(panel.protected.checked)
        window.create_layout("TR-1um", 1)
        try:
            self.assertIsNone(panel.ed)
            panel.protected.click()
            self.assertTrue(self.ed.protect)
        finally:
            window.close_current_view()
        self.assertIs(panel.require(), self.ed)
        self.assertTrue(panel.protected.checked)

    def test_view_settings(self):
        self.fixture()
        original = window.current_view_index
        panel.mode.currentText = "Notify"
        panel.protected.checked = False
        second, other = self.other_view()

        def check(active, mode, protect):
            panel.tick()
            self.assertIs(panel.require(), active)
            self.assertEqual((panel.mode.currentText, panel.protected.checked), (mode, protect))
            self.assertEqual((active.mode, active.protect), (mode, protect))

        check(other, "Enforce", True)
        window.current_view_index = original
        check(self.ed, "Notify", False)
        panel.attach()
        self.ed = panel.require()
        check(self.ed, "Notify", False)
        window.current_view_index = second
        check(other, "Enforce", True)
        panel.mode.currentText = "Post Edit"
        check(other, "Post Edit", True)
        window.close_current_view()
        check(self.ed, "Notify", False)

    def test_reloaded_boolean(self):
        self.fixture(linked=True)
        self.view.zoom_box(pya.DBox(-13, 10, 14, 28))
        self.layer()
        self.draw([(0, 19), (6.4, 19)], "SHORT", tool="path", combine="merge")
        self.draw([(0, 19), (-7, 19)], tool="path", combine="merge")
        after = shape_state(self.top)
        window.cm_undo()
        gui.settle()
        self.assertNotEqual(shape_state(self.top), after)
        window.cm_redo()
        gui.settle()
        self.assertEqual(shape_state(self.top), after)
        path = self.folder / "boolean.gds"
        panel.save(str(path))
        layout = pya.Layout()
        layout.read(str(path))
        top = layout.top_cell()
        project = schematic.load(streams.sidecar(path), top)
        self.assertEqual(project, self.ed.project)
        result = verify.run(top, project, self.folder / "boolean-signoff")
        gui.record(reload=str(path), directory=str(result["directory"]),
                   drc=result["drc_count"], lvs=result["lvs_match"])
        self.assertEqual(result["drc_count"], 0)
        self.assertTrue(result["lvs_match"])

    def test_mode_and_fallback(self):
        self.fixture()
        self.layer()
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.draw([(-10, -1), (10, 1)], "SHORT")
            self.draw([(-2, -1), (2, 1)])
            self.assertEqual(editor.snapshot(self.top, None).probe("M1", P()), set())
            window.cm_undo()
            gui.settle()
            if mode == "Enforce":
                self.draw([(-10, -1), (8, 1)], "M1.S1")
            else:
                self.draw([(-10, -1), (8, 1)])
                self.assertIn("M1.S1", [v.rule for v in editor.snapshot(self.top, None).report(True)])
                window.cm_undo()
                gui.settle()
        self.mode("box")
        self.mouse(-10, -1)
        self.mouse(10, 1, click=False)
        before = self.witness.starts
        with patch.object(stock_draw, "assess", side_effect=ValueError("No exact replay")) as trial:
            self.mouse(10, 1)
            trial.assert_called_once()
        self.assertEqual(self.witness.starts, before + 1)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertFalse(self.ed.base.probe("M1", P()))

    def test_native_boolean_matrix(self):
        self.fixture()
        self.layer()
        original = stock_draw._apply
        trials = []

        def capture(ed, top, layer, index, removed, added):
            # Copy while the preview/commit scratch handles are still live.
            trials.append((index, [(str(s.polygon), s.prop_id) for s in removed],
                           sorted((str(s.polygon), s.prop_id) for s in added)))
            return original(ed, top, layer, index, removed, added)

        for op, left, right, rule in (("merge", -10, 10, "SHORT"), ("diff", -10, 10, "SHORT"),
                                      ("erase", -16, -8, "M1.W1"), ("mask", -16, -8, "")):
            for tool, points in (("box", [(left, -1), (right, 1)]),
                                 ("path", [(left, 0), (right, 0)]),
                                 ("polygon", [(left, -1), (left, 1), (right, 1), (right, -1)])):
                with self.subTest(op=op, tool=tool), patch.object(stock_draw, "_apply", capture):
                    trials.clear()
                    self.draw(points, rule, tool=tool, combine=op, trials=trials)
                    if not rule:
                        window.cm_undo()
                        gui.settle()

    def test_boolean_output(self):
        self.fixture()
        self.layer()
        self.draw([(-10, -1), (10, 1)], "SHORT", combine="merge")
        # Original + new-only Diff pieces touch by edge.
        self.draw([(-10, -1), (10, 1)], "SHORT", combine="diff")
        self.draw([(-16, -1.5), (-8, 3)], "M1.W1", combine="erase")
        self.draw([(-16, -1), (-8, 0)], "M1.W1", combine="mask")
        self.draw([(-16, -1), (-8, 1)], combine="mask")

        # Redo may change the order of GDS records. Compare every M1 shape and its properties.
        def geometry():
            index = self.top.layout().find_layer(*editor.LAYERS["M1"])
            return sorted((str(s), s.prop_id) for s in self.top.shapes(index).each())

        accepted = geometry()
        window.cm_undo()
        gui.settle()
        self.draw([(-16, -1.5), (-8, 3)], "M1.W1", combine="erase")
        self.draw([(-16, -1), (-8, 0)], "M1.W1", combine="mask")
        self.assertTrue(window.manager().has_redo())
        self.end_drawing()
        window.cm_redo()
        gui.settle()
        self.assertEqual(geometry(), accepted)
        self.assertFalse(window.manager().has_redo())

    def test_exact_hover_and_obstacle(self):
        self.fixture()
        self.layer()
        self.mode("box")
        self.mouse(-10, -1)
        self.mouse(0, 1, click=False)
        self.assertIsNotNone(hooks.clean_add)
        before = self.witness.counts()
        # No extra motion to invalidate a previously clean candidate.
        editor.put(self.top, "C", {"M1": pya.Region(B(-5000, -1000, -2000, 1000))})
        current = verify.revision(self.top)
        with patch.object(stock_draw, "assess", wraps=stock_draw.assess) as trial:
            self.press_here(0, 1)
            trial.assert_called_once()
        self.assertIn("Short: A, C", panel.status.text)
        self.assertEqual(self.witness.starts, before[0])
        self.assertEqual(verify.revision(self.top), current)

    def test_clean_insert_still_runs_guard(self):
        self.fixture()
        self.layer()
        with patch.object(stock_draw, "assess", wraps=stock_draw.assess) as trial:
            self.draw([(-10, -1), (0, 1)])
            trial.assert_not_called()
        self.assertEqual(self.ed.base.probe("M1", P(-3000, 0)), {"A"})

    def test_combined_port(self):
        self.fixture(linked=True)
        self.view.zoom_box(pya.DBox(-7, -7, 9, 7))
        self.layer()
        # A single rectangular pad still covering the label remains valid.
        self.draw([(-2, -2), (-1.2, 2)], combine="erase")
        fault = self.draw([(-0.5, -2), (0.5, 2)], "INVALID", combine="erase")
        self.assertIn("duplicated port", fault.message)
        index = self.top.layout().find_layer(*editor.LAYERS["M1"])
        uid = schematic._uid(next(p["name"] for p in self.ed.project["ports"] if p["net"] == "A"), "port")
        pad = next(s for s in self.top.shapes(index).each() if s.property(schematic._ID) == uid)
        other = pya.Shapes()
        forged = other.insert(pad.polygon)
        forged.set_property(schematic._ID, schematic._uid("stale", "port"))
        before = self.state()
        fault, parent = stock_draw.assess(self.ed, index, [pad], [forged])
        self.assertTrue(fault and not parent)
        self.assertIn("stale", fault.message)
        self.assertEqual(self.state(), before)

    def test_parent(self):
        shared = StockHierarchy("test_move")
        self.addCleanup(shared.doCleanups)
        shared.project = schematic.read(self.sources["hierarchy"])
        shared.fixture()
        self.observe(shared.ed)
        fault = self.draw([(90, 99), (110, 101)], "SHORT")
        self.assertIn("/x2", fault.message)
        self.assertTrue(shared.parent.guard.vetoed)
        self.assertTrue(shared.hit.touches(fault.box))
        self.draw([(90, 99), (103, 101)])

    def test_external_root(self):
        shared = StockHierarchy("test_move")
        self.addCleanup(shared.doCleanups)
        shared.project = schematic.read(self.sources["hierarchy"])
        shared.fixture()
        ed, cell = shared.ed, shared.cell
        other = cell.layout().create_cell("ROOT_B")
        inst = other.insert(pya.CellInstArray(cell.cell_index(), pya.Trans()))
        via = P(88000, 100000)
        editor.put(other, "Y", {"M2": pya.Region(B(via, via).enlarged(4000))})
        shared.parent.refresh()
        ed.refresh()
        self.observe(ed)

        def state():
            return (verify.revision(shared.root), verify.revision(other), window.manager().has_undo(),
                    window.manager().has_redo(), ed.view.is_transacting(),
                    sorted(str(obj.shape) for obj in ed.view.each_object_selected()))

        # A shared child must not veto a parent-only edit. Leave a real
        # Redo entry to detect any accidental transaction during rejection.
        original = state()
        ed.view.transaction("parent only")
        editor.put(shared.root, "Y", {"M1": pya.Region(B(-9000, -9000, -5000, -5000))})
        ed.view.commit()
        self.assertNotEqual(state()[0], original[0])
        window.cm_undo()
        gui.settle()
        panel.tick()
        self.assertTrue(window.manager().has_redo())
        before = state()
        fault = self.draw([(90, 99), (103, 101)], "UNSUPPORTED")
        self.assertIn("ROOT_B", fault.message)
        # Bypass all hooks and write the locally legal landing in a native transaction.
        ed.view.transaction("external via")
        editor.put(cell, "A", ed.base.via(via))
        ed.view.commit()
        self.assertIn("ROOT_B", ed.rejected or shared.parent.rejected)
        self.assertEqual(state(), before)
        self.assertEqual(editor.snapshot(other, None).probe("M2", via), {"Y"})
        self.end_drawing()

        inst.delete()
        shared.parent.refresh()
        ed.refresh()
        legal = state()
        draw.via(ed, "A", "M1", via)
        after = state()
        self.assertNotEqual(after[0], legal[0])
        window.cm_undo()
        gui.settle()
        self.assertEqual(state()[:2], legal[:2])
        window.cm_redo()
        gui.settle()
        self.assertEqual(state()[:2], after[:2])

    def test_static_port(self):
        source = self.sources["mirror"]
        original = panel.generate(source)
        channels.place_and_route(panel)
        path = self.folder / "static.gds"
        poses = imported.imported(original, path, mixed=True)
        window.close_current_view()
        ed = imported.bind(path, source, poses, True)
        self.addCleanup(window.close_current_view)
        self.addCleanup(ed.view.cancel)
        ed.view.zoom_box(pya.DBox(-10, -7, 10, 7))
        self.observe(ed)
        fault = self.draw([(-0.5, -2), (0.5, 2)], "INVALID", combine="erase")
        self.assertIn("Port REF", fault.message)
        self.draw([(-2.0, -2), (-1.7, 2)], combine="erase")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DrawVeto)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Stock drawing preflight failed")
