# SPDX-License-Identifier: GPL-3.0-or-later
"""Qt Move and Partial rejection before a protected layout is written."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, stock_move, stock_preview, streams, ui, verify

base = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(base / "tests"), str(base / "xschem"), str(base)]
import channels
import audit
import draw
import examples
import test_stock_gui as gui
from test_stock_hierarchy import StockHierarchy

# These checks read the aids that are off by default.
ui.panel.details.checked = True

panel, hooks = ui.panel, stock_preview.hooks
window = panel.window
B, P, R = pya.Box, pya.Point, pya.Region


class Witness(pya.EditorCheck):
    """A rollback can restore all geometry. Observe transactions independently."""
    starts = changes = checks = 0

    def before_edit(self):
        self.starts += 1

    def validate(self, description):
        self.checks += 1
        return True

    def changed(self, *_):
        self.changes += 1

    def counts(self):
        return self.starts, self.changes, self.checks


class MoveVeto(unittest.TestCase):
    mouse, mode = gui.StockGui.mouse, gui.StockGui.mode

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        root = os.environ.get("PENGUIN_RESULTS")
        if root:
            cls.folder = Path(tempfile.mkdtemp(prefix="move-veto-", dir=root))
            gui.results = cls.folder
        else:
            tmp = tempfile.TemporaryDirectory()
            cls.addClassCleanup(tmp.cleanup)
            cls.folder = Path(tmp.name)
        cls.sources = examples.make(cls.folder)
        window.resize(1554, 1020)  # The canvas is 1208×884, see test_stock_gui.py.
        window.show()
        window.synchronous = True
        gui.settle()

    def fixture(self, linked=False):
        if linked:
            self.ed = panel.generate(self.sources["inv"])
            panel.call(channels.place_and_route, panel)
            box = pya.DBox(22, 34, 44, 50)
        else:
            cv = window.create_layout("TR-1um", 1)
            top = cv.layout().create_cell("MOVE_VETO")
            cv.cell = top
            for x, y, net in [(-12000, 0, "A"), (-12000, 8000, "A"), (12000, 0, "B")]:
                editor.put(top, net, {"M1": R(B(x-3000, y-2000, x+3000, y+2000))})
            self.ed = panel.add_editor(window.current_view(), top)
            box = pya.DBox(-20, -12, 20, 12)
        self.view, self.top = self.ed.view, self.ed.top
        self.addCleanup(window.close_current_view)
        self.addCleanup(self.view.cancel)
        self.view.zoom_box(box)
        self.mode("select")
        panel.protected.checked = True
        panel.mode.currentText = "Enforce"
        panel.snap.checked = False
        self.view.set_config("edit-grid", "0.1")
        self.view.set_config("edit-snap-to-objects", "false")
        gui.settle()
        panel.tick()
        self.canvas, = (w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.saved = self.folder / (self._testMethodName + ".gds")
        options = pya.SaveLayoutOptions()
        options.gds2_write_timestamps = False
        self.view.save_as(self.view.active_cellview_index, str(self.saved), options)
        self.view.clear_transactions()
        gui.settle()
        self.assertFalse(self.view.is_dirty())
        self.witness = Witness()
        self.witness.watch(self.top.layout())
        self.addCleanup(self.witness.detach)
        self.view.on_geometry_changed += self.witness.changed
        self.addCleanup(self.stop_observing)

    def stop_observing(self):
        self.view.on_geometry_changed -= self.witness.changed

    def state(self):
        manager = window.manager()
        return (verify.revision(self.top), self.view.is_dirty(), self.view.active_cellview().is_dirty(),
                self.ed.dirty, manager.has_undo(), manager.has_redo(), self.witness.counts())

    def start(self, start=(-12, 0), tool="move"):
        self.view.cancel()
        self.view.clear_object_selection()
        if tool == "move":
            self.mode("select")
            self.mouse(*start)
            self.assertEqual(self.view.selection_size(), 1)
        self.mode(tool)
        self.mouse(*start)
        self.assertIs(hooks.ed, self.ed)
        self.assertIsNotNone(hooks.move)

    def reject(self, target, rule="SHORT"):
        before, report = self.state(), panel.report
        self.mouse(*target, click=False)
        self.assertEqual(hooks.faults[0].rule, rule)
        self.ed.guard.vetoed = False
        self.mouse(*target)
        gui.settle()
        panel.tick()
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertFalse(self.view.is_transacting())
        self.assertIsNone(hooks.ed)
        self.assertFalse(hooks.markers)
        self.assertIn("Rejected", panel.status.text)
        self.assertEqual(self.state(), before)
        self.assertIs(panel.report, report)
        gui.record(veto=rule, mode=self.ed.mode, tool=self.view.mode_name(),
                   unchanged=before, status=panel.status.text)

    def accept(self, target):
        witness = self.witness
        starts, changes, checks = witness.counts()
        self.mouse(*target)
        panel.tick()
        self.assertEqual((witness.starts, witness.checks), (starts+1, checks+1))
        self.assertGreater(witness.changes, changes)
        self.assertFalse(self.ed.guard.vetoed, panel.status.text)
        self.assertTrue(self.view.is_dirty())

    def test_move_partial_retry(self):
        self.fixture()
        for mode in editor.MODES:
            panel.mode.currentText = mode
            for tool in ("move", "partial"):
                with self.subTest(mode=mode, tool=tool):
                    self.start((-9, 0) if tool == "partial" else (-12, 0), tool)
                    self.reject((10, 0))
        self.start()
        self.accept((-12, 7))
        self.assertEqual(self.ed.base.probe("M1", P(-12000, 7000)), {"A"})
        self.assertFalse(self.ed.base.probe("M1", P(-12000, 0)))

    def test_click_after_a_missing_motion(self):
        """A legal hover, then a short at a new coordinate with no intervening MouseMove."""
        self.fixture()
        for tool, start in (("move", (-12, 0)), ("partial", (-9, 0))):
            with self.subTest(tool=tool):
                self.start(start, tool)
                self.mouse(0, 0, click=False)
                self.assertFalse(hooks.faults, panel.status.text)
                before = self.state()
                self.ed.guard.vetoed = False
                self.mouse(10, 0, motion=False)
                self.assertTrue(self.ed.guard.vetoed, panel.status.text)
                self.assertIn("Short", panel.status.text)
                self.assertEqual(self.state(), before)
                self.view.cancel()

    def test_spacing_and_smart_snap(self):
        self.fixture()
        self.start()
        self.reject((4.7, 0), "M1.S1")
        for mode in ("Notify", "Post Edit"):
            panel.mode.currentText = mode
            self.start()
            self.accept((4.7, 0))
            self.assertIn("M1.S1", [f.rule for f in self.ed.issues])
            window.cm_undo()
            gui.settle()
            panel.tick()
        panel.mode.currentText = "Enforce"
        panel.snap.checked = True
        self.start()
        self.mouse(4.7, 0, click=False)
        self.assertIn("snapped", panel.status.text)
        self.assertNotIn("Δ ≥", panel.status.text)  # The snap avoided the violation.
        self.assertEqual(panel.notice.text, "")
        self.assertTrue(hooks.ghosts)
        self.accept((4.7, 0))
        self.assertFalse(hooks.ghosts)
        self.assertEqual(self.ed.base.probe("M1", P(7600, 0)), {"A"})
        self.assertFalse(self.ed.base.probe("M1", P(7601, 0)))

    def test_immediate_retry_before_dock_timer(self):
        self.fixture()
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        self.start()
        for point, rule in [((10, 0), "SHORT"), ((4.7, 0), "M1.S1")]:
            self.mouse(*point)
            self.assertTrue(panel.focus)
            self.assertIn("Rejected", panel.status.text)
            self.assertFalse(self.ed.rejected)
            self.assertFalse(hooks.markers)
            self.start()
            self.assertFalse(panel.focus)
            following = (4.7, 0) if rule == "SHORT" else (-12, 7)
            self.mouse(*following, click=False)
            panel.tick()
            self.assertEqual(panel.status.text, hooks.message)
            self.assertIn("M1.S1" if rule == "SHORT" else "pending commit", panel.status.text)
            self.assertEqual(bool(hooks.faults), rule == "SHORT")
        self.accept((-12, 7))

    def test_immediate_parent_fault_supersedes_pending_rejection(self):
        case = StockHierarchy("test_move")
        self.addCleanup(case.doCleanups)
        case.project = schematic.read(self.sources["hierarchy"])
        case.fixture()
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        case.parent.rejected = "earlier parent"
        case.ed.rejected = "earlier child"
        case.start()
        case.hover((110, 100), "SHORT")
        panel.tick()
        self.assertEqual(panel.status.text, hooks.message)
        case.parent.rejected = "superseded"
        case.mouse(110, 100)
        self.assertTrue(case.parent.guard.vetoed)
        self.assertTrue(panel.focus)
        self.assertIn("Rejected", panel.status.text)
        self.assertIn(case.root.name + "/x2", panel.status.text)
        self.assertNotIn("superseded", panel.status.text)
        self.assertFalse(case.ed.rejected or case.parent.rejected)
        self.assertEqual(case.state(), case.original)

    def test_no_veto_from_preview_alone(self):
        self.fixture()
        self.start()
        # Exaggerate the hover warning. The full final trial must disagree.
        fake = stock_move.Violation("SHORT", "stale", "M1", B(-1, -1, 1, 1))
        with patch.object(hooks.move, "_evaluate", return_value=[fake]):
            self.mouse(-12, 7, click=False)
            self.assertEqual(hooks.faults, [fake])
            self.accept((-12, 7))

    def test_late_guard_is_still_authoritative(self):
        self.fixture()
        self.start()
        before = self.witness.counts()
        with patch.object(hooks.move, "assess_final", side_effect=ValueError("No exact trial")) as check:
            self.mouse(10, 0)
            check.assert_called_once()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.witness.starts, before[0]+1)
        self.assertGreater(self.witness.changes, before[1])
        self.assertEqual(self.ed.base.probe("M1", P(-12000, 0)), {"A"})
        self.assertEqual(self.ed.base.probe("M1", P(12000, 0)), {"B"})

    def signoff(self, step):
        panel.run_verify(self.folder)
        end = time.monotonic() + 90
        while panel.job and time.monotonic() < end:
            gui.settle()
            time.sleep(.03)
        self.assertIsNotNone(panel.report, panel.status.text)
        run = Path(panel.report["directory"])
        audit.check(self.folder, "Move " + step, run, self.saved_revision,
                    sidecar=streams.sidecar(self.export))
        self.hashes.update(panel.report["input_sha256"])
        self.hashes.update(panel.report["report_sha256"])
        return run

    def pending_veto(self):
        # A real protected edit has committed. Its notification is pending
        # in the dock when the next Move is refused before any DB change.
        self.view.transaction("Pending A branch")
        editor.put(self.top, "A", {"M1": R(B(-900, 16000, 900, 20000))})
        self.view.commit()
        gui.settle()
        self.assertTrue(self.ed.dirty)
        self.start((33, 39.5))
        before = self.state()
        self.mouse(33, 44.9)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), before)
        self.assertIn("Rejected", panel.status.text)
        marker, = panel.focus
        self.assertEqual(marker.color & 0xffffff, ui.RED)
        return marker

    def end_move(self):
        """The refused shape is still on the pointer. Undo takes back only that."""
        before = verify.revision(self.top)
        window.cm_undo()
        gui.settle()
        self.assertEqual(verify.revision(self.top), before)

    def test_undo_after_refusal(self):
        """However the refused Move ends, Undo and Redo then belong to the edit before it."""
        self.fixture()
        old = verify.revision(self.top)
        self.start((-12, 8))
        self.mouse(-12, 7)
        new = verify.revision(self.top)
        self.assertNotEqual(new, old)
        for tool in ("move", "partial"):
            # A refused Partial has ended at the click. A refused Move is still on the pointer.
            for way in (self.end_move if tool == "move" else gui.settle, self.view.cancel,
                        lambda: self.mode("select"), lambda: self.mode("box")):
                panel.tick()
                self.start((-12, 0) if tool == "move" else (-9, 0), tool=tool)
                self.reject((10, 0))
                way()
                window.cm_undo()
                gui.settle()
                self.assertEqual(verify.revision(self.top), old)
                window.cm_redo()
                gui.settle()
                self.assertEqual(verify.revision(self.top), new)

    def test_pending_marker_never_replayed(self):
        self.fixture(linked=True)
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        first = self.pending_veto()
        saved = verify.revision(self.top)
        self.end_move()
        window.cm_undo()
        gui.settle()
        self.assertNotEqual(verify.revision(self.top), saved)
        window.cm_redo()
        gui.settle()
        self.assertEqual(verify.revision(self.top), saved)
        panel.tick()
        self.assertFalse(panel.focus)
        self.assertTrue(first._destroyed())
        area = self.view.box()
        for refreshed in (False, True):
            self.view.zoom_box(area)  # The probe below zooms to its pin.
            window.cm_undo()
            gui.settle()
            panel.tick()
            second = self.pending_veto()
            if refreshed:
                panel.tick()
                self.assertFalse(self.ed.dirty)
                self.assertIs(panel.focus[0], second)
            else:
                # The timer is stopped. A probe cannot replace the veto marker
                # when the preceding branch edit no longer matches the display.
                with patch.object(self.ed, "pending_focus", None):
                    with self.assertRaisesRegex(ValueError, "Refresh or repair the layout before probing"):
                        panel.show_instance("M2.BG")
                self.assertTrue(self.ed.dirty)
                self.assertIs(panel.focus[0], second)
            # A matching pending edit is extracted before the probe replaces it.
            panel.show_instance("M2.BG")
            self.assertFalse(self.ed.dirty)
            self.assertTrue(second._destroyed())
            self.assertTrue(panel.focus)
            probe = panel.focus[0]
            panel.tick()
            self.assertIs(panel.focus[0], probe)
            self.assertIn("Probe", panel.status.text)

    def test_later_unprotected_edit_before_tick(self):
        self.fixture(linked=True)
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        marker = self.pending_veto()
        old = self.ed.base
        panel.protected.checked = False
        self.view.transaction("Unprotected change")
        editor.put(self.top, "A", {"M1": R(B(-900, 20000, 900, 22000))})
        self.view.commit()
        gui.settle()
        self.assertIs(self.ed.base, old)
        panel.tick()
        self.assertFalse(panel.focus)
        self.assertTrue(marker._destroyed())
        self.assertEqual(self.ed.base.probe("M1", P(0, 21500)), {"A"})
        panel.protected.checked = True

    def test_linked_save_signoff_and_redo(self):
        self.fixture(linked=True)
        self.saved_revision = hashlib.sha256(verify.snapshot.ordered(self.saved.read_bytes())).hexdigest()
        self.export = self.folder / "export.gds"
        panel.save(str(self.export))
        self.hashes = {str(f): verify.digest(f) for f in (self.saved, self.export, streams.sidecar(self.export))}
        first = self.signoff("before")
        self.start((33, 39.5))
        self.reject((33, 44.9))
        self.assertFalse(self.view.is_dirty())
        self.assertEqual(verify.revision(self.top), self.saved_revision)
        # Also compare native serialization before any verification ordering.
        raw = self.folder / "after-rejection.gds"
        options = pya.SaveLayoutOptions()
        options.gds2_write_timestamps = False
        self.top.write(str(raw), options)
        self.assertEqual(raw.read_bytes(), self.saved.read_bytes())
        panel.show_findings()
        self.assertIs(panel.findings.report, panel.report)
        # Keep this private report byte-identical but change its timestamp
        # between hover and click. A veto must never republish stale results.
        self.start((33, 39.5))
        self.mouse(33, 44.9, click=False)
        self.assertEqual(hooks.faults[0].rule, "SHORT")
        report = panel.report["drc_report"]
        stat = os.stat(report)
        os.utime(report, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1000000000))
        panel.tick()
        self.assertIsNone(panel.report)
        self.assertIsNone(panel.findings.report)
        self.reject((33, 44.9))
        self.assertNotEqual(first, self.signoff("after"))

        panel.show_findings()
        panel.timer.stop()
        self.addCleanup(panel.timer.start)
        marker = self.pending_veto()
        self.assertIsNotNone(panel.report)
        panel.tick()
        self.assertFalse(self.ed.dirty)
        self.assertIsNone(panel.report)
        self.assertIsNone(panel.findings.report)
        self.assertFalse(panel.findings.dialog.isVisible())
        self.assertIs(panel.focus[0], marker)
        self.assertIn("Rejected", panel.status.text)
        self.end_move()
        window.cm_undo()
        gui.settle()
        panel.tick()
        self.assertFalse(panel.focus)
        self.assertTrue(marker._destroyed())
        panel.timer.start()

        # A genuine change invalidates both the report and the saved state.
        self.view.cancel()
        draw.wire(self.ed, "GND", "M2", [P(33000, 55700), P(33000, 66000)], 3000)
        self.view.zoom_box(pya.DBox(22, 34, 44, 50))
        gui.settle()
        panel.tick()
        self.assertIsNone(panel.report)
        self.assertTrue(self.view.is_dirty())
        branch = verify.revision(self.top)
        self.start((33, 39.5))
        self.reject((33, 44.9))
        self.end_move()
        window.cm_undo()
        gui.settle()
        panel.tick()
        self.assertTrue(window.manager().has_redo())
        self.assertFalse(self.ed.base.probe("M2", P(33000, 64000)))
        self.start((33, 39.5))
        self.reject((33, 44.9))
        self.end_move()
        window.cm_redo()
        gui.settle()
        panel.tick()
        self.assertEqual(self.ed.base.probe("M2", P(33000, 64000)), {"GND"})
        self.assertEqual(verify.revision(self.top), branch)
        for path, digest in self.hashes.items():
            self.assertEqual(verify.digest(path), digest)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(MoveVeto)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Move preflight failed")
