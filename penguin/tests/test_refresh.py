# SPDX-License-Identifier: GPL-3.0-or-later
"""The dock may reuse one native check only while every physical input agrees."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import draw

B, P, R, T = pya.Box, pya.Point, pya.Region, pya.Trans
dock = ui.panel
window = pya.MainWindow.instance()


class Refresh(unittest.TestCase):
    def setUp(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(self.close)
        self.view = window.current_view()
        self.layout = cv.layout()
        self.top = self.layout.create_cell("BANK")
        self.child = self.layout.create_cell("CHILD")
        self.inst = self.top.insert(pya.CellInstArray(self.child.cell_index(), T(0, 30000)))
        cv.cell = self.top
        self.m1 = self.top.shapes(self.layout.layer(*editor.LAYERS["M1"]))
        for x, net in ((0, "A"), (10000, "Y")):
            editor.put(self.top, net, {"M1": R(B(x, 0, x+2000, 2000))})
        self.ed = dock.add_editor(self.view, self.top)
        dock.tick()

    def close(self):
        window.close_current_view()
        dock.tick()

    def stock(self, right=6000, *, rejected=False):
        self.view.transaction("Manual extension")
        self.m1.insert(B(2000, 0, right, 2000))
        self.view.commit()
        self.assertEqual(bool(self.ed.rejected), rejected, self.ed.rejected)
        self.assertTrue(self.ed.dirty)

    def tick(self, *, reuse, checked=False):
        """checked: Undo or Redo has just extracted this state for its own check."""
        previous = self.ed.base
        with patch.object(editor, "snapshot", wraps=editor.snapshot) as extract:
            dock.tick()
            self.assertEqual(extract.call_count, 0 if reuse or checked else 1)
        self.assertEqual(self.ed.base is previous, reuse)
        self.assertIsNone(dock.report)
        self.assertIn("pending", dock.results.text)
        self.assertFalse(self.ed.dirty)
        self.assertEqual(self.ed.issues, editor.snapshot(self.top, self.ed.project).report(True))

    def test_legal_and_rejected_callbacks_still_check_once(self):
        for rejected in (True, False):
            with patch.object(editor, "snapshot", wraps=editor.snapshot) as extract:
                self.stock(10000 if rejected else 6000, rejected=rejected)
                self.assertEqual(extract.call_count, 1)
            dock.report = {"drc_count": 0, "lvs_match": True, "port_error": ""}  # Old.
            self.tick(reuse=True)
            self.assertEqual(self.ed.base.probe("M1", P(5000, 1000)), set() if rejected else {"A"})
            if rejected:
                self.assertIn("Short", dock.status.text)
        # The ticket has been consumed. Setting dirty again cannot reuse it.
        self.ed.dirty = True
        self.tick(reuse=False)

    def test_manual_refresh_is_unconditional(self):
        self.stock()
        previous = self.ed.base
        dock.refresh()
        self.assertIsNot(previous, self.ed.base)

    def test_unprotected_edit_after_validation(self):
        self.stock()
        self.ed.protect = False
        self.stock(10000)
        self.tick(reuse=False)
        self.assertIn("SHORT", {v.rule for v in self.ed.issues})

    def test_undo_before_tick_redo_after_tick(self):
        self.stock()
        window.cm_undo()
        self.tick(reuse=False, checked=True)
        self.assertFalse(self.ed.base.has_conductor("M1", P(5000, 1000)))
        window.cm_redo()
        self.tick(reuse=False, checked=True)
        self.assertEqual(self.ed.base.probe("M1", P(5000, 1000)), {"A"})

    def test_new_mask_despite_coalesced_notification(self):
        self.stock()
        # Simulate an invalidation coalesced with the first geometry change.
        self.view.on_geometry_changed -= self.ed.invalidate
        try:
            self.top.shapes(self.layout.layer(*editor.LAYERS["PTECT"])).insert(B(0, 0, 2000, 2000))
            self.tick(reuse=False)
            self.assertIn("ERR00", {v.rule for v in self.ed.issues})
        finally:
            self.view.on_geometry_changed += self.ed.invalidate

    def test_property_only_change_after_rollback(self):
        self.stock(10000, rejected=True)
        self.view.on_geometry_changed -= self.ed.invalidate
        try:
            next(s for s in self.m1.each() if editor.tag(s, editor.NET) == "A").set_property(
                editor.NET, editor.PREFIX + "Z")
            self.tick(reuse=False)
            self.assertEqual(self.ed.base.probe("M1", P(1000, 1000)), {"Z"})
        finally:
            self.view.on_geometry_changed += self.ed.invalidate

    def test_instance_properties_and_mode(self):
        self.stock()
        self.inst.set_property(125, "changed")
        self.tick(reuse=False)
        self.stock(7500)
        self.ed.mode = "Notify"
        self.tick(reuse=False)

    def test_notify_reuses_geometry_and_reports_relaxed_drc(self):
        self.ed.mode = "Notify"
        self.stock(9100)
        self.tick(reuse=True)
        self.assertIn("M1.S1", {v.rule for v in self.ed.issues})

    def test_later_guard_veto(self):
        class Veto(pya.EditorCheck):
            def validate(self, description):
                return False

        veto = Veto()
        veto.watch(self.layout)
        try:
            self.stock()
        finally:
            veto.detach()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertFalse(self.ed.base.has_conductor("M1", P(5000, 1000)))
        self.tick(reuse=False)

    def test_later_guard_changes_layout(self):
        class Append(pya.EditorCheck):
            def validate(check, description):
                editor.put(self.top, "Y", {"M1": R(B(12000, 0, 16000, 2000))})
                return True

        extra = Append()
        extra.watch(self.layout)
        try:
            self.stock()
        finally:
            extra.detach()
        self.assertEqual(self.ed.base.probe("M1", P(15000, 1000)), {"Y"})
        self.tick(reuse=True)
        self.assertEqual(self.ed.base.probe("M1", P(15000, 1000)), {"Y"})

    def internal_callback(self, tool):
        layer = "M2" if tool == "Via" else "M1"
        points = {"Box": [P(-6000, 0), P(1000, 2000)],
                  "Route": [P(1000, 1000), P(-6000, 1000)],
                  "Via": [P(1000, 1000)]}[tool]

        def edit():
            if tool == "Via":
                draw.via(self.ed, "A", layer, points[0])
            elif tool == "Box":
                draw.box(self.ed, "A", layer, *points)
            else:
                draw.wire(self.ed, "A", layer, points, 2000)

        edit()
        self.assertFalse(self.ed.base.probe("M1", P(6000, 1000)))
        window.cm_undo()
        redo = window.manager().transaction_for_redo()
        self.assertTrue(redo)
        seen = []

        class Append(pya.EditorCheck):
            def validate(check, description):
                seen.append(description)
                if len(seen) == 1:
                    self.m1.insert(B(1000, 0, 11000, 2000))
                else:
                    self.m1.insert(B(12000, 0, 16000, 2000))
                return True

        extra = Append()
        extra.watch(self.layout)
        self.addCleanup(extra.detach)
        with self.assertRaisesRegex(ValueError, "Short"):
            edit()
        self.assertFalse(self.view.is_transacting() or self.ed.internal)
        self.assertEqual(window.manager().transaction_for_redo(), redo)
        self.assertFalse(editor.snapshot(self.top, None).probe("M1", P(6000, 1000)))
        window.cm_redo()
        window.cm_undo()
        edit()
        self.assertEqual(seen, ["Penguin draw A"] * 2)
        self.assertEqual(self.ed.base.probe("M1", P(15000, 1000)), {"Y"})
        window.cm_undo()
        self.assertFalse(editor.snapshot(self.top, None).probe("M1", P(15000, 1000)))

    def test_internal_box_callback(self):
        self.internal_callback("Box")

    def test_internal_route_callback(self):
        self.internal_callback("Route")

    def test_internal_via_callback(self):
        self.internal_callback("Via")

    def test_shared_layout_edited_via_another_view(self):
        self.stock()
        window.clone_current_view()
        try:
            dock.tick()
            other = window.current_view().active_cellview()
            self.assertEqual(other.layout(), self.layout)
            self.assertIsNone(dock.ed)
            editor.put(other.cell, "Y", {"M1": R(B(12000, 0, 16000, 2000))})
        finally:
            # Returning to the editor's view rebinds it without the timer.
            previous = self.ed.base
            with patch.object(editor, "snapshot", wraps=editor.snapshot) as extract:
                window.close_current_view()
                self.assertEqual(extract.call_count, 1)
        self.assertIsNot(self.ed.base, previous)
        self.tick(reuse=True)
        self.assertIs(dock.ed, self.ed)
        self.assertEqual(self.ed.base.probe("M1", P(15000, 1000)), {"Y"})

    def test_linked_binding_and_revision_switch(self):
        root = Path(os.environ["PDK_ROOT"]) / editor.PROCESS.name
        project = schematic.read(root / editor.PROCESS.demo_schematic)
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(self.close)
        self.top = cv.layout().create_cell(project["cell"])
        cv.cell = self.top
        schematic.apply(self.top, project)
        self.view = window.current_view()
        self.ed = dock.add_editor(self.view, self.top, project)
        self.view.transaction("Additional assigned wire")
        editor.put(self.top, "Y", {"M1": R(B(100000, 0, 102000, 2000))})
        self.view.commit()
        self.assertFalse(self.ed.rejected)
        self.tick(reuse=True)
        self.view.transaction("Extend the wire")
        editor.put(self.top, "Y", {"M1": R(B(102000, 0, 104000, 2000))})
        self.view.commit()
        self.assertFalse(self.ed.rejected)
        self.ed.projects["new"] = dict(project)
        self.top.set_property(editor.REVISION, "new")
        self.tick(reuse=False)
        self.assertEqual(self.ed.revision, "new")


suite = unittest.defaultTestLoader.loadTestsFromTestCase(Refresh)
if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
    raise RuntimeError("Display refresh tests failed")
