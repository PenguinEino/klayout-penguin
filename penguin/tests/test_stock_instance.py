# SPDX-License-Identifier: GPL-3.0-or-later
"""Offscreen canvas regressions for direct, bound native instance moves."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, stock_candidate, stock_move, stock_preview, ui

package = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(package / "xschem"), str(package / "tests")]
import examples
import test_stock_gui
from test_body_role import geometry
from test_stock_gui import StockGui, settle, window, qt, app, B, R
from penguin import wording

wording.language = "en"

T = pya.Trans
dock = ui.panel


class Transactions(pya.EditorCheck):
    starts = 0

    def before_edit(self):
        self.starts += 1

    def validate(self, description):
        return True


class StockInstance(unittest.TestCase):
    mouse, mode, key, command = StockGui.mouse, StockGui.mode, StockGui.key, StockGui.command

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        if os.environ.get("PENGUIN_RESULTS"):
            test_stock_gui.results = Path(tempfile.mkdtemp(prefix="instances-", dir=os.environ["PENGUIN_RESULTS"]))
        cls.files = examples.make(temp.name)
        StockGui.setUpClass()

    def fixture(self, case="inv"):
        self.ed = dock.generate(self.files[case])
        self.root = self.ed
        self.view = self.ed.view
        self.addCleanup(window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.view.set_config("edit-grid", "0.5")
        self.view.set_config("edit-snap-to-objects", "false")
        self.view.set_config("edit-move-angle-mode", "any")
        dock.mode.currentText = "Enforce"
        dock.protected.checked = True
        if case == "inv":
            self.unit("M7").trans = T(52000, 2000)
            self.unit("M2").trans = T(80000, 0)
        self.ed.refresh()
        self.witness = Transactions()
        self.witness.watch(self.ed.top.layout())
        self.addCleanup(self.witness.detach)
        settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        settle()

    def unit(self, name):
        return schematic._instances(self.ed.top, self.ed.project)[schematic._uid(name, "block" if name.startswith("x") else 0)]

    def begin(self, names, start, *, wires=()):
        self.mode("select")
        paths = []
        for item in [self.unit(n) for n in names] + list(wires):
            path = pya.ObjectInstPath()
            path.cv_index = self.view.active_cellview_index
            path.top = self.ed.top.cell_index()
            if isinstance(item, pya.Instance):
                path.append_path(pya.InstElement.new_i(item))
            else:
                path.layer = self.ed.top.layout().find_layer(*editor.LAYERS["M1"])
                path.shape = item
            paths.append(path)
        self.view.object_selection = paths
        self.assertEqual(self.view.selection_size(), len(paths))
        self.original = geometry(self.root.top)
        self.mode("move")
        self.mouse(*start)

    def hover(self, point, rule=""):
        self.mouse(*point, click=False)
        hooks = stock_preview.hooks
        status = dock.status.text
        test_stock_gui.record(status=status, markers=len(hooks.markers))
        self.assertIs(hooks.ed, self.ed, status)
        self.assertEqual(geometry(self.root.top), self.original)
        self.assertNotIn("unavailable", status)
        if rule:
            self.assertTrue(hooks.faults, status)
            self.assertEqual(hooks.faults[0].rule, rule, status)
            self.assertIn(rule, status)
            return hooks.faults[0]
        self.assertFalse(hooks.faults, status)
        self.assertFalse(hooks.markers, status)

    def reject(self, point, reason, *, early=False):
        starts = self.witness.starts
        self.mouse(*point)
        self.assertEqual(geometry(self.root.top), self.original)
        self.assertFalse(self.view.is_transacting())
        dock.tick()
        self.assertIn(reason, self.ed.rejected + self.root.rejected + dock.status.text)
        if early:
            self.assertEqual(self.witness.starts, starts)
        self.assertFalse(stock_preview.hooks.markers)
        self.key(qt.Key_Escape)

    def accept(self, point):
        self.mouse(*point)
        after = geometry(self.root.top)
        self.assertNotEqual(after, self.original)
        self.assertFalse(stock_preview.hooks.markers)
        self.command("cm_undo")
        self.assertEqual(geometry(self.root.top), self.original)
        self.command("cm_redo")
        self.assertEqual(geometry(self.root.top), after)

    def test_body(self):
        self.fixture()
        self.view.zoom_box(pya.DBox(30, -16, 90, 19))
        self.begin(["M7"], (54, 2))
        fault = self.hover((64, 2), "INVALID")
        self.assertIn("M2.BG", fault.message)
        self.assertEqual(fault.nets, ("GND",))
        self.assertEqual(fault.box, B(68700, -1300, 71300, 1300))
        self.hover((55, 2))
        self.hover((64, 2), "INVALID")
        self.reject((64, 2), "M2.BG", early=True)
        self.begin(["M7"], (54, 2))
        self.hover((50, 2))
        self.accept((50, 2))
        self.assertEqual(self.unit("M7").trans, T(48000, 2000))

    def test_modes_and_cancel(self):
        self.fixture()
        self.view.zoom_box(pya.DBox(30, -16, 90, 19))
        for mode in editor.MODES:
            dock.mode.currentText = mode
            self.begin(["M7"], (54, 2))
            self.hover((56, 2), "WN.AP" if mode != "Post Edit" else "")
            self.hover((64, 2), "INVALID")
            self.key(qt.Key_Escape)
            self.assertIsNone(stock_preview.hooks.ed)
            self.assertFalse(stock_preview.hooks.markers)
            self.begin(["M7"], (54, 2))
            self.hover((56, 2), "WN.AP" if mode != "Post Edit" else "")
            if mode == "Enforce":
                self.reject((56, 2), "WN.AP", early=True)
            else:
                self.accept((56, 2))
                self.assertEqual(self.unit("M7").trans, T(54000, 2000))
                self.command("cm_undo")

    def test_batch(self):
        self.fixture()
        self.view.zoom_box(pya.DBox(26, -21, 104, 22))
        editor.put(self.ed.top, "A", {"M1": R(B(96000, -1000, 98000, 1000))})
        self.ed.refresh()
        self.begin(["M7", "M2"], (82, 0))
        fault = self.hover((97, 0), "SHORT")
        self.assertEqual(fault.nets, ("A", "Y"))
        self.assertTrue(B(96000, -1000, 98000, 1000).touches(fault.box))
        self.reject((97, 0), "Short", early=True)
        self.begin(["M7", "M2"], (82, 0))
        self.hover((88, 0))
        self.accept((88, 0))
        self.assertEqual(self.unit("M2").trans, T(86000, 0))
        self.assertEqual(self.unit("M7").trans, T(58000, 2000))

    def test_mixed_and_displaced_wire(self):
        self.fixture()
        dock.keep.checked = False  # Otherwise the wire follows. See test_keep_connected.
        self.addCleanup(setattr, dock.keep, "checked", True)
        self.view.zoom_box(pya.DBox(50, -18, 111, 18))
        layer = self.ed.top.layout().layer(*editor.LAYERS["M1"])
        shapes = self.ed.top.shapes(layer)
        wire = shapes.insert(B(81000, 0, 83000, 10000))
        wire.set_property(70, "hand drawn")
        editor.put(self.ed.top, "A", {"M1": R(B(96000, 8000, 98000, 10000))})
        self.ed.refresh()
        self.begin(["M2"], (82, 0))
        self.hover((90, 0), "UNKNOWN")
        self.reject((90, 0), "Retained", early=True)
        wire = next(s for s in shapes.each() if s.property(70))
        self.begin(["M2"], (82, 0), wires=[wire])
        fault = self.hover((97, 0), "SHORT")
        self.assertEqual(fault.nets, ("A", "Y"))
        self.assertTrue(B(96000, 8000, 98000, 10000).touches(fault.box))
        self.reject((97, 0), "Short", early=True)
        self.begin(["M2"], (82, 0), wires=[wire])
        self.hover((90, 0))
        self.accept((90, 0))
        self.assertEqual(self.unit("M2").trans, T(88000, 0))
        self.assertEqual(next(s.bbox() for s in shapes.each() if s.property(70)), B(89000, 0, 91000, 10000))

    def hierarchy(self, *, block=False, role=False, wire=False):
        self.fixture("hierarchy")
        self.unit("x1").trans = T(3, False, -500000, 500000)
        master = self.unit("x2")
        master.trans = T(1, True, 500000, 500000)
        self.step = master.trans
        self.root.refresh()
        if wire:
            editor.put(master.cell, "Y", {"M1": R(B(-1000, -36000, 1000, -34000))})
            editor.put(self.root.top, "MID", {"M1": R(self.step * B(39000, -36000, 41000, -34000))})
        elif role:
            index = self.root.top.layout().layer(*editor.LAYERS["WN"])
            self.root.top.shapes(index).insert(self.step * B(20000, -6000, 32000, 6000))
        else:
            editor.put(self.root.top, "MID", {"M1": R(self.step * B(41000, -1000, 43000, 1000))})
        self.root.refresh()
        if not block:
            dock.scope.currentText = master.cell.name
            dock.buttons["Edit cell"].click()
            self.ed = dock.ed
            self.assertIs(self.ed.parent, self.root)
            self.view.zoom_box(pya.DBox(-15, -22, 55, 22))
        else:
            self.view.zoom_box(pya.DBox(470, 480, 580, 565))
        settle()
        self.canvas.setFocus()

    def test_block(self):
        self.hierarchy(block=True)
        self.begin(["x2"], (500, 502))
        self.hover((500, 542), "SHORT")
        self.reject((500, 542), "Short", early=True)
        self.begin(["x2"], (500, 502))
        self.hover((500, 522))
        self.accept((500, 522))
        self.assertEqual(self.unit("x2").trans, T(0, 20000) * self.step)

    def test_shared_child(self):
        self.hierarchy()
        self.begin(["M2"], (2, 0))
        fault = self.hover((42, 0), "SHORT")
        self.assertEqual(fault.nets, ("MID", "Y"))
        self.assertIn("/x2", fault.message)
        self.assertTrue(fault.box.touches(B(41000, -1000, 43000, 1000)))
        self.reject((42, 0), "Short", early=True)

        # Undo leaves the inactive parent's display snapshot at the last
        # commit. A new trial must use today's live hierarchy, not that cache.
        self.begin(["M2"], (2, 0))
        self.hover((22, 0))
        self.accept((22, 0))
        self.command("cm_undo")
        self.assertTrue(window.manager().has_redo())
        self.begin(["M2"], (2, 0))
        self.hover((42, 0), "SHORT")
        self.assertTrue(self.root.dirty)
        old = self.root.base
        move = stock_preview.hooks.move
        with patch.object(schematic, "stale", side_effect=lambda p, *_: p is self.root.project):
            faults, why = move.assess_final()
        self.assertFalse(faults)
        self.assertIn("Save Xschem", why)
        self.assertEqual(move.assess_final(), ([], "No final candidate"))
        self.reject((42, 0), "Short", early=True)
        self.assertIs(self.root.base, old)
        self.assertTrue(self.root.dirty)
        self.assertTrue(window.manager().has_redo())

    def retry_before_refresh(self, names, wire, *, during=False):
        self.hierarchy(wire=wire)
        self.view.zoom_box(pya.DBox(-15, -46, 55, 10))
        start = (0, -35) if wire else (2, 0)
        safe, bad = (start[0]+20, start[1]), (start[0]+40, start[1])
        index = self.ed.top.layout().find_layer(*editor.LAYERS["M1"])

        def begin():
            # Undo can recycle the original shape handle.
            wires = [s for s in self.ed.top.shapes(index).each()
                     if s.bbox() == B(-1000, -36000, 1000, -34000)]
            self.assertEqual(len(wires), int(wire))
            self.begin(names, start, wires=wires)

        dock.tick()
        dock.timer.stop()
        self.addCleanup(dock.timer.start)
        begin()
        self.hover(safe)
        self.accept(safe)
        dock.tick()
        committed = geometry(self.root.top)
        self.command("cm_undo")
        self.assertEqual(geometry(self.root.top), self.original)
        begin()
        fault = self.hover(bad, "SHORT")
        self.assertIn("/x2", fault.message)
        self.assertEqual(fault.nets, ("MID", "Y"))
        for ed in (self.ed, self.root):
            self.assertTrue(ed.dirty)
            self.assertFalse(ed.base.matches(ed.top, editor.anchors(ed.top, ed.project),
                                             schematic.instance_name))
        move = stock_preview.hooks.move
        if wire:
            context, units, changes, edits = move.final
            key, = changes
            stale = (*key[:3], key[3] ^ 1)
            move.final = context, units, {stale: changes[key]}, {stale: edits[key]}
            faults, why = move.assess_final()
            self.assertFalse(faults)
            self.assertIn("source shape", why)
        else:
            with patch.object(schematic, "stale", side_effect=lambda p, *_: p is self.root.project):
                faults, why = move.assess_final()
            self.assertFalse(faults)
            self.assertIn("Save Xschem", why)
        self.assertEqual(move.assess_final(), ([], "No final candidate"))
        if during:
            dock.tick()
            self.assertFalse(self.ed.dirty)
            self.assertTrue(self.root.dirty)
        self.reject(bad, "Short", early=True)
        self.assertTrue(window.manager().has_redo())
        self.command("cm_redo")
        self.assertEqual(geometry(self.root.top), committed)

    def test_retry_instance_before_refresh(self):
        self.retry_before_refresh(["M2"], False)

    def test_retry_wire_before_refresh(self):
        self.retry_before_refresh([], True)

    def test_retry_mixed_before_refresh(self):
        self.retry_before_refresh(["M2"], True)

    def test_retry_refresh_during_move(self):
        self.retry_before_refresh(["M2"], True, during=True)

    def test_repeated_move_after_undo(self):
        self.hierarchy()
        dock.timer.stop()
        self.addCleanup(dock.timer.start)
        self.begin(["M2"], (2, 0))
        self.hover((22, 0))
        self.accept((22, 0))
        dock.tick()
        self.command("cm_undo")
        dock.tick()
        self.assertTrue(self.root.dirty)
        self.assertFalse(self.root.base.matches(self.root.top, editor.anchors(self.root.top, self.root.project),
                                                schematic.instance_name))
        self.begin(["M2"], (2, 0))
        with patch.object(stock_candidate, "assess", wraps=stock_candidate.assess) as trial:
            self.hover((42, 0), "SHORT")
            self.hover((42.1, 0), "SHORT")  # same native grid point
            self.assertEqual(trial.call_count, 1)
            self.reject((42, 0), "Short", early=True)
            self.assertEqual(sum(bool(call.kwargs.get("final")) for call in trial.call_args_list), 1)

    def replay(self, session, batch, *, reused=False):
        # Feed copied callbacks without relying on delivery of any DB signals.
        _, units, changes, edits = batch
        expected = stock_candidate.assess(self.ed, units, changes, edits, stock_move._ownership)
        session.begin_edits()
        session.instances, session.changes, session.edits = units, changes, edits
        with patch.object(stock_candidate, "assess", wraps=stock_candidate.assess) as trial:
            faults, message = session.end_edits()
        self.assertEqual((faults, session.parent_count), expected, message)
        self.assertEqual(trial.call_count, int(not reused))
        return faults

    def test_repeat_mixed_parent(self):
        self.hierarchy(wire=True)
        self.view.zoom_box(pya.DBox(-15, -46, 55, 10))
        layer = self.ed.top.layout().find_layer(*editor.LAYERS["M1"])
        wire = next(s for s in self.ed.top.shapes(layer).each() if s.bbox() == B(-1000, -36000, 1000, -34000))
        self.begin(["M2"], (0, -35), wires=[wire])
        self.hover((40, -35), "SHORT")
        batch = stock_preview.hooks.move.final
        self.key(qt.Key_Escape)
        session = stock_move.MoveSession(self.ed)
        self.addCleanup(session.close)
        self.replay(session, batch)[0].box.move(1000, 1000)
        self.replay(session, batch, reused=True)
        session.invalidate()
        self.replay(session, batch)
        self.root.mode = "Notify"
        self.replay(session, batch)
        self.root.protect = False
        self.assertFalse(self.replay(session, batch))
        self.root.protect = True
        self.assertTrue(self.replay(session, batch))
        peer = next(s for s in self.root.top.shapes(layer).each() if editor.tag(s, editor.NET) == "MID")
        peer.set_property(editor.NET, editor.PREFIX + "Y")
        self.assertFalse(self.replay(session, batch))
        self.unit("M2").cell.set_property(70, "master")
        self.replay(session, batch)
        self.replay(session, batch, reused=True)
        with patch.object(schematic, "stale", side_effect=lambda p, *_: p is self.root.project):
            session.begin_edits()
            session.instances, session.changes, session.edits = batch[1:]
            self.assertIn("Save Xschem", session.end_edits()[1])
        self.replay(session, batch)

    def test_repeat_large_layout(self):
        self.fixture()
        self.view.zoom_box(pya.DBox(30, -16, 90, 19))
        # Unrelated annotations must neither enable reuse nor change the trial.
        notes = self.ed.top.shapes(self.ed.top.layout().layer(255, 0))
        for x in range(4097):
            notes.insert(B(x, -100000, x + 1, -99999))
        self.ed.refresh()
        self.assertIsNone(stock_candidate.preview_inputs(self.ed))
        self.assertIsNotNone(stock_candidate.clean_inputs(self.ed))
        self.begin(["M7"], (54, 2))
        self.hover((55, 2))
        with patch.object(stock_candidate, "assess", wraps=stock_candidate.assess) as trial:
            self.hover((64, 2), "INVALID")
            self.hover((64.1, 2), "INVALID")  # same native grid point
            self.assertEqual(trial.call_count, 1)
            # Any edit since the extraction makes the next one count again.
            notes.insert(B(0, -99000, 1, -98999))
            self.assertIsNone(stock_candidate.clean_inputs(self.ed))
            self.original = geometry(self.root.top)
            self.hover((64, 2), "INVALID")
            self.assertGreater(trial.call_count, 1)
        # A property alone, such as another net on a wire, is an edit as well.
        self.ed.refresh()
        self.assertIsNotNone(stock_candidate.clean_inputs(self.ed))
        next(notes.each()).set_property(editor.NET, editor.PREFIX + "Y")
        self.assertIsNone(stock_candidate.clean_inputs(self.ed))
        self.original = geometry(self.root.top)
        self.reject((64, 2), "M2.BG", early=True)

    def test_shared_child_well(self):
        self.hierarchy(role=True)
        self.begin(["M2"], (2, 0))
        fault = self.hover((42, 0), "INVALID")
        self.assertIn("x2/M2.BG", fault.message)
        self.assertEqual(fault.box, B(28700, -1300, 31300, 1300))
        self.reject((42, 0), "M2.BG", early=True)

    def test_parent_mode_and_protection(self):
        self.hierarchy()
        self.root.mode = "Enforce"
        self.ed.mode = "Post Edit"
        self.begin(["M2"], (2, 0))
        fault = self.hover((39, 0), "M1.S1")
        self.assertIn("/x2", fault.message)
        self.assertIn("Parent Enforce", dock.status.text)
        self.assertTrue(stock_preview.hooks.move.preview_blocked)
        self.assertTrue(stock_preview.hooks.move.assess_final()[1])
        self.reject((39, 0), "M1.S1")
        self.root.mode = "Notify"
        self.ed.mode = "Enforce"
        self.begin(["M2"], (2, 0))
        self.hover((39, 0), "M1.S1")
        self.assertIn("Parent Notify", dock.status.text)
        self.assertFalse(stock_preview.hooks.move.preview_blocked)
        self.accept((39, 0))
        self.command("cm_undo")
        self.root.protect = False
        self.begin(["M2"], (2, 0))
        self.hover((42, 0))
        self.assertTrue(stock_preview.hooks.move.assess_final()[1])
        self.key(qt.Key_Escape)

    def test_the_cell_of_the_last_time(self):
        """The next start has this cell in Tool Options already. Choosing it again changes nothing there."""
        main = pya.Dispatcher.instance()
        for key, value in (("lib-name", editor.PROCESS.name), ("cell-name", "cont_g"), ("pcell-parameters", "")):
            self.addCleanup(main.set_config, "edit-inst-" + key, main.get_config("edit-inst-" + key))
            main.set_config("edit-inst-" + key, value)
        self.fixture()
        self.view.zoom_box(pya.DBox(0, -30, 60, 10))
        self.mode("instance")
        before = self.ed.top.child_instances()
        self.mouse(20, -20)
        self.assertEqual(self.ed.top.child_instances(), before + 1)
        self.assertTrue([i for i in self.ed.top.each_inst() if i.cell.basic_name() == "cont_g"])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(StockInstance)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native instance trials failed")
