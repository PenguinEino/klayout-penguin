# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic Qt drawing in native hierarchy contexts."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import pya
from penguin import child_context, editor, move_parent, occurrences, schematic
from penguin import stock_preview, streams, ui, verify

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "xschem")]
import channels
import examples
import private_copy
import real_keys
import test_stock_gui as gui

P, B = pya.Point, pya.Box


class NativeChild(unittest.TestCase):
    mouse, mode = gui.StockGui.mouse, gui.StockGui.mode

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()
        gui.results = Path(tempfile.mkdtemp(prefix="native-child-", dir=os.environ.get("PENGUIN_RESULTS")))
        print(gui.results, flush=True)
        cls.paths = examples.make(gui.results)

    def prepare(self, name):
        self.root = panel.generate(self.paths[name])
        self.view = self.root.view
        self.addCleanup(gui.window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.cv = self.view.active_cellview()
        self.instances = lambda: schematic._instances(self.root.top, self.root.project)

    def canvas_setup(self, layer, box):
        gui.settle()
        panel.tick()
        if self.cv.context_path or panel.ed is None:
            self.assertIsNotNone(panel.native)
            self.assertEqual(panel.native.pose, pya.ICplxTrans(self.pose))
        else:
            self.assertIs(panel.ed.parent, self.root)
        print("pose", self.pose, flush=True)
        self.cell = self.cv.cell
        self.view.zoom_box((self.pose * box).to_dtype(self.root.dbu))
        it = self.view.begin_layers()
        while not it.at_end():
            node = it.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS[layer]:
                self.view.current_layer = it
                break
            it.next()
        self.assertFalse(it.at_end())
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.tool = "box"

    def draw(self, a, b, caller=None, nets=None, contact=None):
        reject = caller is not None

        points = [a, b]
        if self.tool == "polygon":
            points = [a, P(a.x, b.y), b, P(b.x, a.y)]
        elif self.tool == "path":
            box = B(a, b)
            width = min(box.width(), box.height())
            self.view.set_config("edit-path-width", str(width * self.root.dbu))
            if box.width() > box.height():
                points = [P(pt.x, box.center().y) for pt in points]
            else:
                points = [P(box.center().x, pt.y) for pt in points]
        self.mode(self.tool)

        def event(pt, click, double=False):
            xy = (self.pose * pt).to_dtype(self.root.dbu)
            self.mouse(xy.x, xy.y, click=click, double=double)
        self.view.cancel()  # a rejected drawing stays on the canvas
        before = verify.revision(self.root.top)
        selected = list(self.view.each_object_selected())
        self.assertFalse(selected)
        for point in points[:-1]:
            event(point, True)
        event(points[-1], False)
        print("hover", panel.status.text, flush=True)
        self.assertEqual(before, verify.revision(self.root.top))
        self.assertEqual(bool(hooks.faults), reject, panel.status.text)
        if reject:
            fault = hooks.faults[0]
            self.assertEqual(fault.rule, "SHORT")
            self.assertIn("Parent " + caller + " · Short", fault.message)
            self.assertEqual(fault.nets, nets)
            self.assertTrue((self.pose * contact).enlarged(2).contains(fault.box.center()), str(fault.box))
            self.assertIn("µm", panel.status.text)
            self.assertTrue((self.pose * B(a, b)).enlarged(100).contains(fault.box.center()))
            detail = fault.message + panel.location(self.root, fault)
        else:
            self.assertIn("pending commit", panel.status.text)
            self.assertNotIn("unavailable", panel.status.text)
            self.assertFalse(panel.focus)
        event(points[-1], True, double=self.tool != "box")
        panel.tick()
        print("commit", panel.status.text, len(panel.focus), flush=True)
        self.assertEqual(before == verify.revision(self.root.top), reject)
        self.assertEqual(bool(panel.focus), reject)
        self.assertFalse(self.view.is_transacting())
        self.assertEqual(list(self.view.each_object_selected()), selected)
        if reject:
            self.assertTrue(self.root.guard.vetoed)
            self.assertIn(detail, panel.status.text)
        gui.record(status=panel.status.text, before=before, after=verify.revision(self.root.top))

    def legal(self, a, b, point, layer, expected):
        original = verify.revision(self.root.top)

        def check(present):
            project = schematic.child_project(self.root.project, self.cell.name)
            local = editor.snapshot(self.cell, project)
            full = editor.snapshot(self.root.top, self.root.project)
            self.assertFalse(full.report(True))
            self.assertEqual(local.has_conductor(layer, point), present)
            if project:
                self.assertFalse(local.report(True))
                self.assertEqual(local.probe(layer, point), {"A"} if present else set())
            for key, net in expected.items():
                pos = self.instances()[key].trans * point
                self.assertEqual(full.probe(layer, pos), {net} if present else set())

        check(False)
        self.draw(a, b)
        edited = verify.revision(self.root.top)
        check(True)
        index = self.cell.layout().find_layer(*editor.LAYERS[layer])
        shape, = (s for s in self.cell.shapes(index).each() if s.polygon and s.polygon.inside(point))
        self.assertFalse(shape.prop_id)
        self.assertEqual(shape.is_path(), self.tool == "path")
        gui.window.cm_undo()
        panel.tick()
        self.assertEqual(verify.revision(self.root.top), original)
        check(False)
        gui.window.cm_redo()
        panel.tick()
        self.assertEqual(verify.revision(self.root.top), edited)
        check(True)
        print("Undo/Redo and re-extraction PASS", edited, flush=True)
        streams.export(self.root, gui.results / f"{self.root.top.name}-{self.tool}.gds")

    def signoff(self):
        self.view.cancel()
        if self.cv.context_path:
            self.cv.ascend()
        else:
            self.view.select_cell(self.root.top.cell_index(), 0)
        panel.tick()
        self.assertIs(panel.ed, self.root)
        self.assertFalse(panel.focus or hooks.markers)
        subprocess.run(["klayout", "-e", "-nc", "-z", "-r", str(Path(__file__).resolve())],
                       env=dict(os.environ, PENGUIN_NATIVE_REOPEN=str(gui.results / self.root.top.name)),
                       check=True, timeout=360)
        self.assertTrue((gui.results / (self.root.top.name + ".verified")).is_file())

    def test_cross_layer(self):
        self.prepare("hierarchy")
        first = self.instances()["pg1:x1:block"]
        second = self.instances()["pg1:x2:block"]
        pose = pya.Trans(1, True, 500000, 500000)
        with self.root.change("Separate the two via routes"):
            first.trans = pose
            second.trans = pose * pya.Trans(150000, 0)
        original = verify.revision(self.root.top)
        panel.scope.currentText = first.cell.name
        panel.buttons["Edit cell"].click()
        child = panel.ed
        site = B(150000, 180000, 153000, 184000)
        routes = {}
        for layer in ("M1", "M2"):
            adds = child.base.via(P(2000, 182000))
            adds[layer] += pya.Region(B(0, 180000, 153000, 184000))
            routes[layer] = adds
            fault, = occurrences.check(child, adds, True, net="A")
            self.assertEqual((fault.layer, fault.box), (layer, site))

        for frame in ("definition", "first", "second"):
            if frame == "first":
                panel.scope.currentText = self.root.top.name
                panel.buttons["Edit cell"].click()
                self.cv.descend([pya.InstElement(first)])
            elif frame == "second":
                self.cv.ascend()
                self.cv.descend([pya.InstElement(second)])
            panel.tick()
            scope = child_context.native(self.root, definition=True)
            expected = site if frame == "definition" else pose * site
            for layer, adds in routes.items():
                layout = editor._trial_layout(self.root.top)
                trial = move_parent.ParentTrial(scope, layout)
                editor.put(trial.child, "A", adds)
                current, previous, faults = trial.review()
                fault, = faults
                preview = scope.display(fault, adds, previous, current)
                self.assertEqual((preview.layer, preview.box), (layer, expected))
                self.assertEqual(verify.revision(self.root.top), original)
                # Independent multi-layer transaction, no cached preview.
                self.view.transaction("Via route across two callers")
                editor.put(first.cell, "A", adds)
                self.view.commit()
                self.assertTrue(self.root.guard.vetoed)
                # The parent keeps the root contact in all three views.
                # Only the presentation in Edit cell uses definition DBU.
                self.assertEqual(self.root.last_fault, preview._replace(box=pose * site))
                self.assertEqual(self.root.native_fault[1], preview)
                self.assertEqual(verify.revision(self.root.top), original)
                panel.tick()
                print(frame, layer, panel.status.text, flush=True)
                self.assertIn("InverterChain/x1 ↔ InverterChain/x2", panel.status.text)
                point = expected.center().to_dtype(self.root.dbu)
                self.assertIn(f"{layer} ({point.x:g}, {point.y:g}) µm", panel.status.text)
                self.assertEqual(len(panel.focus), 1)
                self.assertEqual(panel.status.toolTip, panel.status.text)
                newer = "Verification complete" if layer == "M2" else None
                if newer:
                    panel.say(newer)
                legal = child.base.via(P(2000, 182000))
                legal[layer] += pya.Region(B(0, 180000, 130000, 184000))
                self.view.transaction("Shorter via route")
                editor.put(first.cell, "A", legal)
                self.view.commit()
                self.assertFalse(self.root.guard.vetoed, self.root.rejected)
                edited = verify.revision(self.root.top)
                self.assertNotEqual(edited, original)
                for action, revision in ((None, edited), (gui.window.cm_undo, original),
                                         (gui.window.cm_redo, edited), (gui.window.cm_undo, original)):
                    if action:
                        action()
                    panel.tick()
                    self.assertEqual(verify.revision(self.root.top), revision)
                    self.assertFalse(panel.focus)
                    self.assertEqual(panel.status.text, panel.status.toolTip)
                    self.assertNotIn("Rejected", panel.status.text)
                    if newer:
                        self.assertEqual(panel.status.text, newer)

    def test_joint(self):
        self.prepare("hierarchy")
        first = self.instances()["pg1:x1:block"]
        second = self.instances()["pg1:x2:block"]
        with self.root.change("Cross two untagged extensions"):
            first.trans = pya.Trans(500000, 500000)
            second.trans = pya.Trans(1, False, 697000, 506000)
            editor.put(first.cell, "A", {"M1": pya.Region(B(85000, 98000, 91000, 102000))})
        self.pose = second.trans
        self.cv.descend([pya.InstElement(second)])
        self.canvas_setup("M1", B(80000, 88000, 120000, 112000))
        # Root join (597,600) is (97,100) in x1 but (94,100) in x2.
        self.draw(P(88000, 99000), P(102000, 101000), "InverterChain/x1 ↔ InverterChain/x2",
                  ("A", "MID"), B(93000, 99000, 95000, 101000))

    def test_rotated_ascend(self):
        self.rotated(False, "x2")

    def test_reversed_pad(self):
        self.rotated(True, "x2")

    def test_first_caller(self):
        self.rotated(True, "x1")

    def test_reversed_edit_cell(self):
        self.rotated(True, "x2", edit_cell=True)

    def prepare_rotated(self, reverse, caller, edit_cell=False):
        self.prepare("hierarchy")
        first = self.instances()["pg1:x1:block"]
        second = self.instances()["pg1:x2:block"]
        with self.root.change("Set up rotated callers"):
            first.trans = pya.Trans(3, False, -500000, 500000)
            second.trans = pya.Trans(1, True, 500000, 500000)
            left, right = B(85000, 98000, 91000, 102000), B(109000, 98000, 115000, 102000)
            pad, obstacle = (right, left) if reverse else (left, right)
            offending = first if caller == "x1" else second
            editor.put(first.cell, "A", {"M1": pya.Region(pad)})
            editor.put(self.root.top, "GND" if reverse else "Y",
                       {"M1": pya.Region(offending.trans * obstacle)})
        x = 91000 if reverse else 109000
        nets = ("A", "GND") if caller == "x1" else (("GND", "MID") if reverse else ("MID", "Y"))
        if edit_cell:
            panel.scope.currentText = first.cell.name
            panel.buttons["Edit cell"].click()
            self.pose = pya.Trans()
        else:
            self.pose = first.trans
            self.cv.descend([pya.InstElement(first)])
        self.canvas_setup("M1", B(80000, 88000, 120000, 112000))
        return x, nets

    def pending_parent_short(self, *, saved=False):
        self.prepare_rotated(False, "x2")
        if saved:
            path = gui.results / (self._testMethodName + ".gds")
            self.view.save_as(self.view.active_cellview_index, str(path), pya.SaveLayoutOptions())
            self.assertFalse(self.view.is_dirty() or self.cv.is_dirty())
        self.mode("box")
        before = verify.revision(self.root.top)
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        for point in (P(88000, 99000), P(112000, 101000)):
            xy = (self.pose * point).to_dtype(self.root.dbu)
            self.mouse(xy.x, xy.y)
        self.assertTrue(self.root.guard.vetoed)
        self.assertEqual(self.root.native_fault[1].nets, ("MID", "Y"))
        self.assertTrue(self.root.rejected)
        self.assertFalse(self.view.is_transacting() or panel.focus)
        return before

    def test_rejected_box_keeps_saved_layout(self):
        """The other occurrence rejected the box. Only a later legal M1 box needs saving."""
        before = self.pending_parent_short(saved=True)
        self.assertFalse(self.view.is_dirty() or self.cv.is_dirty())
        real_keys.press(gui.qt.Key_Escape)
        panel.tick()
        self.assertEqual(verify.revision(self.root.top), before)
        self.assertFalse(self.view.is_dirty() or self.cv.is_dirty())
        self.mode("box")
        for point in (P(88000, 99000), P(97000, 101000)):
            xy = (self.pose * point).to_dtype(self.root.dbu)
            self.mouse(xy.x, xy.y)
        self.assertFalse(self.root.guard.vetoed or self.view.is_transacting())
        self.assertNotEqual(verify.revision(self.root.top), before)
        self.assertTrue(self.view.is_dirty() and self.cv.is_dirty())
        gui.window.cm_undo()
        self.assertEqual(verify.revision(self.root.top), before)

    def test_escape_after_parent_rollback(self):
        """A box in x1 shorts x2. Escape cancels the drawing before the next dock tick."""
        before = self.pending_parent_short()
        real_keys.press(gui.qt.Key_Escape)
        self.assertEqual(self.view.mode_name(), "select")
        panel.tick()
        self.assertFalse(panel.focus or self.root.native_fault or self.root.last_fault or self.root.rejected)
        self.assertNotIn("Short: MID, Y", panel.status.text)
        self.assertEqual(verify.revision(self.root.top), before)

    def test_escape_keeps_new_native_warning(self):
        """Replace just the pending notice in the child, leaving the root fault alone."""
        before = self.pending_parent_short()
        scope, fault = self.root.native_fault
        other = fault._replace(message="Another contact", box=fault.box.moved(3000, 2200))
        self.root.native_fault = scope, other
        real_keys.press(gui.qt.Key_Escape)
        panel.tick()
        self.assertIn(other.message, panel.status.text)
        marker, = panel.focus
        self.assertEqual(marker.fault, other)
        self.assertEqual(verify.revision(self.root.top), before)

    def rotated(self, reverse, caller, edit_cell=False):
        x, nets = self.prepare_rotated(reverse, caller, edit_cell)
        self.draw(P(88000, 99000), P(112000, 101000), "InverterChain/" + caller, nets,
                  B(x, 99000, x, 101000))
        if edit_cell:
            panel.scope.currentText = self.root.top.name
            panel.buttons["Edit cell"].click()
        else:
            self.cv.ascend()
        gui.settle()
        panel.tick()
        self.assertIs(panel.ed, self.root)
        self.assertFalse(panel.focus or hooks.markers)
        self.assertNotIn("Rejected", panel.status.text)

    def make_copy(self):
        self.prepare("mirror")
        channels.place_and_route(panel)
        panel.call(private_copy.make, self.root, "pg1:M1:0")
        self.select_cell("pg1:M1:0")
        self.pose = pya.Trans()
        self.canvas_setup("M1", B(-10000, -8000, 10000, 12000))

    def select_cell(self, uid):
        inst = self.instances()[uid]
        gui.settle()
        tree = next(w for w in gui.app.allWidgets() if w.objectName == "tree" and w.isVisible()
                    and w.inherits("QTreeView") and w.model and any(
                        w.model.index(i, 0).data().strip() == self.root.top.name
                        for i in range(w.model.rowCount())))
        model = tree.model
        root = next(index for index in (model.index(i, 0) for i in range(model.rowCount()))
                    if index.data().strip() == self.root.top.name)
        tree.expand(root)
        index = next(index for index in (model.index(i, 0, root) for i in range(model.rowCount(root)))
                     if index.data().strip() == inst.cell.name)
        tree.setCurrentIndex(index)
        gui.window.call_menu("cm_cell_select")
        gui.settle()
        self.assertEqual(self.cv.cell, inst.cell)
        self.assertFalse(self.cv.context_path)
        panel.tick()

    def test_leave_copy(self):
        self.make_copy()
        for newer in (None, "New verification message"):
            self.draw(P(-9000, 5500), P(-4000, 8500), "CurrentMirror/M1", ("GND", "REF"),
                      B(-5700, 5500, -4000, 8500))
            if newer:
                panel.say(newer)
            self.select_cell("pg1:M2:0")
            self.assertIsNone(panel.native)
            self.assertFalse(panel.focus or hooks.markers)
            self.assertNotIn("Rejected", panel.status.text)
            self.assertNotIn("CurrentMirror/M1", panel.status.toolTip)
            if newer:
                self.assertEqual(panel.status.text, newer)
            else:
                self.select_cell("pg1:M1:0")
                self.canvas_setup("M1", B(-10000, -8000, 10000, 12000))

    def test_copy(self):
        self.make_copy()
        for self.tool in ("box", "path", "polygon"):
            if self.tool != "box":
                gui.window.cm_undo()
                panel.tick()
            self.draw(P(-9000, 5500), P(-4000, 8500), "CurrentMirror/M1", ("GND", "REF"),
                      B(-5700, 5500, -4000, 8500))
            self.legal(P(-1000, 0), P(1000, -3500), P(0, -2500), "M1", {"pg1:M1:0": "REF"})
        self.signoff()

    def test_descend(self):
        self.prepare("hierarchy")
        self.instances()["pg1:x2:block"].trans = pya.Trans(2, True, 0, 0)
        self.root.refresh()
        channels.place_and_route(panel)
        inst = self.instances()["pg1:x2:block"]
        self.pose = inst.trans
        self.cv.descend([pya.InstElement(inst)])
        self.canvas_setup("M2", B(-20000, 35000, 25000, 83000))
        for self.tool in ("box", "path", "polygon"):
            if self.tool != "box":
                gui.window.cm_undo()
                panel.tick()
            self.draw(P(6000, 50000), P(9500, 72000), "InverterChain/x1", ("A", "MID"),
                      B(6000, 69900, 9500, 69900))
            self.legal(P(0, 48600), P(-5500, 52000), P(-4000, 50000), "M2",
                       {"pg1:x1:block": "A", "pg1:x2:block": "MID"})
        self.signoff()


def reopen(prefix):
    for tool in ("box", "path", "polygon"):
        path = prefix.parent / f"{prefix.name}-{tool}.gds"
        layout = pya.Layout()
        layout.read(str(path))
        top = layout.top_cell()
        project = schematic.load(streams.sidecar(path), top)
        assert not editor.snapshot(top, project).report(True)
        result = verify.run(top, project, prefix.parent / "official")
        assert result["drc_count"] == 0 and result["lvs_match"] and not result.get("port_error"), result
        print(path.name, "DRC 0 strict LVS PASS", result["layout_sha256"], flush=True)
    prefix.with_suffix(".verified").touch()


if "PENGUIN_NATIVE_REOPEN" in os.environ:
    reopen(Path(os.environ["PENGUIN_NATIVE_REOPEN"]))
else:
    panel, hooks = ui.panel, stock_preview.hooks
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(NativeChild)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native child drawings failed")
