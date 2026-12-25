# SPDX-License-Identifier: GPL-3.0-or-later
"""Stock Move of a shared, untagged wire through Descend and a parent path."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, streams, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_move_veto import B, P, R, Witness, examples, gui, hooks, panel, window

T = pya.Trans


class HierarchyOwnership(unittest.TestCase):
    mouse, mode, command = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command

    @classmethod
    def setUpClass(cls):
        assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
        gui.StockGui.setUpClass()
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="ownership-", dir=os.environ["PENGUIN_RESULTS"]))
        cls.project = schematic.read(examples.make(cls.folder)["hierarchy"])

    def fixture(self, *, descend=False, peer_only=False, isolated=False, protect=True):
        self.cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = self.cv.layout()
        self.root = ly.create_cell(self.project["cell"])
        self.cv.cell = self.root
        schematic.apply(self.root, self.project)
        blocks = schematic._instances(self.root, self.project)
        one, two = [blocks["pg1:" + name + ":block"] for name in ("x1", "x2")]
        self.one, self.child = one, one.cell
        self.assertEqual(two.cell, self.child)
        one.trans = T(1, False, 200000, 0) if descend else T()
        two.trans = T(1, True, 500000, 500000)
        if not isolated:
            for x, net in ((88000, "A"), (112000, "Y")):
                pad = B(x-4000, 90000, x+4000, 98000)
                if peer_only:
                    # Only the other occurrence changes owners.
                    editor.put(self.root, "A", {"M1": R(one.trans * pad)})
                    editor.put(self.root, "MID" if net == "A" else "Y", {"M1": R(two.trans * pad)})
                else:
                    editor.put(self.child, net, {"M1": R(pad)})
        self.layer = ly.layer(*editor.LAYERS["M1"])
        box = B(85000, 96000, 89000, 104000)
        # The sibling-only fixture also covers untagged Paths.
        metal = pya.Path([P(87000, 96000), P(87000, 104000)], 4000) if peer_only else box
        self.child.shapes(self.layer).insert(metal)
        self.ed = panel.add_editor(self.view, self.root, self.project)
        panel.mode.currentText = "Enforce"
        panel.protected.checked = protect
        panel.snap.checked = False
        if descend:
            self.cv.descend([pya.InstElement.new_i(one)])
        self.view.zoom_box((one.trans * B(80000, 88000, 120000, 112000)).to_dtype(ly.dbu))
        self.view.set_config("edit-grid", "1")
        self.view.set_config("edit-snap-to-objects", "false")
        gui.settle()
        panel.tick()
        self.assertEqual(self.ed.protect, protect)
        self.canvas, = (w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.view.clear_transactions()
        self.witness = Witness()
        self.witness.watch(ly)
        self.addCleanup(self.witness.detach)
        self.view.on_geometry_changed += self.witness.changed
        self.addCleanup(self.disconnect)

    def disconnect(self):
        self.view.on_geometry_changed -= self.witness.changed

    def state(self, root=None):
        top = root or self.root
        project = self.project if root is None else schematic.load(streams.sidecar(self.file), root)
        snap = editor.snapshot(top, project)
        blocks = schematic._instances(top, project)
        a, b = [blocks["pg1:" + name + ":block"] for name in ("x1", "x2")]
        metal = a.cell.shapes(top.layout().find_layer(*editor.LAYERS["M1"]))
        wire, = [s for s in metal.each() if s.bbox().bottom == 96000]
        self.assertFalse(editor.tag(wire, editor.NET))
        center = wire.bbox().center()
        return center.x, [sorted(snap.probe("M1", i.trans * center)) for i in (a, b)]

    def select(self):
        self.view.cancel()
        self.view.clear_object_selection()
        self.mode("select")
        obj = pya.ObjectInstPath()
        obj.cv_index = self.view.active_cellview_index
        obj.top = self.cv.cell_index
        if not self.cv.context_path:
            obj.append_path(pya.InstElement.new_i(self.one))
        obj.layer = self.layer
        obj.shape, = [s for s in self.child.shapes(self.layer).each() if s.bbox().bottom == 96000]
        self.view.object_selection = [obj]
        gui.settle()
        self.assertEqual(self.view.selection_size(), 1)
        self.mode("move")

    def point(self, x, click=True):
        pt = (self.one.trans * P(x*1000, 101000)).to_dtype(self.ed.dbu)
        self.mouse(pt.x, pt.y, click=click)

    def legal(self, x):
        self.select()
        self.point(x)
        self.point(x+1, click=False)
        self.assertFalse(hooks.faults, panel.status.text)
        self.point(x+1)
        panel.tick()
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertEqual(self.state(), ((x+1)*1000, [["A"], ["MID"]]))
        return verify.revision(self.root)

    def exercise(self, descend, peer_only):
        self.fixture(descend=descend, peer_only=peer_only)
        initial = verify.revision(self.root)
        before = self.legal(87)
        future = self.legal(88)
        self.command("cm_undo")
        panel.tick()
        self.select()
        self.point(88)
        selected = self.view.object_selection
        counts = self.witness.counts()
        self.point(112, click=False)
        expected = {("MID", "Y")} if peer_only else {("A", "MID"), ("MID", "Y")}
        self.assertEqual({v.nets for v in hooks.faults if v.rule == "SHORT"}, expected, panel.status.text)
        self.assertTrue(any("/x2" in v.message for v in hooks.faults))
        self.point(112)
        panel.tick()
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertIn("Rejected", panel.status.text)
        self.assertFalse(self.view.is_transacting())
        self.assertEqual(self.witness.counts(), counts)
        self.assertEqual(self.view.selection_size(), 1)
        self.assertEqual(self.view.object_selection, selected)
        self.assertEqual(verify.revision(self.root), before)
        self.assertEqual(self.state(), (88000, [["A"], ["MID"]]))
        self.file = self.folder / (self._testMethodName + ".gds")
        streams.export(self.ed, self.file)
        ly = pya.Layout()
        ly.read(str(self.file))
        self.assertEqual(self.state(ly.top_cell()), self.state())
        gui.record(case=self._testMethodName, revision=before, owners=self.state()[1], status=panel.status.text)
        self.command("cm_undo")  # The refused shape is still on the pointer.
        self.assertEqual(verify.revision(self.root), before)
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.root), future)
        self.command("cm_undo")
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.root), initial)

    def test_descend_other_root(self):
        self.fixture(descend=True)
        other = self.root.layout().create_cell("EXTERNAL")
        instance = other.insert(pya.CellInstArray(self.child.cell_index(), T()))
        self.ed.refresh()
        before = verify.revision(self.root), verify.revision(other)
        self.select()
        self.point(87)
        counts = self.witness.counts()
        self.point(88, click=False)
        self.assertIn("EXTERNAL", panel.status.text)
        self.point(88)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.witness.counts(), counts)
        self.assertEqual((verify.revision(self.root), verify.revision(other)), before)
        instance.delete()
        self.ed.refresh()
        self.legal(87)
        self.command("cm_undo")
        self.assertEqual(self.state()[0], 87000)

    def test_parent(self):
        self.exercise(False, False)

    def test_descend(self):
        self.exercise(True, False)

    def test_sibling_from_parent(self):
        self.exercise(False, True)

    def test_sibling_from_descend(self):
        self.exercise(True, True)

    def test_commit_independent_of_preview(self):
        self.commit_guard(False)

    def test_commit_during_descend(self):
        self.commit_guard(True)

    def commit_guard(self, descend):
        self.fixture(descend=descend, peer_only=True)
        before = self.legal(87)
        future = self.legal(88)
        self.command("cm_undo")
        self.select()
        self.point(88)
        starts = self.witness.starts
        with patch.object(hooks.move, "assess_final", return_value=([], "")) as early:
            self.point(112)
            early.assert_called_once()
        self.assertEqual(self.witness.starts, starts+1)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(verify.revision(self.root), before)
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.root), future)

    def test_unprotected(self):
        self.unprotected(False)

    def test_unprotected_descend(self):
        self.unprotected(True)

    def unprotected(self, descend):
        self.fixture(descend=descend, protect=False)
        self.select()
        self.point(87)
        self.point(112)
        self.assertEqual(self.state(), (112000, [["MID"], ["Y"]]))

    def test_destination_changed_after_hover(self):
        self.fixture(peer_only=True)
        # Simulate another editor changing the sibling's landing without
        # waiting for the dock. Never authorize the old clean hover result.
        peer = schematic._instances(self.root, self.project)["pg1:x2:block"]
        site = peer.trans * P(112000, 95000)
        landing, = [s for s in self.root.shapes(self.layer).each() if s.bbox().contains(site)]
        landing.set_property(editor.NET, editor.PREFIX + "MID")
        self.ed.refresh()
        self.select()
        self.point(87)
        self.point(112, click=False)
        self.assertFalse(hooks.faults, panel.status.text)
        landing.set_property(editor.NET, editor.PREFIX + "Y")
        before = verify.revision(self.root)
        self.point(112)
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertEqual(verify.revision(self.root), before)
        self.assertEqual(self.state(), (87000, [["A"], ["MID"]]))



if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(HierarchyOwnership)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Hierarchy ownership failed")
