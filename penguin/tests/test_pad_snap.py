# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic offscreen Qt events at TR-1um pad boundaries."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, gap_snap, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from test_drawing_boundaries import compare

B, R = pya.Box, pya.Region
window, panel, hooks = gui.window, ui.panel, stock_preview.hooks


class Witness(pya.EditorHooks):
    def create_shape(self, shape, view_trans):
        self.preview = shape.polygon.dup()


witness = Witness()
witness.register("penguin.test-pad-snap")


class PadSnap(unittest.TestCase):
    mouse, mode, state = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.state

    @classmethod
    def setUpClass(cls):
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise RuntimeError("Requires Qt offscreen")
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="pad-snap-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()
        # The corrections of the native tool. test_path_keepout covers the pad for Path on M1 and M2 (#294).
        hooks.steer.on = False

    def fixture(self, layer="M1", *, enclosure=False, lead=False, island=False, cut_shift=0, tether=False,
                corner=None, ordinary=False, rival=False):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        self.top = ly.create_cell("PAD_SNAP")
        cv.cell = self.top
        self.shapes = self.top.shapes(ly.layer(*editor.LAYERS[layer]))
        for k, b in (("PO", B(0, 0, 80000, 80000)), ("V1", B(10000, 10000, 70000, 70000).moved(cut_shift, 0))):
            self.top.shapes(ly.layer(*editor.LAYERS[k])).insert(b)
        for k in ("M1", "M2"):
            edge = (87000 if enclosure and k == layer else 85000) + max(0, cut_shift)
            editor.put(self.top, "PAD", {k: R(B(-5000 + min(0, cut_shift), -5000, edge, 85000))})
        if corner is not None:
            if ordinary:
                self.top.clear()
                editor.put(self.top, "PAD", {layer: R(B(85000, 85000, 92200, 94600))})
            editor.put(self.top, "A", {layer: R(B(102000, 96200, 108000, 104200))})
            if tether:
                editor.put(self.top, "A", {layer: R(B(108000, 96200, 115000, 104200))})
            if rival:
                other = "M1" if layer == "M2" else "M2"
                editor.put(self.top, "B", {other: R(B(93500, 102000, 98000, 105000))})
            self.top.transform(corner)
        elif not enclosure and not lead:
            editor.put(self.top, "A", {layer: R(B(102000, 22000, 108000, 28000))})
        if tether and corner is None:
            editor.put(self.top, "A", {layer: R(B(108000, 22000, 115000, 28000))})
        if island:
            editor.put(self.top, "PAD", {layer: R(B(103000, 60000, 108000, 65000))})
        self.ed = panel.add_editor(self.view, self.top)
        self.view.zoom_box(pya.DBox(70, 15, 115, 65) if lead else pya.DBox(79, 18, 111, 32))
        if corner is not None:
            self.view.zoom_box((corner * B(79000, 87000, 111000, 106000)).to_dtype(ly.dbu))
        it = self.view.begin_layers()
        while not it.at_end():
            node = it.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS[layer]:
                self.view.current_layer = it
                break
            it.next()
        self.assertFalse(it.at_end())
        for key, value in (("edit-grid", "0.05"), ("edit-snap-to-objects", "false"),
                           ("edit-path-width", "3"), ("combine-mode", "add"),
                           ("edit-path-ext-type", "flush"), ("edit-connect-angle-mode", "any")):
            self.view.set_config(key, value)
        panel.snap.checked = True
        panel.mode.currentText = "Enforce"
        panel.protected.checked = True
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.original = self.state()

    def finish(self, point, expected, double=False):
        self.mouse(*point, click=False)
        self.assertEqual(self.original, self.state())
        self.assertIn("snapped", panel.status.text, panel.status.text)
        self.assertFalse(hooks.faults)
        self.mouse(*point, double=double)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertIn(pya.Polygon(expected), [s.polygon for s in self.shapes.each()])
        self.assertFalse([v for v in editor.snapshot(self.top, None).report(True) if v.rule != "OPEN"])
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), self.original)
        window.cm_redo()
        self.assertEqual(self.state(), after)

    def corner_edit(self, tool, rot=0, mirror=False, *, ordinary=False, reject="", x=93.35, rival=False):
        t = pya.Trans(rot, mirror, 0, 0)
        self.fixture("M2" if mirror or ordinary else "M1", corner=t, ordinary=ordinary, rival=rival, tether=reject == "contact")

        def xy(a, b):
            p = t * pya.Point(round(a * 1000), round(b * 1000))
            return p.x / 1000, p.y / 1000

        if rival and tool in ("box", "path"):
            y = 96.2 if tool == "box" else 97.7
            ruler = pya.Annotation()
            ruler.p1 = pya.DPoint(*xy(93.5, y))
            ruler.p2 = pya.DPoint(*xy(98, y))
            ruler.outline = pya.Annotation.OutlineDiag
            self.view.insert_annotation(ruler)
        if reject == "disabled":
            panel.snap.checked = False
        if tool == "move":
            # Keep the combined pixel rounding of the two mouse positions
            # below half a 50 nm grid step, including portrait moves at 2×.
            self.view.zoom_box((t * B(91000, 94000, 107000, 106000)).to_dtype(self.ed.dbu))
            gui.settle()
            self.mode("select")
            self.mouse(*xy(105, 99))
        self.mode(tool)
        start, end, expected = {
            "box": ((104, 99.5), (x, 96.2), B(93400, 96200, 104000, 99500)),
            "path": ((104, 97.7), (x, 97.7), B(93400, 96200, 104000, 99200)),
            "move": ((105, 99), (x + 3, 99), B(93400, 96200, 99400, 104200)),
            "partial": ((102, 99), (x, 99), B(93400, 96200, 108000, 104200)),
        }[tool]
        self.mouse(*xy(*start))
        point = xy(*end)
        if reject:
            self.mouse(*point, click=False)
            self.assertNotIn("snapped", panel.status.text)
            self.mouse(*point)
            self.assertTrue(self.ed.guard.vetoed)
            self.assertEqual(self.original, self.state())
        else:
            if rival:
                if x >= 93.4:
                    expected.left = 93500
                self.mouse(*point, click=False)
                if tool == "partial":
                    preview, = hooks.move.final[2].values()
                else:
                    preview = witness.preview
                self.assertEqual(preview, pya.Polygon(t * expected), panel.status.text)
            self.finish(point, t * expected, tool == "path")
            if not ordinary and not rival:
                raw = B(93350, 96200, expected.right, expected.top)
                self.collect("M2" if mirror else "M1", t * expected, t * raw)

    def collect(self, layer, corrected, raw):
        # Tile the Redo geometry and its one-step-short control into two GDS files.
        shift = pya.Vector(self.count * 300000, 0)
        self.count += 1
        for k in ("PO", "V1", "M1", "M2"):
            shapes = self.top.shapes(self.top.layout().find_layer(*editor.LAYERS[k]))
            for shape in shapes.each():
                if shape.is_text():
                    continue
                poly = shape.polygon
                self.final.append((k, poly.moved(shift)))
                if k == layer and shape.bbox() == corrected:
                    poly = pya.Polygon(raw)
                self.raw.append((k, poly.moved(shift)))

    def test_corner(self):
        self.final, self.raw, self.count = [], [], 0
        for tool in ("box", "path", "move", "partial"):
            for rot in range(4):
                for mirror in (False, True):
                    with self.subTest(tool=tool, rot=rot, mirror=mirror):
                        self.corner_edit(tool, rot, mirror)
                    self.doCleanups()
        for name, shapes in (("corrected", self.final), ("raw", self.raw)):
            out = Path(tempfile.mkdtemp(prefix=f"corner-{name}-", dir=os.environ.get("PENGUIN_RESULTS")))
            local, official = compare(out, shapes)
            # Two edge pairs per illegal corner, half on each layer.
            expected = ["M1P.M1", "M2P.M2"] * 32 if name == "raw" else []
            self.assertCountEqual(local, expected, out)
            self.assertCountEqual(official, expected, out)

    def test_rival(self):
        # A farther visible parallel edge or ruler should still attract an
        # already legal pointer, but must not outrank the first legal grid step.
        for tool in ("partial", "box", "path"):
            for rot, mirror in ((0, True), (1, False)):
                for x in (93.35, 93.45):
                    with self.subTest(tool=tool, rot=rot, mirror=mirror, x=x):
                        self.corner_edit(tool, rot, mirror, x=x, rival=True)
                    self.doCleanups()

    def test_rival_cycle(self):
        self.fixture(corner=pya.Trans(), rival=True)
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = pya.DPoint(93.5, 96.2), pya.DPoint(98, 96.2)
        self.view.insert_annotation(ruler)
        gui.settle()
        self.mode("box")
        self.mouse(104, 99.5)  # Away from the center line y=100.2 of A.
        # A previously selected guide must yield to the nearest repair.
        for x, left in ((93.45, 93500), (93.35, 93400)):
            self.mouse(x, 96.2, click=False)
            self.assertEqual(witness.preview.bbox().left, left, panel.status.text)
        gui.StockGui.key(self, pya.Qt.Key_N)
        self.assertEqual(witness.preview.bbox(), B(93350, 96250, 104000, 99500))
        gui.StockGui.key(self, pya.Qt.Key_N)
        self.assertIn("Ruler", panel.status.text)
        self.assertEqual(witness.preview.bbox().left, 93500)
        gui.StockGui.key(self, pya.Qt.Key_T)
        self.assertIn("Tracking", panel.status.text)
        for event, x in ((pya.QEvent.KeyPress, 93350), (pya.QEvent.KeyRelease, 93500)):
            gui.ctrl(self.canvas, event == pya.QEvent.KeyPress)
            self.assertEqual(witness.preview.bbox().left, x, panel.status.text)
        self.finish((93.35, 96.2), B(93500, 96200, 104000, 99500))

    def test_ordinary_corner(self):
        self.corner_edit("move", ordinary=True)

    def test_corner_contact(self):
        self.corner_edit("move", reject="contact")

    def test_corner_disabled(self):
        self.corner_edit("box", reject="disabled")

    def test_corner_distant(self):
        self.corner_edit("box", reject="distance", x=92)

    def test_straight_rival(self):
        self.final, self.raw, self.count = [], [], 0
        rules = []
        for tool in ("box", "path", "polygon", "move", "partial"):
            for ordinary in (False, True):
                with self.subTest(tool=tool, ordinary=ordinary):
                    # Swap layers for the rotated and reflected ordinary wire.
                    layer = "M2" if (tool == "path") != ordinary else "M1"
                    self.straight_edit(tool, layer, ordinary)
                    rules.append(layer + (".S1" if ordinary else "P." + layer))
                self.doCleanups()
        for name, shapes in (("corrected", self.final), ("raw", self.raw)):
            out = Path(tempfile.mkdtemp(prefix=f"straight-{name}-", dir=os.environ.get("PENGUIN_RESULTS")))
            local, official = compare(out, shapes)
            expected = rules if name == "raw" else []
            self.assertCountEqual(local, expected, out)
            # The original deck also emits the parallel-edge ER markers.
            extra = ["ER0045"] * expected.count("M1.S1") + ["ER0047"] * expected.count("M2.S1")
            self.assertCountEqual(official, expected + extra, out)

    def straight_edit(self, tool, layer, ordinary):
        self.fixture(layer)
        t = pya.Trans(1, True, 0, 0) if ordinary else pya.Trans()
        if ordinary:
            self.top.clear()
            right = 97600 if layer == "M1" else 97000
            editor.put(self.top, "B", {layer: R(B(91000, 22000, right, 28000))})
            editor.put(self.top, "A", {layer: R(B(102000, 22000, 108000, 28000))})
        if tool == "partial":
            other = "M1" if layer == "M2" else "M2"
            editor.put(self.top, "C", {other: R(B(99100, 29000, 104000, 32000))})
        self.top.transform(t)
        self.view.zoom_box((t * B(79000, 18000, 111000, 32000)).to_dtype(.001))
        self.ed.refresh()

        def xy(x, y):
            p = t * pya.Point(round(x * 1000), round(y * 1000))
            return p.x / 1000, p.y / 1000

        lo, hi = (23.5, 26.5) if layer == "M2" or tool == "path" else (24, 26)
        y = hi if tool in ("box", "polygon") else 25
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = pya.DPoint(*xy(99.1, y)), pya.DPoint(*xy(101, y))
        ruler.outline = pya.Annotation.OutlineDiag
        self.view.insert_annotation(ruler)
        gui.settle()
        self.original = self.state()
        if tool == "move":
            self.mode("select")
            self.mouse(*xy(105, 25))
        if tool == "polygon":
            self.view.set_config("edit-connect-angle-mode", "ortho")
        self.mode(tool)
        if tool == "polygon":
            self.mouse(*xy(104, lo))
        start = {"partial": 102, "move": 105}.get(tool, 104)
        self.mouse(*xy(start, lo if tool == "box" else y))
        point = xy(101.95 if tool == "move" else 98.95, y)
        expected = B(99000, round(lo * 1000), 104000, round(hi * 1000))
        if tool in ("move", "partial"):
            expected = B(99000, 22000, 105000 if tool == "move" else 108000, 28000)
        elif tool in ("box", "path"):
            # First acquire the farther ruler on legal input, then cross the limit.
            self.mouse(*xy(99.05, y), click=False)
            self.assertEqual(witness.preview.bbox(), t * B(99100, expected.bottom, 104000, expected.top))
        self.mouse(*point, click=False)
        if tool in ("move", "partial"):
            preview, = hooks.move.final[2].values()
        else:
            preview = witness.preview
        self.assertEqual(preview, pya.Polygon(t * expected), panel.status.text)
        self.finish(point, t * expected, tool in ("path", "polygon"))
        raw = B(98950, expected.bottom, expected.right - (50 if tool == "move" else 0), expected.top)
        self.collect(layer, t * expected, t * raw)

    def test_straight_cycle(self):
        self.fixture()
        ruler = pya.Annotation()
        ruler.p1, ruler.p2 = pya.DPoint(99.1, 26), pya.DPoint(101, 26)
        self.view.insert_annotation(ruler)
        gui.settle()
        self.mode("box")
        self.mouse(104, 24)
        self.mouse(98.95, 26, click=False)
        self.assertEqual(witness.preview.bbox().left, 99000)
        gui.StockGui.key(self, pya.Qt.Key_N)
        self.assertIn("Ruler", panel.status.text)
        self.assertEqual(witness.preview.bbox().left, 99100)
        self.finish((98.95, 26), B(99100, 24000, 104000, 26000))

    def test_box(self):
        self.fixture()
        self.mode("box")
        self.mouse(104, 24)
        for x in (99.05, 99):
            self.mouse(x, 26, click=False)
            self.assertFalse(hooks.faults, panel.status.text)
            self.assertEqual(self.original, self.state())
        self.finish((98.95, 26), B(99000, 24000, 104000, 26000))

    def test_legal_box(self):
        self.fixture()
        self.mode("box")
        self.mouse(104, 24)
        self.mouse(99.05, 26, click=False)
        self.assertNotIn("snapped", panel.status.text)
        self.assertFalse(hooks.faults)
        self.mouse(99.05, 26)
        self.assertIn(B(99050, 24000, 104000, 26000), [s.bbox() for s in self.shapes.each()])
        window.cm_undo()
        self.assertEqual(self.state(), self.original)

    def test_path(self):
        self.fixture("M2")
        self.mode("path")
        self.mouse(104, 25)
        self.finish((98.95, 25), B(99000, 23500, 104000, 26500), True)

    def test_deliberate_same_net_edge(self):
        self.fixture()
        editor.put(self.top, "A", {"M1": R(B(113000, 22000, 119000, 28000))})
        self.view.zoom_box(pya.DBox(98, 18, 122, 32))
        self.ed.refresh()
        gui.settle()
        self.original = self.state()
        self.mode("path")
        self.mouse(107.95, 24, click=False)
        self.assertNotIn("Edge M1", panel.status.text)  # A start inside metal is not pulled to its edge (#271).
        self.mouse(107.95, 24)
        self.mouse(112.95, 24, click=False)
        self.assertIn("Edge M1 snapped", panel.status.text)
        expected = B(107950, 22500, 113000, 25500)
        self.assertEqual(witness.preview, pya.Polygon(expected))
        self.finish((112.95, 24), expected, True)
        self.assertFalse(editor.snapshot(self.top, None).report(True))

    def test_cycle_rulers_at_pad_limit(self):
        self.fixture()
        for x in (99, 99.2):
            ruler = pya.Annotation()
            ruler.p1, ruler.p2 = pya.DPoint(x, 26), pya.DPoint(x, 32)
            self.view.insert_annotation(ruler)
        gui.settle()
        self.mode("box")
        self.mouse(104, 24)
        self.mouse(99.05, 26, click=False)
        self.assertEqual(witness.preview.bbox().left, 99000, panel.status.text)
        gui.StockGui.key(self, pya.Qt.Key_N)
        self.assertEqual(witness.preview.bbox().left, 99200, panel.status.text)
        self.assertIn("Ruler", panel.status.text)
        for event, x in ((pya.QEvent.KeyPress, 99050), (pya.QEvent.KeyRelease, 99200)):
            gui.ctrl(self.canvas, event == pya.QEvent.KeyPress)
            self.assertEqual(witness.preview.bbox().left, x, panel.status.text)
        self.finish((99.05, 26), B(99200, 24000, 104000, 26000))

    def group_move(self, tether=False):
        self.fixture(tether=tether)
        editor.put(self.top, "A", {"M1": R(B(102100, 32000, 108100, 38000))})
        self.view.zoom_box(pya.DBox(90, 18, 120, 42))
        self.ed.refresh()
        gui.settle()
        self.original = self.state()
        self.mode("select")
        self.mouse(105, 25)
        first, = self.view.object_selection
        self.mouse(105, 35)
        second, = self.view.object_selection
        self.view.object_selection = [first, second]
        self.mode("move")
        self.mouse(105, 25)
        self.mouse(101.95, 25, click=False)
        self.assertEqual(self.original, self.state())

    def test_shared_pad_move(self):
        self.group_move()
        self.assertIn("Shared Δx", panel.status.text)
        preview = [p.bbox() for p in hooks.move.final[2].values()]
        self.assertCountEqual(preview, [B(99000, 22000, 105000, 28000), B(99100, 32000, 105100, 38000)])
        self.finish((101.95, 25), preview[0])
        self.assertIn(preview[1], [s.bbox() for s in self.shapes.each()])

    def test_shared_pad_disconnect(self):
        self.group_move(tether=True)
        self.assertIn("No shared snap", panel.status.text)
        self.assertIn("M1P.M1", panel.status.text)
        self.mouse(101.95, 25)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.original, self.state())

    def test_move(self):
        self.fixture()
        self.mode("select")
        self.mouse(105, 25)
        self.mode("move")
        self.mouse(105, 25)
        self.finish((101.95, 25), B(99000, 22000, 105000, 28000))

    def test_partial(self):
        self.fixture("M2", enclosure=True)
        self.mode("partial")
        self.mouse(87, 25)
        self.finish((84.95, 25), B(-5000, -5000, 85000, 85000))

    def test_partial_cut_only(self):
        self.fixture(enclosure=True, cut_shift=2000)
        self.mode("partial")
        self.mouse(89, 25)
        self.finish((86.95, 25), B(-5000, -5000, 87000, 85000))

    def test_partial_opening_only(self):
        self.fixture(enclosure=True, cut_shift=-2000)
        self.mode("partial")
        self.mouse(87, 25)
        self.finish((84.95, 25), B(-7000, -5000, 85000, 85000))

    def test_no_silent_disconnect(self):
        self.fixture(tether=True)
        self.mode("select")
        self.mouse(105, 25)
        self.mode("move")
        self.mouse(105, 25)
        self.mouse(101.95, 25, click=False)
        self.assertNotIn("snapped", panel.status.text)
        self.assertIn("M1P.M1", panel.status.text)
        self.mouse(101.95, 25)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)

    def test_no_silent_join(self):
        self.fixture(lead=True, island=True)
        self.mode("box")
        panel.snap.checked = False
        self.addCleanup(setattr, panel.snap, "checked", True)
        self.mouse(83, 20)
        self.mouse(110, 59.95, click=False)
        self.assertNotIn("snapped", panel.status.text)
        self.assertIn("M1P.PE", {f.rule for f in hooks.faults})
        self.mouse(110, 59.95)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)

    def test_gap_to_own_net_joins(self):
        """#294: in the spacing gap to its own net the box joins, and says so."""
        self.fixture(lead=True, island=True)
        self.mode("box")
        self.mouse(83, 20)
        self.mouse(110, 59.95, click=False)
        self.assertIn(gap_snap.label(True) + " M1 snapped", panel.status.text)
        self.assertFalse(hooks.faults)
        self.mouse(110, 59.95)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        self.assertIn(B(83000, 20000, 110000, 60000), [s.bbox() for s in self.shapes.each()])
        self.assertFalse(editor.snapshot(self.top, None).violations_since(self.ed.base, drc=True))

    def test_snap_disabled(self):
        self.fixture()
        panel.snap.checked = False
        self.mode("box")
        self.mouse(104, 24)
        self.mouse(98.95, 26, click=False)
        self.assertIn("M1P.M1", panel.status.text)
        self.assertIn("13.95 < 14", panel.status.text)
        self.mouse(98.95, 26)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.original)

    def test_lead(self):
        self.fixture(lead=True)
        self.mode("box")
        self.mouse(83, 20)
        self.finish((110, 59.95), B(83000, 20000, 110000, 60000))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PadSnap)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Pad snap failed")
