# SPDX-License-Identifier: GPL-3.0-or-later
"""Offscreen preflight of the final clipboard destination before insertion."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import pya
from penguin import editor, paste_ghost, schematic, stock_draw, streams, ui, verify, wording

sys.path.insert(0, str(Path(__file__).resolve().parent))
import draw
from real_keys import press
from test_move_veto import MoveVeto, Witness, gui, hooks, window, B, P, examples, StockHierarchy
from test_selection_preflight import Selection

panel = ui.panel


class Paste(unittest.TestCase):
    fixture, state, stop_observing = MoveVeto.fixture, MoveVeto.state, MoveVeto.stop_observing
    mouse, mode, command = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.command
    select_left, key = gui.StockGui.select_left, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        cls.addClassCleanup(setattr, wording, "language", wording.language)
        wording.language = "en_US"
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="paste-", dir=os.environ["PENGUIN_RESULTS"]))
        cls.sources = examples.make(cls.folder)
        gui.StockGui.setUpClass()
        panel.timer.stop()
        cls.addClassCleanup(panel.timer.start, 160)

    def test_label_ownership(self):
        self.labels(True)

    def test_free_labels(self):
        self.labels(False)

    def labels(self, linked):
        self.fixture(linked=linked)
        app = pya.Application.instance()
        self.addCleanup(app.set_config, "edit-text-string", app.get_config("edit-text-string"))
        layout = self.top.layout()
        point = P(-30000, 0)
        label = layout.layer(*editor.LABELS["M1"])
        self.top.shapes(layout.layer(*editor.LAYERS["M1"])).insert(B(point, point).enlarged(3000))
        self.view.add_missing_layers()
        self.view.zoom_box(pya.DBox(-42, -10, -18, 10))
        self.view.set_config("text-visible", "true")
        gui.settle()
        layer = self.view.begin_layers()
        while not layer.at_end():
            node = layer.current()
            if (node.source_layer, node.source_datatype) == editor.LABELS["M1"]:
                break
            layer.next()
        self.assertFalse(layer.at_end())

        def place(tool, name, source=None):
            self.mode("select")
            if tool == "Text":
                self.view.current_layer = layer
                self.mode("text")
                app.set_config("edit-text-string", name)
                gui.settle()
                self.assertEqual(self.view.get_config("edit-text-string"), name)
                self.mouse(-30, 0)
                self.view.cancel()
            elif tool == "Paste":
                shape = source
                if shape is None:
                    shape = self.top.shapes(label).insert(pya.Text(name, pya.Trans(-30000, 0)))
                path = pya.ObjectInstPath()
                path.cv_index, path.top = self.view.active_cellview_index, self.top.cell_index()
                path.layer, path.shape = label, shape
                self.view.object_selection = [path]
                self.command("cm_copy")
                self.view.clear_object_selection()
                if source is None:
                    shape.delete()
                gui.settle()
                self.ed.refresh()
                before = self.state()
                self.command("cm_paste")
                if linked and name == "VDDD":
                    self.assertEqual(self.state(), before)
            else:
                draw.bind(self.ed, "M1", point, name)
            gui.settle()

        def ownership(expected):
            self.ed.refresh()
            self.assertEqual(self.ed.base.probe("M1", point), expected, self.ed.rejected)
            self.assertEqual(editor.snapshot(self.top, self.ed.project).probe("M1", point), expected)

        def reopen(expected):
            path = self.folder / ("linked.gds" if linked else "free.gds")
            streams.export(self.ed, path)
            restored = pya.Layout()
            restored.read(str(path))
            top = restored.top_cell()
            project = schematic.load(streams.sidecar(path), top) if linked else None
            restored_state = editor.snapshot(top, project)
            self.assertEqual(restored_state.probe("M1", point), expected)
            return restored_state

        ownership(set())
        self.view.clear_transactions()
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.assertEqual(self.ed.mode, mode)
            for tool in ("Text", "Paste", "Bind"):
                self.view.clear_object_selection()
                if linked and tool != "Bind":  # Only older versions wrote marked labels.
                    before = verify.revision(self.top)
                    place(tool, "VDDD")
                    panel.tick()
                    self.assertIn("VDDD is not a schematic net", panel.status.text)
                    self.assertEqual(verify.revision(self.top), before)
                    self.assertEqual(self.view.selection_size(), 0)
                    self.assertFalse(window.manager().has_undo())
                    ownership(set())
                    reopen(set())
                name = "A" if linked else "VDDD"
                place(tool, name)
                ownership({name})
                self.command("cm_undo")
                ownership(set())
                self.command("cm_redo")
                ownership({name})
                reopen({name})
                self.command("cm_undo")
                ownership(set())
                self.view.clear_transactions()

        if linked:
            self.view.transaction("Annotation")
            note = layout.layer(200, 0)
            self.top.shapes(note).insert(pya.Text("VDDD", pya.Trans(-30000, 0)))
            self.view.commit()
            self.assertEqual(self.top.shapes(note).size(), 1)
            ownership(set())

            # Simulate a file created by an earlier version without the guard.
            stale = self.top.shapes(label).insert(pya.Text("VDDD", pya.Trans(-30000, 0)))
            restored = reopen(set())
            self.assertTrue(any(v.rule == "UNKNOWN" and v.nets == ("VDDD",)
                                for v in restored.report()))
            # Copy the existing label itself. Adding another identical
            # violation must not consume the same baseline allowance twice.
            ownership(set())
            self.view.clear_transactions()
            for mode in editor.MODES:
                panel.mode.currentText = mode
                for tool in ("Text", "Paste"):
                    before = verify.revision(self.top)
                    place(tool, "VDDD", stale)
                    panel.tick()
                    self.assertIn("VDDD is not a schematic net", panel.status.text)
                    self.assertEqual(verify.revision(self.top), before)
                    self.assertEqual(self.view.selection_size(), 0)
                    self.assertFalse(window.manager().has_undo())
                    self.assertFalse(window.manager().has_redo())
                    ownership(set())
                    self.assertEqual(len(self.ed.base.unknown_labels), 1)

            # An unchanged diagnostic permits unrelated edits, and cleaning up
            # an older file with two identical labels is reversible.
            self.view.transaction("Annotate with stale label")
            self.top.shapes(note).insert(pya.Text("note", pya.Trans()))
            self.view.commit()
            self.assertEqual(self.top.shapes(note).size(), 2)
            self.view.clear_transactions()
            duplicate = self.top.shapes(label).insert(stale)
            ownership(set())
            self.assertEqual(len(self.ed.base.unknown_labels), 2)
            self.view.transaction("Remove duplicate")
            duplicate.delete()
            self.view.commit()
            for command, count in ((None, 1), ("cm_undo", 2), ("cm_redo", 1)):
                if command:
                    self.command(command)
                ownership(set())
                self.assertEqual(len(self.ed.base.unknown_labels), count)
            self.view.transaction("Remove last stale label")
            stale.delete()
            self.view.commit()
            ownership(set())
            self.assertFalse(self.ed.base.unknown_labels)
            draw.bind(self.ed, "M1", point, "A")
            ownership({"A"})

    def test_batch(self):
        self.fixture()
        layout = self.top.layout()
        m1, via, m2 = (layout.layer(*editor.LAYERS[key]) for key in ("M1", "V1", "M2"))
        gui.settle()
        trial = editor._trial_layout(self.top)
        cell = trial.cell(self.top.cell_index())
        pad = B(-1700, -1700, 1700, 1700)
        upper = cell.shapes(m2).insert(pad)
        cut = cell.shapes(via).insert(B(-700, -700, 700, 700))
        lower = cell.shapes(m1).insert(pad)
        lower.set_property(editor.NET, editor.PREFIX + "A")
        lower.set_property(73, "trace")
        other = cell.shapes(m1).insert(pad)
        other.set_property(editor.NET, editor.PREFIX + "B")
        cv = self.view.active_cellview()
        self.assertTrue(hooks.can_defer_paste(cv))
        before = self.state()
        layers = [m2, via, m1, m2]
        shapes = [upper, cut, lower, upper]
        # In isolation the first layer has no owner. The last layers
        # supply its net and the missing enclosure.
        self.assertEqual(stock_draw.assess_paste(self.ed, layers, shapes), (None, False))
        self.assertFalse(hooks.veto_paste(cv, layers, shapes))
        self.assertTrue(hooks.veto_paste(cv, layers + [m1], shapes + [other]), panel.status.text)
        self.assertIn("Short", panel.status.text)
        self.assertTrue(panel.focus)
        self.assertFalse(hooks.veto_paste(cv, [m1], [lower, other]))
        self.assertFalse(hooks.veto_paste(cv, [m1, 99999], [lower, other]))
        self.assertEqual(before, self.state())
        self.assertIsNone(hooks.ed)
        self.ed.revision = "unsynchronized"
        self.assertFalse(hooks.can_defer_paste(cv))
        self.assertFalse(hooks.veto_paste(cv, [m1, m1], [lower, other]))
        self.assertEqual(self.ed.revision, "unsynchronized")
        self.ed.revision = self.top.property(editor.REVISION)
        panel.protected.checked = False
        self.assertFalse(hooks.can_defer_paste(cv))
        self.assertFalse(hooks.veto_paste(cv, [m1, m1], [lower, other]))
        panel.protected.checked = True
        self.assertEqual(before, self.state())

    def test_text_and_metal(self):
        self.fixture()
        layout = self.top.layout()
        label = layout.layer(*editor.LABELS["M1"])
        m1 = layout.find_layer(*editor.LAYERS["M1"])
        trial = editor._trial_layout(self.top)
        cell = trial.cell(self.top.cell_index())
        text = cell.shapes(label).insert(pya.Text("Y", pya.Trans(1, True, 0, 0)))
        text.set_property(72, "net marker")
        pad = cell.shapes(m1).insert(B(-2000, -2000, 2000, 2000))
        gui.settle()
        before = self.state()
        cv = self.view.active_cellview()
        self.assertEqual(stock_draw.assess_paste(self.ed, [m1, label], [pad, text]), (None, False))
        self.assertEqual(stock_draw.assess_paste(self.ed, [label, m1], [text, pad]), (None, False))
        self.assertFalse(hooks.veto_paste(cv, [m1], [pad]))
        text.transform(pya.Trans(12000, 0))
        self.assertTrue(hooks.veto_paste(cv, [label], [text]))
        self.rejected(before)

    def test_port_batch(self):
        self.fixture(linked=True)
        layout = self.top.layout()
        label, m1 = layout.find_layer(*schematic._PIN), layout.find_layer(*schematic._M1)
        uid, text = next(iter(schematic._ports(self.top, self.ed.project).items()))
        pad = next(s for s in self.top.shapes(m1).each() if s.property(schematic._ID) == uid)
        before = self.state()
        cv = self.view.active_cellview()
        for indices, shapes in [([label, m1], [text, pad]), ([m1, label], [pad, text])]:
            self.assertTrue(hooks.veto_paste(cv, indices, shapes))
            self.rejected(before, "duplicated port")

        paths = []
        for index, shape in ((label, text), (m1, pad)):
            path = pya.ObjectInstPath()
            path.cv_index, path.top = self.view.active_cellview_index, self.top.cell_index()
            path.layer, path.shape = index, shape
            paths.append(path)
        self.view.object_selection = paths
        self.assertEqual(self.view.selection_size(), 2)
        self.command("cm_duplicate")
        self.rejected(before, "duplicated port")
        self.assertEqual(sorted(self.view.object_selection), sorted(paths))

    def test_annotation_batch(self):
        self.fixture(linked=True)
        layout = self.top.layout()
        m1 = layout.find_layer(*schematic._M1)
        note = layout.layer(997, 0)
        pad = next(s for s in self.top.shapes(m1).each() if s.property(schematic._ID))
        wire = next(s for s in self.top.shapes(m1).each() if editor.tag(s, editor.NET))
        box = self.top.shapes(note).insert(pad.bbox())
        box.set_property(73, "annotation")
        self.view.add_missing_layers()
        gui.settle()
        panel.tick()
        self.view.save_as(self.view.active_cellview_index, str(self.saved), pya.SaveLayoutOptions())
        self.view.clear_transactions()
        gui.settle()
        before = self.state()
        self.assertFalse(self.view.is_dirty())

        def select(metal):
            paths = []
            for index, shape in ((note, box), (m1, metal)):
                path = pya.ObjectInstPath()
                path.cv_index, path.top = self.view.active_cellview_index, self.top.cell_index()
                path.layer, path.shape = index, shape
                paths.append(path)
            self.view.object_selection = paths
            self.assertEqual(sorted(self.view.object_selection), sorted(paths))
            return sorted(paths)

        # A rejected Duplicate must also preserve the prior real clipboard.
        select(wire)
        self.command("cm_copy")
        selected = select(pad)
        self.command("cm_duplicate")
        self.rejected(before, "duplicated port")
        self.assertEqual(sorted(self.view.object_selection), selected)
        self.command("cm_paste")
        self.assertFalse(self.ed.guard.vetoed)
        self.assertEqual(self.witness.starts, 1)
        self.assertEqual(sorted(obj.layer for obj in self.view.object_selection), sorted([note, m1]))
        self.assertEqual([s.property(73) for s in self.top.shapes(note).each()], ["annotation"] * 2)
        self.command("cm_undo")
        self.assertEqual(self.top.shapes(note).size(), 1)

    def test_parent(self):
        case = StockHierarchy("test_move")
        self.addCleanup(case.doCleanups)
        case.project = schematic.read(self.sources["hierarchy"])
        case.fixture()
        index = case.cell.layout().find_layer(*editor.LAYERS["M1"])
        trial = editor._trial_layout(case.cell)
        shape = trial.cell(case.cell.cell_index()).shapes(index).insert(case.hit)
        shape.set_property(editor.NET, editor.PREFIX + "A")
        cv = case.view.active_cellview()
        self.assertTrue(hooks.can_defer_paste(cv))
        self.assertTrue(hooks.veto_paste(cv, [index], [shape]), panel.status.text)
        self.assertTrue(case.parent.guard.vetoed)
        self.assertIn(case.root.name + "/x2", panel.status.text)
        self.assertEqual(verify.revision(case.root), case.before)
        case.parent.protect = False
        self.assertFalse(hooks.can_defer_paste(cv))
        self.assertFalse(hooks.veto_paste(cv, [index], [shape]))

    def occupied_origin(self):
        self.select_left()
        self.command("cm_cut")
        self.mode("move")
        self.mouse(12, 0)
        self.mouse(-12, 0)
        self.mode("select")
        self.assertEqual(self.ed.base.probe("M1", P(-12000, 0)), {"B"})

    def rejected(self, before, reason="Short"):
        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
        self.assertIn("Rejected", panel.status.text)
        self.assertIn(reason, panel.status.text)
        self.assertTrue(panel.focus)
        self.assertFalse(self.view.is_transacting() or self.ed.rejected)
        self.assertIsNone(hooks.ed)
        self.assertEqual(self.state(), before)
        gui.record(unchanged=before, mode=self.ed.mode, status=panel.status.text)

    def test_plain(self):
        self.fixture()
        self.occupied_origin()
        for mode in editor.MODES:
            panel.mode.currentText = mode
            before = self.state()
            self.command("cm_paste")
            self.rejected(before)
        self.command("cm_undo")
        self.command("cm_paste")
        self.assertEqual(self.ed.base.probe("M1", P(-12000, 0)), {"A"})
        self.assertFalse(self.ed.guard.vetoed)

    def interactive(self, duplicate):
        self.fixture()
        cmd = "cm_duplicate_interactive" if duplicate else "cm_paste_interactive"
        for target in (12, 0):
            self.view.cancel()
            self.view.clear_object_selection()
            self.select_left()
            if not duplicate:
                self.command("cm_copy")
                self.mouse(-12, 0, click=False)
            before = self.state()
            selected = sorted(self.view.object_selection)
            self.command(cmd)
            self.mouse(target, 0, click=False)
            self.assertEqual(self.state(), before)
            self.assertFalse(self.view.is_transacting())
            self.ed.guard.vetoed = False
            self.mouse(target, 0)
            if target:
                self.rejected(before)
                self.assertEqual(sorted(self.view.object_selection), selected)
        self.assertFalse(self.ed.guard.vetoed)
        self.assertNotIn("Rejected", panel.status.text)
        self.assertEqual(self.ed.base.probe("M1", P()), {"A"})
        self.assertEqual((self.witness.starts, self.witness.checks), (1, 1))
        after = verify.revision(self.top)
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), before[0])
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), after)

    def test_paste_interactive(self):
        self.interactive(False)

    def test_duplicate_interactive(self):
        self.interactive(True)

    def test_retry_without_marker(self):
        self.fixture(linked=True)
        self.mouse(33, 39.5)
        cv = self.view.active_cellview()
        pid = pya.Layout.properties_id({schematic._ID: schematic._PREFIX + "other"})
        for newer in ("", "Verification files changed · run DRC + LVS again"):
            self.assertTrue(hooks.veto_paste_bindings(cv, [-1], [pid]))
            self.assertIn("not in the schematic", panel.status.text)
            self.assertFalse(panel.focus)
            if newer:
                panel.say(newer, True)
            self.command("cm_duplicate")
            self.assertFalse(self.ed.guard.vetoed)
            self.assertNotIn("Rejected", panel.status.text)
            if newer:
                self.assertEqual(panel.status.text, newer)

    def test_duplicate(self):
        self.fixture(linked=True)
        self.view.zoom_box(pya.DBox(-20, -12, 20, 12))
        self.mouse(-1.2, -1.2)
        self.assertEqual(self.view.selection_size(), 1)
        before = self.state()
        self.command("cm_duplicate")
        self.rejected(before, "port")

    def test_legal_duplicate(self):
        self.fixture()
        self.select_left()
        self.command("cm_duplicate")
        self.assertFalse(self.ed.guard.vetoed)
        m1 = self.top.layout().find_layer(*editor.LAYERS["M1"])
        copies = [s for s in self.top.shapes(m1).each() if s.bbox().contains(P(-12000, 0))]
        self.assertEqual([editor.tag(s, editor.NET) for s in copies], ["A", "A"])
        self.assertEqual((self.witness.starts, self.witness.checks), (1, 1))
        self.command("cm_undo")
        self.assertEqual(self.top.shapes(m1).size(), 3)

    def test_cancel_and_retry(self):
        self.fixture()
        self.occupied_origin()
        for cancel in (True, False):
            self.mouse(-12, 0, click=False)
            before = self.state()
            self.command("cm_paste_interactive")
            self.mouse(0, 6, click=False)
            self.assertEqual(self.state(), before)
            if cancel:
                self.key(gui.qt.Key_Escape)
                self.assertEqual(self.state(), before)
            else:
                self.mouse(0, 6)
        self.assertEqual(self.ed.base.probe("M1", P(0, 6000)), {"A"})
        self.assertEqual(self.ed.base.probe("M1", P(-12000, 0)), {"B"})

    def interrupted(self, interrupt, reason, restore=None, *, click=True):
        """Change the protected destination while a legal ghost is live, then click.

        Without click, KLayout itself cancels the ghost during interrupt().
        The selection returns only once restore() shows its view again.
        """
        self.fixture()
        self.select_left()
        self.command("cm_copy")
        # Copy clears the selection. Select again so there is one to restore.
        self.select_left()
        selected = sorted(self.view.object_selection)
        self.assertEqual(len(selected), 1)
        before = self.state()
        self.command("cm_paste_interactive")
        self.mouse(0, 6, click=False)
        self.assertIn("Paste · pending commit", panel.status.text)
        self.assertEqual(self.state(), before)
        interrupt()
        self.assertEqual(self.state(), before)
        try:
            if click:
                self.mouse(0, 6)
            status = panel.status.text
            gui.record(case=self._testMethodName, status=status)
            self.assertIn("Paste cancelled · " + reason, status)
            self.assertIn("nothing was placed", status)
            self.assertEqual(panel.status.styleSheet, "background: #8b271e; color: white;")
            self.assertEqual(self.state(), before)
            self.assertFalse(self.view.is_transacting() or self.ed.guard.vetoed or self.ed.rejected)
            if click:
                self.assertEqual(sorted(self.view.object_selection), selected)
            else:
                self.assertFalse(self.view.has_selection())
            self.assertFalse(self.ed.base.probe("M1", P(0, 6000)))
        finally:
            if restore:
                restore()
        gui.settle()
        panel.tick()
        # The cancellation leaves no live paste that could report again.
        self.assertFalse(hooks._paste_live)
        self.assertEqual(self.state(), before)
        self.assertEqual(sorted(self.view.object_selection), selected)

        # One legal retry commits once and has a single Undo step.
        self.mouse(-12, 0, click=False)
        self.command("cm_paste_interactive")
        self.mouse(0, 6, click=False)
        self.mouse(0, 6)
        self.assertNotIn("cancelled", panel.status.text)
        self.assertFalse(self.view.is_transacting() or self.ed.guard.vetoed)
        self.assertEqual(self.ed.base.probe("M1", P(0, 6000)), {"A"})
        self.assertEqual((self.witness.starts, self.witness.checks), (1, 1))
        after = verify.revision(self.top)
        self.assertNotEqual(after, before[0])
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), before[0])
        self.assertFalse(window.manager().has_undo())
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), after)

    def test_paste_protection_off_at_click(self):
        def off():
            panel.protected.checked = False
            self.assertFalse(self.ed.protect)

        def on():
            panel.protected.checked = True
            self.assertTrue(self.ed.protect)

        self.interrupted(off, "Protect edits was turned off", on)

    def test_paste_view_switched_at_click(self):
        views = []

        def switch():
            other = window.create_layout("TR-1um", 1)
            other.cell = other.layout().create_cell("OTHER")
            views.append(window.current_view())
            gui.settle()
            self.assertNotEqual(window.current_view(), self.view)

        def back():
            window.current_view_index = window.index_of(views[0])
            window.close_current_view()
            gui.settle()
            self.assertEqual(window.current_view(), self.view)

        # KLayout cancels the ghost on the tab switch. It cannot commit later.
        self.interrupted(switch, "the view changed", back, click=False)

    def test_paste_stale_schematic_at_click(self):
        # Synthetic: the layout revision no longer matches the revision this
        # editor synchronized, as after an external schematic update.
        synchronized = []

        def stale():
            synchronized.append(self.ed.revision)
            self.ed.revision = "unsynchronized"

        def sync():
            self.assertEqual(self.ed.revision, "unsynchronized")
            self.ed.revision = synchronized[0]

        self.interrupted(stale, "the layout or schematic changed", sync)

    def test_paste_attached_view_switched(self):
        # The dock follows an attached tab on its next tick, and its routine
        # prompt must not replace the reason.
        cv = window.create_layout("TR-1um", 1)
        cv.cell = cv.layout().create_cell("OTHER")
        other = panel.add_editor(window.current_view(), cv.cell).view
        gui.settle()

        def switch():
            window.current_view_index = window.index_of(other)
            gui.settle()
            for _ in range(3):
                panel.tick()
                hooks._tick()
            self.assertEqual(panel.ed.view, other)

        def back():
            self.assertFalse(other.has_selection())
            window.current_view_index = window.index_of(other)
            window.close_current_view()
            window.current_view_index = window.index_of(self.view)
            gui.settle()
            self.assertEqual(window.current_view(), self.view)

        self.interrupted(switch, "the view changed", back, click=False)

    def ghost(self):
        """Show a legal ghost and return the selection it replaced."""
        self.select_left()
        self.command("cm_copy")
        self.select_left()
        selected = sorted(self.view.object_selection)
        self.assertEqual(len(selected), 1)
        self.command("cm_paste_interactive")
        self.mouse(0, 6, click=False)
        self.assertIn("Paste · pending commit", panel.status.text)
        self.assertFalse(self.view.has_selection())
        return selected

    def cancelled(self, reason, selected):
        """The ghost is gone, its reason stays and a click commits nothing."""
        for _ in range(3):
            gui.settle()
            panel.tick()
            hooks._tick()
            self.assertEqual(panel.status.text,
                             f"Paste cancelled · {reason} · nothing was placed. Paste again.")
            self.assertEqual(panel.status.styleSheet, "background: #8b271e; color: white;")
            self.assertEqual(sorted(self.view.object_selection), selected)
        self.assertFalse(hooks._paste_live or hooks._paste_ed or self.view.is_transacting())
        gui.record(case=self._testMethodName, status=panel.status.text)
        before = self.state()
        self.mouse(0, 6)
        self.assertEqual(self.state(), before)

    def retry(self):
        """One legal retry commits once and has a single Undo step."""
        def shapes():
            # Redo can put the pasted shape in a different database slot.
            return sorted(str(s) for i in self.top.layout().layer_indexes() for s in self.top.shapes(i).each())

        before, starts = shapes(), self.witness.starts
        self.mouse(-12, 0, click=False)
        self.command("cm_paste_interactive")
        self.mouse(0, 6, click=False)
        self.mouse(0, 6)
        gui.settle()
        panel.tick()
        self.assertNotIn("cancelled", panel.status.text)
        self.assertEqual(self.ed.base.probe("M1", P(0, 6000)), {"A"})
        self.assertEqual(self.witness.starts, starts + 1)
        after = shapes()
        self.assertEqual(len(after), len(before) + 1)
        self.command("cm_undo")
        self.assertEqual(shapes(), before)
        self.command("cm_redo")
        self.assertEqual(shapes(), after)

    def annotate(self):
        self.top.shapes(self.top.layout().layer(997, 0)).insert(B(30000, 30000, 34000, 34000))

    def test_paste_layout_changed_before_click(self):
        self.fixture()
        selected = self.ghost()
        self.annotate()
        self.cancelled("the layout changed", selected)
        self.retry()

    def test_paste_blocked_ghost_cancelled(self):
        # The warning of a colliding ghost must not outlive the ghost.
        self.fixture()
        selected = self.ghost()
        self.mouse(12, 0, click=False)
        self.assertIn("Short", panel.status.text)
        self.annotate()
        self.cancelled("the layout changed", selected)

    def test_paste_source_deleted_before_click(self):
        self.fixture()
        source, = self.ghost()
        shapes, box, tags = source.shape.shapes(), source.shape.bbox(), source.shape.prop_id
        source.shape.delete()
        # An unrelated shape can take over the deleted object's slot.
        shapes.insert(pya.Polygon(box.moved(0, -20000)), tags)
        self.cancelled("the layout changed", [])
        self.retry()

    def test_paste_cell_switched_before_click(self):
        self.fixture()
        other = self.top.layout().create_cell("OTHER")
        gui.settle()
        selected = self.ghost()
        before = verify.revision(self.top)
        self.view.active_cellview().cell = other
        self.cancelled("the cell changed", [])
        self.assertTrue(other.is_empty())
        self.view.active_cellview().cell = self.top
        gui.settle()
        panel.tick()
        self.assertEqual(sorted(self.view.object_selection), selected)
        self.assertEqual(verify.revision(self.top), before)
        self.retry()

    def test_paste_cell_created_before_click(self):
        self.fixture()
        selected = self.ghost()
        self.top.layout().create_cell("OTHER")
        self.cancelled("the layout changed", selected)

    def m1_entry(self):
        it = self.view.begin_layers()
        while (it.current().source_layer, it.current().source_datatype) != editor.LAYERS["M1"]:
            it.next()
        return it

    def test_paste_layer_removed_before_click(self):
        # KLayout keeps this ghost on the cursor but refuses the click.
        self.fixture()
        selected = self.ghost()
        entry = self.m1_entry()
        node = entry.current().dup()
        self.view.delete_layer(entry)
        self.cancelled("the layer list or technology changed", selected)
        self.view.insert_layer(self.view.begin_layers(), node)
        gui.settle()
        self.retry()

    def test_paste_technology_loaded_before_click(self):
        self.fixture()
        selected = self.ghost()
        self.view.active_cellview().technology = "TR-1um"
        self.cancelled("the layer list or technology changed", selected)
        self.retry()

    def test_paste_cancelled_in_japanese(self):
        self.fixture()
        self.ghost()
        with patch.object(wording, "language", "ja_JP"):
            self.annotate()
            gui.settle()
            panel.tick()
            self.assertEqual(panel.status.text, "貼り付けを中止しました · レイアウトが変わりました · "
                             "何も置いていません。もう一度貼り付けてください")
            for reason in paste_ghost._JAPANESE:
                self.assertIn(paste_ghost._JAPANESE[reason], paste_ghost.cancelled(reason))

    def test_paste_library_registered_before_click(self):
        self.fixture()
        selected = self.ghost()
        library = pya.Library()
        library.register("PENGUIN_TEST")
        self.addCleanup(library.delete)
        self.cancelled("a library changed", selected)
        self.retry()

    def test_paste_survives_harmless_layer_changes(self):
        # Hiding or adding an entry leaves the ghost placeable.
        self.fixture()
        self.ghost()
        entry = self.m1_entry()
        node = entry.current().dup()
        node.visible = False
        self.view.set_layer_properties(entry, node)
        extra = pya.LayerPropertiesNode()
        extra.source = "998/0@1"
        self.view.insert_layer(self.view.end_layers(), extra)
        gui.settle()
        panel.tick()
        self.assertTrue(hooks._paste_live)
        self.assertFalse(hooks._paste.origin.touched)
        self.mouse(0, 6)
        self.assertEqual(self.ed.base.probe("M1", P(0, 6000)), {"A"})
        # A later cancellation by the user is still silent.
        self.command("cm_paste_interactive")
        self.mouse(0, -6, click=False)
        self.view.delete_layer(self.view.begin_layers())
        gui.settle()
        self.assertTrue(hooks._paste_live)
        self.command("cm_cancel")
        gui.settle()
        panel.tick()
        self.assertNotIn("cancelled", panel.status.text)

    def again(self):
        """Paste over the live ghost. The first selection is the one to return to."""
        self.fixture()
        selected = self.ghost()
        for _ in range(2):
            self.command("cm_paste_interactive")
            self.mouse(0, 6, click=False)
            self.assertIn("Paste · pending commit", panel.status.text)
            self.assertFalse(self.view.has_selection())
        return selected

    def test_paste_again_then_layout_changed(self):
        selected = self.again()
        self.annotate()
        self.cancelled("the layout changed", selected)
        self.retry()

    def test_paste_again_then_protection_off(self):
        selected = self.again()
        before = self.state()
        panel.protected.checked = False
        try:
            self.mouse(0, 6)
            gui.settle()
            self.assertIn("Paste cancelled · Protect edits was turned off", panel.status.text)
            self.assertEqual(self.state(), before)
            self.assertEqual(sorted(self.view.object_selection), selected)
        finally:
            panel.protected.checked = True
        self.assertIsNone(hooks._paste)
        self.retry()

    def test_paste_again_then_rejected(self):
        selected = self.again()
        before = self.state()
        self.mouse(12, 0)
        gui.settle()
        panel.tick()
        self.assertRegex(panel.status.text, "^Rejected · .*Short")
        self.assertEqual(self.state(), before)
        self.assertEqual(sorted(self.view.object_selection), selected)
        self.retry()

    def test_paste_again_then_placed(self):
        selected = self.again()
        self.mouse(0, 6)
        gui.settle()
        panel.tick()
        self.assertEqual(self.ed.base.probe("M1", P(0, 6000)), {"A"})
        placed = self.view.object_selection
        self.assertEqual(len(placed), 1)
        self.assertNotEqual(placed, selected)
        self.assertIsNone(hooks._paste)

    def test_paste_again_then_cancelled_by_user(self):
        self.again()
        self.command("cm_cancel")
        gui.settle()
        panel.tick()
        self.assertNotIn("cancelled", panel.status.text)
        self.assertFalse(self.view.has_selection())
        # The abandoned selection does not come back with the next paste.
        self.command("cm_paste_interactive")
        self.mouse(0, 6, click=False)
        self.annotate()
        self.cancelled("the layout changed", [])

    def test_paste_schematic_updated_before_click(self):
        # A real saved schematic edit, applied through the Update review.
        source = Path(self.sources["inv"])
        text = source.read_text()
        self.assertIn("w=3.4u", text)
        self.addCleanup(source.write_text, text)
        self.fixture(linked=True)
        panel.tick()  # The timer is off here. It sees the save long before anyone can press Update.
        self.mouse(33, 39.5)
        selected = sorted(self.view.object_selection)
        self.assertEqual(len(selected), 1)
        self.command("cm_duplicate_interactive")
        self.mouse(33, 75, click=False)
        self.assertIn("Paste · pending commit", panel.status.text)
        before = verify.revision(self.top)
        source.write_text(text.replace("w=3.4u", "w=4.4u"))
        panel.buttons["Update"].click()
        review = panel.eco
        self.assertEqual([c.kind for c in review.changes], ["parameters"])
        review.all.click()
        self.assertTrue(hooks._paste_live)
        review.button.click()
        self.assertFalse(review.dialog.isVisible(), review.hint.text)
        gui.settle()
        updated = verify.revision(self.top)
        self.assertNotEqual(updated, before)
        for _ in range(3):
            panel.tick()
            hooks._tick()
            self.assertEqual(panel.status.text, "Paste cancelled · the schematic changed"
                             " · nothing was placed. Paste again.")
        self.assertEqual(sorted(self.view.object_selection), selected)
        self.mouse(33, 75)
        self.assertEqual(verify.revision(self.top), updated)
        # Only the Update is in the history.
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), before)
        self.assertFalse(window.manager().has_undo())
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), updated)

    def test_paste_cancelled_by_rejected_edit(self):
        self.fixture()
        selected = self.ghost()
        before = verify.revision(self.top)
        self.view.transaction("Short")
        self.top.shapes(self.top.layout().layer(*editor.LAYERS["M1"])).insert(B(-12000, -500, 12000, 500))
        self.view.commit()
        gui.settle()
        panel.tick()
        self.assertEqual(verify.revision(self.top), before)
        self.assertRegex(panel.status.text, "^Rejected · .*Short.* · Paste cancelled · ")
        self.assertEqual(sorted(self.view.object_selection), selected)

    def test_paste_deliberate_cancel_is_silent(self):
        self.fixture()
        # cm_cancel is Escape's menu action.
        for cancel in (lambda: self.command("cm_cancel"), lambda: self.mode("box")):
            self.mode("select")
            self.ghost()
            before = self.state()
            cancel()
            gui.settle()
            self.assertIsNone(hooks._paste)
            # A later edit or tab switch is not blamed for it.
            self.assertEqual(self.state(), before)
            self.annotate()
            gui.settle()
            panel.tick()
            self.assertNotIn("cancelled", panel.status.text)
            self.assertFalse(self.view.has_selection())

    def test_paste_replaces_ghost_silently(self):
        # A plain Paste ends the ghost and then edits the layout itself.
        self.fixture()
        self.ghost()
        m1 = self.top.shapes(self.top.layout().layer(*editor.LAYERS["M1"]))
        count = m1.size()
        self.command("cm_paste")
        gui.settle()
        panel.tick()
        self.assertEqual(m1.size(), count + 1)
        self.assertNotIn("cancelled", panel.status.text)
        self.assertIsNone(hooks._paste)

    def test_duplicate_hovered_object_is_not_selected(self):
        # Without a selection Duplicate takes the hovered object. Losing
        # the ghost must not leave that object selected.
        self.fixture()
        self.view.clear_object_selection()
        self.mouse(-12, 0, click=False)
        time.sleep(.6)
        gui.settle()
        self.assertTrue(self.view.has_transient_object_selection())
        self.assertFalse(self.view.has_selection())
        self.command("cm_duplicate_interactive")
        self.mouse(0, 6, click=False)
        self.assertTrue(hooks._paste_live)
        self.annotate()
        self.cancelled("the layout changed", [])

    def test_paste_protected_control(self):
        self.fixture()
        self.select_left()
        self.command("cm_copy")
        self.mouse(-12, 0, click=False)
        before = self.state()
        self.command("cm_paste_interactive")
        self.mouse(0, 6, click=False)
        self.assertEqual(self.state(), before)
        self.mouse(0, 6)
        self.assertNotIn("cancelled", panel.status.text)
        self.assertEqual(self.ed.base.probe("M1", P(0, 6000)), {"A"})
        self.assertFalse(hooks._paste_live)
        # Escape is the user's own cancellation: no reason, and a later
        # unrelated tab switch reports nothing. Escape keeps KLayout's own
        # selection handling.
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), before[0])
        self.select_left()
        self.mouse(-12, 0, click=False)
        self.command("cm_paste_interactive")
        self.mouse(0, 6, click=False)
        self.assertIn("Paste · pending commit", panel.status.text)
        # Escape's menu action. Same MainWindow.cancel as before a tab switch.
        self.command("cm_cancel")
        gui.settle()
        self.assertNotIn("cancelled", panel.status.text)
        self.assertFalse(self.view.is_transacting())
        self.assertFalse(hooks._paste_live or hooks._paste)
        other = window.create_layout("TR-1um", 1)
        try:
            other.cell = other.layout().create_cell("OTHER")
            gui.settle()
            self.assertNotIn("cancelled", panel.status.text)
        finally:
            window.close_current_view()
            gui.settle()
        self.assertEqual(verify.revision(self.top), before[0])
        # A refused opt-in without a live ghost is not a cancellation.
        panel.say("Sentinel")
        panel.protected.checked = False
        try:
            panel.say("Sentinel")
            self.assertFalse(hooks.can_defer_paste(self.view.active_cellview()))
            self.assertEqual(panel.status.text, "Sentinel")
        finally:
            panel.protected.checked = True

    def test_spacing(self):
        self.fixture()
        self.select_left()
        self.command("cm_copy")
        for mode in editor.MODES:
            panel.mode.currentText = mode
            before = self.state()
            self.mouse(-12, 0, click=False)
            self.command("cm_paste_interactive")
            self.mouse(4.7, 0)
            if mode == "Enforce":
                self.rejected(before, "M1.S1")
            else:
                self.assertFalse(self.ed.guard.vetoed)
                self.assertIn("M1.S1", [v.rule for v in editor.snapshot(self.top, None).report(True)])
                self.command("cm_undo")

    def test_guard_fallback(self):
        self.fixture()
        self.occupied_origin()
        starts = self.witness.starts
        with patch.object(stock_draw, "assess_paste", side_effect=ValueError("Uncertain")) as assess:
            self.command("cm_paste")
            assess.assert_called_once()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.witness.starts, starts + 1)
        self.assertIn("Short", self.ed.rejected)
        self.assertEqual(self.ed.base.probe("M1", P(-12000, 0)), {"B"})

    def wire_paste(self, *, direct=False, occupied=False, center=False, observer=Witness, immediate=False):
        def target(name):
            cv = window.create_layout("TR-1um", 1)
            self.addCleanup(window.close_current_view)
            self.view = window.current_view()
            self.top = cv.layout().create_cell(name)
            cv.cell = self.top
            return cv.layout().layer(*editor.LAYERS["M1"])

        layer = target("SOURCE")
        obj = pya.ObjectInstPath()
        obj.cv_index, obj.top = self.view.active_cellview_index, self.top.cell_index()
        obj.layer = layer
        if direct:
            obj.shape = self.top.shapes(layer).insert(B(-12000, 7000, 12000, 9000))
        else:
            child = self.top.layout().create_cell("WIRE")
            inst = self.top.insert(pya.CellInstArray(child.cell_index(), pya.Trans(0, 8000)))
            obj.append_path(pya.InstElement.new_i(inst))
            obj.shape = child.shapes(layer).insert(B(-12000, -1000, 12000, 1000))
        self.view.set_config("edit-hier-copy-mode", "0")
        self.view.add_missing_layers()
        self.view.max_hier()
        gui.settle()
        self.view.object_selection = [obj]
        self.command("cm_copy")
        if occupied:
            # Only the clipboard position bridges A and B in this layout.
            layer = target("DEST")
        shapes = self.top.shapes(layer)
        shapes.insert(B(-15000, -2000, -9000, 15000)).set_property(editor.NET, editor.PREFIX + "A")
        right = B(9000, 6000, 15000, 9500) if occupied else B(9000, -2000, 15000, 2000)
        shapes.insert(right).set_property(editor.NET, editor.PREFIX + "B")
        self.ed = panel.add_editor(self.view, self.top)
        self.addCleanup(self.view.cancel)
        panel.protected.checked, panel.snap.checked, panel.mode.currentText = True, False, "Enforce"
        self.view.zoom_box(pya.DBox(-22, -14, 22, 14))
        self.mode("select")
        panel.tick()
        self.canvas, = (w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        self.view.clear_transactions()
        gui.settle()
        self.witness = observer()
        self.witness.watch(self.top.layout())
        self.addCleanup(self.witness.detach)
        self.view.on_geometry_changed += self.witness.changed
        self.addCleanup(self.stop_observing)
        self.before = verify.revision(self.top)
        if immediate:
            return
        if center:
            self.view.set_config("edit-grid", "0.1")
            self.view.set_config("edit-snap-to-objects", "false")
            gui.settle()
            self.mouse(0, 8, click=False)
        self.command("cm_paste_interactive")
        self.mouse(0, 8, click=False)
        self.assertEqual(self.view.is_transacting(), not direct)
        self.assertEqual(self.witness.counts(), (0, 0, 0) if direct else (1, 1, 0))

    def move_wire(self, dy):
        Selection.fill_dialog(self, "cm_sel_move", dict(disp_x_le="0", disp_y_le=str(dy)))
        self.assertFalse(self.view.is_transacting())
        panel.tick()
        gui.record(case=self._testMethodName, counts=self.witness.counts(), status=panel.status.text)
        self.check_wire_gds()

    def check_wire_gds(self):
        saved = self.folder / (self._testMethodName + ".gds")
        self.top.write(str(saved))
        layout = pya.Layout()
        layout.read(str(saved))
        self.assertEqual(verify.revision(layout.cell(self.top.name)), verify.revision(self.top))

    def callback_edit(self, kind, *, early=False):
        attempts, rollbacks = [], []
        armed = False

        class Callback(Witness):
            def rolled_back(check):
                rollbacks.append(True)

            def validate(check, description):
                if armed and not attempts:
                    attempts.append(description)
                    if kind in ("paste", "commit", "cancel", "clear"):
                        try:
                            if kind == "paste":
                                window.call_menu("cm_paste")
                            elif kind == "commit":
                                self.view.commit()
                            elif kind == "clear":
                                self.view.clear_transactions()
                            else:
                                self.view.cancel_transaction()
                        except RuntimeError as exc:
                            attempts.append(str(exc))
                    elif kind == "reconnect":
                        check.detach()
                        check.watch(self.top.layout())
                    elif kind == "bridge":
                        shapes.insert(B(-12000, 7000, 12000, 9000))
                return True

            def validate_final(check, description, changed):
                if armed and kind == "final":
                    shapes.insert(B(-12000, 7000, 12000, 9000))
                return True

        first = Callback() if early else None
        if early:
            # Python normally defers native registration until watch().
            first._create()
        self.wire_paste(occupied=True, immediate=True, observer=(lambda: first) if early else Callback)
        shapes = self.top.shapes(self.top.layout().find_layer(*editor.LAYERS["M1"]))

        def extend():
            self.view.transaction("Legal extension")
            shapes.insert(B(-19000, 0, -12000, 2000))
            self.view.commit()
            self.assertFalse(self.view.is_transacting())

        extend()
        legal = verify.revision(self.top)
        self.assertNotEqual(legal, self.before)
        self.command("cm_undo")
        armed = True
        extend()
        armed = False
        self.assertTrue(attempts)
        self.assertEqual(len(rollbacks), 1)
        if kind in ("paste", "commit", "cancel", "clear"):
            self.assertIn("while validating an edit", attempts[1])
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertFalse(editor.snapshot(self.top, None).probe("M1", P(0, 8000)))
        self.check_wire_gds()
        self.assertTrue(window.manager().has_redo())
        self.assertFalse(window.manager().has_undo())
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), legal)
        self.command("cm_undo")
        extend()
        self.assertEqual(verify.revision(self.top), legal)

        if kind == "bridge" and not early:
            self.command("cm_undo")
            panel.protected.checked = False
            attempts.clear()
            armed = True
            extend()
            armed = False
            self.assertEqual(editor.snapshot(self.top, None).probe("M1", P(0, 8000)), {"A", "B"})
            self.command("cm_undo")
            self.assertEqual(verify.revision(self.top), self.before)
            panel.protected.checked = True

    def test_late_bridge(self):
        self.callback_edit("bridge")

    def test_early_bridge(self):
        self.callback_edit("bridge", early=True)

    def test_recursive_paste(self):
        self.callback_edit("paste")

    def test_recursive_commit(self):
        self.callback_edit("commit")

    def test_recursive_cancel(self):
        self.callback_edit("cancel")

    def test_recursive_clear(self):
        self.callback_edit("clear")

    def test_validate_reconnect(self):
        self.callback_edit("reconnect")

    def test_final_callback_write(self):
        self.callback_edit("final")

    def lost_wire_guard(self, *, click):
        self.wire_paste(center=click)
        # The independent observer still accepts every transaction.
        self.ed.guard.detach()
        self.finish_lost_guard(click)

    def finish_lost_guard(self, click):
        if click:
            self.mouse(0, 0)
            self.check_wire_gds()
        else:
            self.move_wire(-8)
        self.assertFalse(self.view.is_transacting())
        self.assertFalse(self.view.has_selection())
        self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertEqual((self.witness.starts, self.witness.checks), (1, 0))

    def test_child_guard_lost_numeric(self):
        self.lost_wire_guard(click=False)

    def test_child_guard_lost_click(self):
        self.lost_wire_guard(click=True)

    def lost_during_prepare(self, *, click, replace=False):
        class DetachingWitness(Witness):
            def before_edit(observer):
                super().before_edit()
                self.ed.guard.detach()
                if replace:
                    self.replacement = Witness()
                    self.replacement.watch(self.top.layout())
                    self.addCleanup(self.replacement.detach)

        self.wire_paste(center=click, observer=DetachingWitness)
        self.finish_lost_guard(click)
        if replace:
            self.assertEqual(self.replacement.counts(), (0, 0, 0))

    def test_prepare_guard_lost_numeric(self):
        self.lost_during_prepare(click=False)

    def test_prepare_guard_lost_click(self):
        self.lost_during_prepare(click=True)

    def test_prepare_guard_replaced(self):
        self.lost_during_prepare(click=False, replace=True)

    def test_immediate_paste_nested_cancel(self):
        self.nested_cancel(caught=True)

    def test_immediate_paste_nested_error(self):
        self.nested_cancel(caught=False)

    def nested_cancel(self, *, caught):
        errors = []

        class Detaching(Witness):
            def before_edit(observer):
                super().before_edit()
                self.ed.guard.detach()
                observer.detach()
                try:
                    self.view.transaction("Nested cancel during immediate paste")
                except RuntimeError as exc:
                    errors.append(str(exc))
                    if not caught:
                        raise
                else:
                    self.view.cancel()

        self.wire_paste(occupied=True, observer=Detaching, immediate=True)
        if caught:
            window.call_menu("cm_paste")
        else:
            with self.assertRaisesRegex(RuntimeError, "while preparing an edit"):
                window.call_menu("cm_paste")
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertFalse(editor.snapshot(self.top, None).probe("M1", P(0, 8000)))
        self.assertFalse(self.view.is_transacting() or self.view.has_selection())
        self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
        self.assertEqual((self.witness.starts, self.witness.checks), (1, 0))
        self.assertIn("while preparing an edit", errors[0])
        self.check_wire_gds()

        # Neither the next command nor a later one may depend on a UI tick
        # to prevent a second short after the validator was detached.
        for settle in (False, True):
            if settle:
                gui.settle()
                panel.tick()
            self.assertTrue(self.ed.protect and panel.protected.checked)
            window.call_menu("cm_paste")
            self.assertEqual(verify.revision(self.top), self.before)
            self.assertFalse(editor.snapshot(self.top, None).probe("M1", P(0, 8000)))
            self.assertFalse(window.manager().has_undo() or self.view.is_transacting())

        panel.protected.checked = False
        self.command("cm_paste")
        self.assertEqual(editor.snapshot(self.top, None).probe("M1", P(0, 8000)), {"A", "B"})
        self.command("cm_undo")
        panel.protected.checked = True
        self.command("cm_paste")
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(verify.revision(self.top), self.before)
        self.command("cm_paste_interactive")
        self.move_wire(4)
        self.assertFalse(self.ed.guard.vetoed, panel.status.text)
        after = verify.revision(self.top)
        self.assertNotEqual(after, self.before)
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), self.before)
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), after)

    def test_disconnected_delete_and_unrelated_layout(self):
        self.fixture()
        self.select_left()
        before = verify.revision(self.top)
        self.ed.guard.detach()
        self.witness.detach()
        self.command("cm_delete")
        self.assertEqual(verify.revision(self.top), before)
        self.assertFalse(window.manager().has_undo())
        self.assertIn("disconnected", self.ed.rejected or panel.status.text)

        # The main window shares an Undo manager across tabs.
        cv = window.create_layout("TR-1um", 1)
        try:
            other = cv.layout().create_cell("UNRELATED")
            cv.cell = other
            layer = cv.layout().layer(255, 0)
            view = window.current_view()
            view.transaction("Independent edit")
            other.shapes(layer).insert(B(0, 0, 1000, 1000))
            view.commit()
            self.assertEqual(other.shapes(layer).size(), 1)
            window.cm_undo()
            self.assertEqual(other.shapes(layer).size(), 0)
        finally:
            window.close_current_view()
        panel.tick()
        self.assertEqual(verify.revision(self.top), before)

    def test_destroyed_guard_reconnect(self):
        self.wire_paste(occupied=True, immediate=True)
        self.ed.guard._destroy()
        self.witness.detach()
        self.command("cm_paste")
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertFalse(window.manager().has_undo())
        panel.protected.checked = False
        panel.protected.checked = True
        self.command("cm_paste")
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertTrue(self.ed.guard.vetoed)
        self.command("cm_paste_interactive")
        self.move_wire(4)
        self.assertNotEqual(verify.revision(self.top), self.before)

    def test_nested_prepare_preserves_redo(self):
        self.fixture()
        before = verify.revision(self.top)
        layer = self.top.layout().find_layer(*editor.LAYERS["M1"])

        def extend():
            self.view.transaction("Legal A extension")
            self.top.shapes(layer).insert(B(-12000, -1000, 0, 1000))
            self.view.commit()

        extend()
        legal = verify.revision(self.top)
        self.assertNotEqual(legal, before)
        self.command("cm_undo")
        errors = []

        class Reentrant(Witness):
            def before_edit(observer):
                super().before_edit()
                if observer.starts == 1:
                    try:
                        self.view.transaction("Nested empty edit")
                    except RuntimeError as exc:
                        errors.append(str(exc))
                    else:
                        self.view.commit()

        observer = Reentrant()
        observer.watch(self.top.layout())
        self.addCleanup(observer.detach)
        extend()
        self.assertEqual(verify.revision(self.top), before)
        self.assertTrue(window.manager().has_redo())
        self.assertFalse(self.view.is_transacting() or window.manager().has_undo())
        self.assertEqual((observer.starts, observer.checks), (1, 0))
        self.assertIn("while preparing an edit", errors[0])
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), legal)
        self.command("cm_undo")
        extend()
        self.assertEqual(verify.revision(self.top), legal)
        self.assertEqual((observer.starts, observer.checks), (2, 1))

    def test_prepare_destroys_next_guard(self):
        self.fixture()
        before = verify.revision(self.top)
        layer = self.top.layout().find_layer(*editor.LAYERS["M1"])

        self.view.transaction("Legal A extension")
        self.top.shapes(layer).insert(B(-12000, -1000, 0, 1000))
        self.view.commit()
        legal = verify.revision(self.top)
        self.assertNotEqual(legal, before)
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), before)
        self.assertTrue(window.manager().has_redo())

        class Destroyer(Witness):
            def before_edit(observer):
                super().before_edit()
                victim._destroy()

        destroyer, victim = Destroyer(), Witness()
        destroyer.watch(self.top.layout())
        self.addCleanup(destroyer.detach)
        victim.watch(self.top.layout())
        self.view.transaction("Remove a pending validator")
        self.top.shapes(layer).insert(B(-12000, -1000, 12000, 1000))
        self.view.commit()
        self.assertTrue(victim._destroyed())
        self.assertEqual((destroyer.starts, destroyer.checks), (1, 0))
        self.assertEqual(verify.revision(self.top), before)
        self.assertFalse(self.view.is_transacting() or self.view.has_selection())
        self.assertFalse(window.manager().has_undo())
        self.assertTrue(window.manager().has_redo())
        self.check_wire_gds()
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), legal)

    def test_child_click_control(self):
        self.wire_paste(center=True)
        self.mouse(0, 0)
        self.assertIn("Short: A, B", self.ed.rejected)
        self.assertEqual(verify.revision(self.top), self.before)
        self.mouse(0, 8, click=False)
        self.command("cm_paste_interactive")
        self.mouse(0, 12)
        self.assertFalse(self.view.is_transacting())
        self.assertTrue(self.view.has_selection(), self.ed.rejected)
        after = verify.revision(self.top)
        self.assertNotEqual(after, self.before)
        self.check_wire_gds()
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertFalse(window.manager().has_undo())
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), after)

    def test_cancel_listener_child_paste(self):
        self.cancel_from_listener(direct=False)

    def test_cancel_listener_deferred_paste(self):
        self.cancel_from_listener(direct=True)

    def cancel_from_listener(self, direct):
        """Cancel a second paste inside the first command's completion callback."""
        self.wire_paste(direct=direct, immediate=True)
        self.view.transaction("Previously undone")
        layer = self.top.layout().find_layer(*editor.LAYERS["M1"])
        self.top.shapes(layer).insert(B(-3000, -10000, 3000, -8000))
        self.view.commit()
        legal = verify.revision(self.top)
        self.assertNotEqual(legal, self.before)
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), self.before)
        seen = []

        class PasteAgain(pya.EditorHooks):
            def cancelled(check, mode):
                seen.append(mode)
                if len(seen) != 1:
                    return
                window.call_menu("cm_paste_interactive")
                self.mouse(0, 12, click=False)
                seen.append((self.view.mode_name(), self.view.is_transacting(),
                             verify.revision(self.top) == self.before))
                window.cm_cancel()
                seen.append((self.view.mode_name(), self.view.is_transacting()))

        PasteAgain().register("test.paste.cancel")
        self.addCleanup(pya.EditorHooks().register, "test.paste.cancel")
        self.command("cm_cancel")
        self.assertEqual(seen, ["select", ("move", not direct, direct), ("select", False)])
        self.assertFalse(self.view.has_selection())
        self.mouse(0, 12)
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertFalse(window.manager().has_undo())
        self.assertTrue(window.manager().has_redo())
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), legal)
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), self.before)

    def test_child_layer_change(self):
        """A layer notification while holding a copy must still allow the transaction to end."""
        for action in ("place", "short", "lost guard", "cancel"):
            with self.subTest(action=action):
                self.wire_paste(center=True)
                y = 0 if action == "short" else 12
                self.mouse(0, y, click=False)
                co = next(n for n in self.view.each_layer()
                          if (n.source_layer, n.source_datatype) == editor.LAYERS["CO"])
                self.assertTrue(co.visible)
                co.visible = False
                self.assertTrue(self.view.is_transacting())
                if action == "lost guard":
                    self.ed.guard.detach()
                if action == "cancel":
                    # Offscreen Qt may still send Esc to a hidden schematic review.
                    # Never take focus away from an open dialog, or cancel by other means.
                    self.assertIsNone(gui.app.activeModalWidget())
                    self.assertIsNone(gui.app.activePopupWidget())
                    self.assertFalse([w.windowTitle for w in gui.app.topLevelWidgets()
                                      if w.isVisible() and isinstance(w, pya.QDialog_Native)])
                    active = gui.app.activeWindow
                    if active is None or not active.isVisible():
                        window.activateWindow()
                        gui.settle()
                    self.assertEqual(gui.app.activeWindow, window)
                    self.assertTrue(self.canvas.hasFocus())
                    self.assertTrue(self.view.is_transacting())
                    press(pya.Qt.Key_Escape)
                else:
                    self.mouse(0, y, motion=False)
                self.assertFalse(self.view.is_transacting())
                if action == "place":
                    self.assertEqual((self.witness.starts, self.witness.checks), (1, 1))
                    self.assertEqual(self.view.object_selection[0].shape.bbox(), B(-12000, 11000, 12000, 13000))
                    after = verify.revision(self.top)
                    self.command("cm_undo")
                    self.assertEqual(verify.revision(self.top), self.before)
                    self.command("cm_redo")
                    self.assertEqual(verify.revision(self.top), after)
                else:
                    if action == "short":
                        self.assertIn("Short: A, B", self.ed.rejected)
                    self.assertEqual(verify.revision(self.top), self.before)
                    self.assertFalse(self.view.has_selection())
                    self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
            self.doCleanups()

    def test_replaced_guard_at_commit(self):
        self.fixture()
        before = verify.revision(self.top)
        layer = self.top.layout().find_layer(*editor.LAYERS["M1"])
        self.view.transaction("Bridge A and B")
        self.top.shapes(layer).insert(B(-12000, -1000, 12000, 1000))
        self.ed.guard.detach()
        replacement = Witness()
        replacement.watch(self.top.layout())
        self.addCleanup(replacement.detach)
        self.view.commit()
        self.assertFalse(self.view.is_transacting())
        self.assertEqual(verify.revision(self.top), before)
        self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
        self.assertEqual(replacement.checks, 0)
        self.check_wire_gds()

    def test_child_short(self):
        self.wire_paste()
        self.move_wire(-8)
        self.assertIn("Short: A, B", panel.status.text)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.witness.starts, 1)
        self.assertFalse(self.view.has_selection())
        self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
        self.assertEqual(verify.revision(self.top), self.before)

    def test_protection_changed_during_drag(self):
        self.wire_paste()
        panel.protected.checked = False
        try:
            self.move_wire(-8)
            self.assertIn("Protection changed", panel.status.text)
            self.assertTrue(self.ed.guard.vetoed)
            self.assertFalse(self.view.has_selection())
            self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
            self.assertEqual(verify.revision(self.top), self.before)
        finally:
            panel.protected.checked = True

    def test_direct_short(self):
        self.wire_paste(direct=True)
        self.move_wire(-8)
        self.assertIn("Short: A, B", panel.status.text)
        self.assertEqual(self.witness.counts(), (0, 0, 0))
        self.assertFalse(window.manager().has_undo() or window.manager().has_redo())
        self.assertEqual(verify.revision(self.top), self.before)

    def legal_wire(self, *, direct=False, occupied=False):
        self.wire_paste(direct=direct, occupied=occupied)
        self.move_wire(4)
        self.assertEqual((self.witness.starts, self.witness.checks), (1, 1))
        self.assertFalse(self.ed.guard.vetoed, panel.status.text)
        self.assertEqual(self.view.object_selection[0].shape.bbox(), B(-12000, 11000, 12000, 13000))
        after = verify.revision(self.top)
        self.command("cm_undo")
        self.assertEqual(verify.revision(self.top), self.before)
        self.assertFalse(window.manager().has_undo())
        if not occupied:
            self.command("cm_paste_interactive")
            self.move_wire(-8)
            self.assertTrue(self.ed.guard.vetoed)
            self.assertEqual(verify.revision(self.top), self.before)
            self.assertFalse(window.manager().has_undo())
            self.assertTrue(window.manager().has_redo())
        self.command("cm_redo")
        self.assertEqual(verify.revision(self.top), after)

    def test_child_legal(self):
        self.legal_wire()

    def test_child_occupied_origin(self):
        self.legal_wire(occupied=True)

    def test_direct_legal(self):
        self.legal_wire(direct=True)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Paste)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Paste preflight failed")
