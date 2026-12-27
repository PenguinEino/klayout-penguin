# SPDX-License-Identifier: GPL-3.0-or-later
"""Live DRD while KLayout is moving a detached clipboard ghost."""
import os
from pathlib import Path
import random
import sys
import unittest
from unittest.mock import patch

import pya
from penguin import editor, schematic, stock_draw, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stock_paste import Paste, StockHierarchy, gui, hooks, window, B, P

# These checks read the aids that are off by default.
ui.panel.details.checked = True

panel = ui.panel


class PastePreview(unittest.TestCase):
    setUpClass = classmethod(Paste.setUpClass.__func__)
    fixture, state, stop_observing = Paste.fixture, Paste.state, Paste.stop_observing
    mouse, mode, command, key = Paste.mouse, Paste.mode, Paste.command, Paste.key
    select_left, begin_interactive = Paste.select_left, gui.StockGui.begin_interactive
    rejected = Paste.rejected

    def quiet(self):
        self.assertFalse(hooks.markers or hooks.faults or hooks.message)
        self.assertNotIn("Native ·", panel.status.text)
        self.assertIsNone(hooks.ed)

    def hover(self, x, rule=None):
        self.mouse(x, 0, click=False)
        self.assertIsNone(hooks.ed)
        self.assertTrue(hooks.can_defer_paste(self.view.active_cellview()))
        self.assertIn("Paste", panel.status.text)
        self.assertNotIn("unavailable", panel.status.text)
        self.assertFalse(self.ed.guard.vetoed or self.view.is_transacting())
        self.assertEqual(self.state(), self.before)
        if rule:
            self.assertEqual(hooks.faults[0].rule, rule, panel.status.text)
            self.assertFalse(hooks.markers)  # Nothing red follows the pointer.
        else:
            self.assertFalse(hooks.faults or hooks.markers, panel.status.text)

    def test_modes(self):
        self.fixture()
        self.before = self.state()
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.view.clear_object_selection()
            self.begin_interactive(False)
            self.hover(12, "SHORT")
            self.assertTrue(B(9000, -2000, 15000, 2000).touches(hooks.faults[0].box))
            self.hover(4.7, None if mode == "Post Edit" else "M1.S1")
            self.hover(0)
            self.hover(12, "SHORT")
            self.key(gui.qt.Key_Escape)
            self.quiet()
            self.assertEqual(self.state(), self.before)

    def test_rotation(self):
        self.fixture()
        self.before = self.state()
        self.begin_interactive(True)
        self.hover(6.5, "SHORT")
        # At the same cursor position a quarter turn changes the right edge
        # from 9.5 to 8.5 um, leaving a gap to the B pad starting at 9 um.
        scale = self.view.viewport_width() / self.canvas.width
        point = self.view.viewport_trans() * pya.DPoint(6.5, 0)
        pos = pya.QPointF(round(point.x / scale), self.canvas.height - 1 - round(point.y / scale))
        qt = gui.qt
        for kind, held in [(pya.QEvent.MouseButtonPress, qt.RightButton),
                           (pya.QEvent.MouseButtonRelease, qt.NoButton)]:
            gui.app.sendEvent(self.canvas, pya.QMouseEvent(kind, pos, qt.RightButton, held, qt.NoModifier))
            gui.settle()
        self.assertEqual(hooks.faults[0].rule, "M1.S1", panel.status.text)
        self.assertEqual(self.state(), self.before)
        self.key(qt.Key_Return)
        self.rejected(self.before, "M1.S1")
        self.quiet()

    def test_unavailable_and_retry(self):
        self.fixture()
        self.before = self.state()
        self.begin_interactive(True)
        self.hover(12, "SHORT")
        with patch.object(stock_draw, "preview_paste", side_effect=ValueError("uncertain")):
            self.mouse(11, 0, click=False)
            self.assertIn("preview unavailable", panel.status.text)
            self.assertNotIn("pending commit", panel.status.text)
            self.assertFalse(hooks.faults or hooks.markers)
            self.assertEqual(self.state(), self.before)
            self.mouse(11, 0)
        self.rejected(self.before)
        self.quiet()
        self.ed.guard.vetoed = False
        self.view.clear_object_selection()
        self.begin_interactive(False)
        self.hover(12, "SHORT")
        self.hover(0)
        self.mouse(0, 0)
        self.quiet()
        self.assertEqual((self.witness.starts, self.witness.checks), (1, 1))
        self.assertEqual(self.ed.base.probe("M1", P()), {"A"})

    def test_invalidation(self):
        self.fixture()
        self.before = self.state()
        self.begin_interactive(True)
        self.hover(12, "SHORT")
        panel.protected.checked = False
        self.quiet()
        self.mouse(10, 0, click=False)
        self.quiet()
        self.view.cancel()
        panel.protected.checked = True
        self.view.clear_object_selection()
        self.begin_interactive(True)
        self.hover(12, "SHORT")
        other = window.create_layout("TR-1um", 1)
        try:
            other.cell = other.layout().create_cell("OTHER")
            gui.settle()
            self.quiet()
        finally:
            window.close_current_view()
            gui.settle()
        self.assertEqual(self.state(), self.before)

    def test_batch(self):
        self.fixture()
        m1, via, m2 = (self.top.layout().layer(*editor.LAYERS[k]) for k in ("M1", "V1", "M2"))
        trial = editor._trial_layout(self.top)
        cell = trial.cell(self.top.cell_index())
        pad = B(-1700, -1700, 1700, 1700)
        upper = cell.shapes(m2).insert(pad)
        cut = cell.shapes(via).insert(B(-700, -700, 700, 700))
        lower = cell.shapes(m1).insert(pad)
        lower.set_property(editor.NET, editor.PREFIX + "A")
        shorts = []
        for y in (0, 8000):
            shape = cell.shapes(m1).insert(B(-13000, y-1000, -11000, y+1000))
            shape.set_property(editor.NET, editor.PREFIX + "B")
            shorts.append(shape)
        gui.settle()
        cv = self.view.active_cellview()
        before = self.state()
        hooks.preview_paste(cv, [m1, m1], shorts)
        faults = [f for f in hooks.faults if f.rule == "SHORT"]
        self.assertEqual(len(faults), 2, panel.status.text)
        self.assertFalse(hooks.markers)
        for shape in shorts:
            self.assertEqual(sum(shape.bbox().touches(f.box) for f in faults), 1)
        # The first layer alone lacks a net. Check only after every layer
        # has arrived, preserving equal copies and their properties.
        hooks.preview_paste(cv, [m2, via, m1, m2], [upper, cut, lower, upper])
        self.assertFalse(hooks.faults or hooks.markers)
        self.assertIn("Paste · pending commit", panel.status.text)
        hooks.end_paste_preview(cv)
        self.quiet()
        self.assertEqual(self.state(), before)

    def test_shared_definition(self):
        case = StockHierarchy("test_move")
        self.addCleanup(case.doCleanups)
        case.project = schematic.read(self.sources["hierarchy"])
        case.fixture(peer=True)
        case.mode("select")
        case.mouse(88, 100)
        case.command("cm_duplicate_interactive")
        # A single dispatch moves the ghost once. A new event may have the same coordinates.
        for x in (112, 112, 113, 112):
            with patch.object(stock_draw, "preview_paste", wraps=stock_draw.preview_paste) as check:
                case.mouse(x, 100, click=False)
            self.assertEqual(check.call_count, 1)
        shorts = [f for f in hooks.faults if f.rule == "SHORT"]
        self.assertEqual({f.message.split(" · ")[0] for f in shorts},
                         {"Parent " + case.root.name + "/" + key for key in ("x1", "x2")})
        self.assertTrue(all(case.hit.enlarged(1).touches(f.box) for f in shorts))
        self.assertFalse(case.ed.guard.vetoed or case.parent.guard.vetoed)
        self.assertEqual(verify.revision(case.root), case.before)
        case.cancel()

    def compare_window(self, index, shape, baseline, required=False):
        local = stock_draw._local_paste(self.ed, index, [shape], baseline)
        if required:
            self.assertIsNotNone(local)
        if local is not None:
            with patch.object(stock_draw, "_local_paste", return_value=None):
                full = stock_draw.preview_paste(self.ed, [index], [shape], baseline)
            self.assertEqual(local, full, (self.ed.mode, str(shape), local, full))
        return local

    def test_window(self):
        self.fixture()
        for layer in ("M1", "M2"):
            editor.put(self.top, "B", {layer: pya.Region(B(18000, -4000, 24000, 8000))})
        gui.settle()
        self.ed.refresh()
        before = self.state()
        baseline = stock_draw.PasteBaseline()
        rng = random.Random(417)
        scratch = pya.Shapes()
        clean = faulty = 0
        for i in range(120):
            panel.mode.currentText = editor.MODES[i % len(editor.MODES)]
            layer = ("M1", "M2")[i % 2]
            index = self.top.layout().find_layer(*editor.LAYERS[layer])
            x, y = rng.randrange(-300, 500) * 50, rng.randrange(-200, 200) * 50
            shape = scratch.insert(B(x - 3000, y - 2000, x + 3000, y + 2000))
            shape.set_property(editor.NET, editor.PREFIX + "A")
            result = self.compare_window(index, shape, baseline)
            if result is not None:
                faulty += bool(result)
                clean += not result
        self.assertGreater(clean, 20)
        self.assertGreater(faulty, 20)
        self.assertEqual(self.state(), before)
        gui.record(local_clean=clean, local_faults=faulty, full=120-clean-faulty)
        shape.set_property(81, "note")
        self.assertIsNone(stock_draw._local_paste(self.ed, index, [shape], baseline))

    def compare_pads(self, baseline, net, x, expected):
        index = self.top.layout().find_layer(*editor.LAYERS["M1"])
        scratch = pya.Shapes()
        pads = pya.Region()
        batch = []
        for y in (7000, 0):
            box = B(x-3000, y-2000, x+3000, y+2000)
            pads.insert(box)
            shape = scratch.insert(pya.Polygon(box))
            shape.set_property(editor.NET, editor.PREFIX + net)
            batch.append(shape)
        indices = [index, index]
        before = self.state()
        route = editor.snapshot(self.top, None).check(net, {"M1": pads}, drc=self.ed.mode != "Post Edit")
        with patch.object(stock_draw.stock_delete, "shape_faults", side_effect=AssertionError("fallback")):
            local = stock_draw.preview_paste(self.ed, indices, batch, baseline)
        full, _ = stock_draw.stock_delete.shape_faults(
            self.ed, stock_draw._paste(self.ed, indices, batch), preview=True)
        self.assertEqual(local, full)
        self.assertEqual([f.rule for f in local], expected)
        self.assertCountEqual([(f.rule, f.nets) for f in route], [(f.rule, f.nets) for f in local])
        self.assertEqual(stock_draw.assess_paste(self.ed, indices, batch), (next(iter(full), None), False))
        self.assertEqual(self.state(), before)
        self.assertIsNone(stock_draw._local_paste(self.ed, index, batch * 2, baseline))

    def test_batch_undo(self):
        self.fixture()
        baseline = stock_draw.PasteBaseline()
        self.compare_pads(baseline, "B", 0, [])
        self.select_left()
        first, = self.view.object_selection
        second = first.dup()
        second.shape, = (s for s in self.top.shapes(first.layer).each()
                         if s.bbox().center() == P(-12000, 8000))
        self.view.object_selection = [first, second]
        self.command("cm_duplicate_interactive")
        self.mouse(0, 0)
        panel.tick()
        self.compare_pads(baseline, "B", 0, ["SHORT", "SHORT"])
        self.command("cm_undo")
        panel.tick()
        self.compare_pads(baseline, "B", 0, [])
        self.command("cm_redo")
        panel.tick()
        self.compare_pads(baseline, "B", 0, ["SHORT", "SHORT"])

    def test_bank_window(self):
        self.fixture()
        layout = self.top.layout()
        layout.read(str(Path(os.environ["PDK_ROOT"]) / "TR-1um/STDLIB/LogicCells/gds/DFFS.gds"))
        row = layout.create_cell("ROW")
        row.insert(pya.CellInstArray(layout.cell("DFFS").cell_index(), pya.Trans(),
                                     pya.Vector(120000, 0), pya.Vector(), 2, 1))
        for i in range(8):
            self.top.insert(pya.CellInstArray(row.cell_index(), pya.Trans(0, bool(i % 2), 50000, 160000*i)))
        index = layout.find_layer(*editor.LAYERS["M1"])
        editor.put(self.top, "B", {"M1": pya.Region(B(9000, 5000, 15000, 9000))})
        # The bounding box of this merged extension reaches the trial window
        # even though neither of its original pieces intersects that window.
        editor.put(self.top, "A", {"M1": pya.Region(B(-15000, 5000, -9000, 9000))})
        self.top.shapes(index).insert(B(-9000, 6000, -3000, 8000))
        gui.settle()
        self.ed.refresh()
        before = self.state()
        baseline = stock_draw.PasteBaseline()
        scratch = pya.Shapes()
        for x, rule in ((0, None), (4700, "M1.S1"), (12000, "SHORT")):
            shape = scratch.insert(B(x-3000, -2000, x+3000, 2000))
            shape.set_property(editor.NET, editor.PREFIX + "A")
            faults = self.compare_window(index, shape, baseline, required=True)
            self.assertEqual(faults[0].rule if faults else None, rule)
        self.assertEqual(self.state(), before)
        for mode in editor.MODES:
            panel.mode.currentText = mode
            self.compare_pads(baseline, "A", 2000, [])
            self.compare_pads(baseline, "A", 10000, ["SHORT", "SHORT"])
        self.assertIsNotNone(baseline.verified)
        # A property change preceding the geometry notification must prevent
        # reuse, even though every conductor still has the same coordinates.
        next(self.top.shapes(index).each()).set_property(editor.NET, editor.PREFIX + "OTHER")
        self.assertFalse(baseline.matches(self.ed))
        self.assertIsNone(baseline.verified)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PastePreview)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Paste preview failed")
