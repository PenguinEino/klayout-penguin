# SPDX-License-Identifier: GPL-3.0-or-later
"""#190 Snap for cuts and for the placement of Instances, offscreen Qt events.

Synthetic TR-1um shapes. Every committed result also goes through the official
DRC deck, next to the same shape one grid step beyond the boundary.
"""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

import pya
from penguin import editor, landmarks, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shards
import test_stock_gui as gui
from test_drawing_boundaries import compare
from test_snap_scenes import marks

# These checks read the aids that are off by default.
ui.panel.details.checked = True

app, window, qt = gui.app, gui.window, gui.qt
panel, hooks = ui.panel, stock_preview.hooks
P, B, R, T = pya.Point, pya.Box, pya.Region, pya.Trans


class Witness(pya.EditorHooks):
    box = None

    def create_shape(self, shape, view_trans):
        self.box = shape.bbox()

    def create_instance(self, instance, view_trans):
        self.array = instance.cell_inst


spy = Witness()
spy.register("penguin.test-snap-layers")


class SnapLayers(unittest.TestCase):
    mouse, mode, key = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.key

    @classmethod
    def setUpClass(cls):
        if os.environ.get("PENGUIN_RESULTS"):
            gui.results = Path(tempfile.mkdtemp(prefix="snap-layers-", dir=os.environ["PENGUIN_RESULTS"]))
        gui.StockGui.setUpClass()

    def start(self, shapes, layer="M1", view=pya.DBox(-10, -6, 10, 6), child=(), rest=()):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        self.ly = cv.layout()
        self.top = self.ly.create_cell("SNAP_LAYERS")
        cv.cell = self.top
        for net, name, box in shapes:
            if net:
                editor.put(self.top, net, {name: R(box)})
            else:
                table = editor.LABELS if isinstance(box, pya.Text) else editor.LAYERS
                self.top.shapes(self.ly.layer(*table[name])).insert(box)
        if child:
            cell = self.ly.create_cell("CHILD")
            for name, item in child:
                table = editor.LABELS if isinstance(item, pya.Text) else editor.LAYERS
                cell.shapes(self.ly.layer(*table[name])).insert(item)
        self.index = self.ly.layer(*editor.LAYERS[layer])
        found = {v.rule for v in editor.snapshot(self.top, None).report(True)}
        self.assertLessEqual(found, {"OPEN", *rest})
        self.ed = panel.add_editor(self.view, self.top)
        self.view.add_missing_layers()
        self.view.max_hier()
        self.view.zoom_box(view)
        node = self.view.begin_layers()
        while not node.at_end() and node.current().layer_index() != self.index:
            node.next()
        self.assertFalse(node.at_end())
        self.view.current_layer = node
        for key, value in (("edit-grid", "0.05"), ("edit-snap-to-objects", "false"), ("combine-mode", "add"),
                           ("edit-connect-angle-mode", "any"), ("edit-move-angle-mode", "any"),
                           ("edit-inst-lib-name", ""), ("edit-inst-cell-name", "CHILD"),
                           ("edit-inst-pcell-parameters", ""), ("edit-inst-array", "false"),
                           ("edit-inst-place-origin", "true"), ("edit-inst-angle", "0"),
                           ("edit-inst-mirror", "false"), ("edit-inst-scale", "1")):
            self.view.set_config(key, value)
        panel.mode.currentText = "Enforce"
        panel.protected.checked = panel.snap.checked = True
        gui.settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.tol = 10 * landmarks.pixel_size(self.ed)

    def state(self):
        return [sorted(map(str, self.top.shapes(i).each())) for i in self.ly.layer_indices()] + sorted(
            str(i.cell_inst) for i in self.top.each_inst())

    def hover(self, x, y):
        before = self.state()
        self.mouse(x, y, click=False)
        self.assertEqual(self.state(), before)
        return panel.status.text

    def boxes(self):
        return [s.bbox() for s in self.top.shapes(self.index).each()]

    def official(self, expected, replace=None, rest=()):
        """Compare the whole layout, optionally with one replaced box.

        ``rest`` names what an unfinished device still misses.
        """
        shapes = []
        for name, spec in editor.LAYERS.items():
            index = self.ly.find_layer(*spec)
            if index is None:
                continue
            for poly in R(self.top.begin_shapes_rec(index)).each():
                if replace and index == self.index and poly.bbox() == replace[0]:
                    poly = pya.Polygon(replace[1])
                shapes.append((name, poly))
        # The deck needs the top metal pin of the gate.
        pins = self.ly.find_layer(*editor.LABELS["M2"])
        if pins is not None:
            shapes += [("M2", s.text) for s in self.top.shapes(pins).each()]
        out = Path(tempfile.mkdtemp(prefix="layers-", dir=os.environ.get("PENGUIN_RESULTS")))
        local, official = compare(out, shapes)
        for found in (local, official):
            if expected:
                self.assertIn(expected, found)
                self.assertNotIn(expected, rest)
            else:
                self.assertLessEqual(set(found), set(rest))

    def committed(self, before):
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        after = self.state()
        self.assertNotEqual(after, before)
        window.cm_undo()
        self.assertEqual(self.state(), before)
        window.cm_redo()
        self.assertEqual(self.state(), after)

    # Cuts

    VIA = (("A", "M1", B(-5000, -3000, 5000, 3000)), ("A", "M2", B(-4000, -4000, 6000, 4000)))

    def test_via_enclosure_and_size(self):
        self.start(self.VIA, "V1")
        self.mode("box")
        # Both metals enclose by 1 µm: M2 on the left, M1 at the bottom.
        status = self.hover(-2.9, -1.9)
        self.assertIn("M2.V1 1 µm X", status)
        self.assertIn("V1.M1 1 µm Y", status)
        before = self.state()
        self.mouse(-2.9, -1.9)
        status = self.hover(-1.5, -.7)
        self.assertEqual(spy.box, B(-3000, -2000, -1600, -600), status)
        self.assertFalse(hooks.faults, status)
        self.mouse(-1.5, -.7)
        self.committed(before)
        box, = self.boxes()
        self.assertEqual(box, B(-3000, -2000, -1600, -600))
        self.official(None)
        self.official("V1.M1", (box, box.moved(0, -50)))
        self.official("M2.V1", (box, box.moved(-50, 0)))

    def test_via_space(self):
        self.start((*self.VIA, (None, "V1", B(-3000, -2000, -1600, -600))), "V1")
        self.mode("box")
        # 0.1 µm inside V1.S1, on the center line of nothing.
        status = self.hover(-.2, -1.9)
        self.assertIn("V1.S1 1.5 µm X", status)
        before = self.state()
        self.mouse(-.2, -1.9)
        self.hover(1.2, -.7)
        self.mouse(1.2, -.7)
        self.committed(before)
        box = max(self.boxes(), key=lambda b: b.left)
        self.assertEqual(box, B(-100, -2000, 1300, -600))
        self.official(None)
        self.official("V1.S1", (box, box.moved(-50, 0)))

    def test_via_move(self):
        self.start((*self.VIA, (None, "V1", B(-700, -700, 700, 700))), "V1")
        self.mode("select")
        self.view.set_config("search-range", "1")
        path = pya.ObjectInstPath()
        path.cv_index, path.top, path.layer = 0, self.top.cell_index(), self.index
        path.shape = next(self.top.shapes(self.index).each())
        self.view.object_selection = [path]
        self.mode("move")
        self.mouse(0, 0)
        # 0.1 µm outside the right boundary (M1 at 5, enclosure 1 µm).
        status = self.hover(3.4, .8)
        moved, = hooks.move.final[2].values()
        self.assertEqual(moved.bbox().right, 4000, status)
        self.assertFalse(hooks.faults, status)
        self.assertIn("V1.M1 1 µm X", status)
        self.assertIn("M1–V1 1", marks())
        before = self.state()
        self.mouse(3.4, .8)
        self.committed(before)
        box, = self.boxes()
        self.assertEqual(box.right, 4000)
        self.official(None)
        self.official("V1.M1", (box, box.moved(50, 0)))

    # A contact, a via and a top metal pin keep GC from being a floating gate.
    CONTACT = (("A", "M1", B(-5000, -3000, 12000, 3000)), ("A", "GC", B(-4000, -4000, 6000, 4000)),
               (None, "CO", B(3000, 1000, 4000, 2000)), (None, "V1", B(8000, -700, 9400, 700)),
               ("A", "M2", B(6500, -2000, 11000, 2000)), (None, "M2", pya.Text("A", 10000, 0)))

    def test_contact_draw_and_stretch(self):
        self.start(self.CONTACT, "CO")
        self.mode("box")
        status = self.hover(-3.1, -2.1)
        self.assertIn("CO.GC 0.8 µm X", status)
        self.assertIn("M1.CO 0.8 µm Y", status)
        before = self.state()
        self.mouse(-3.1, -2.1)
        self.hover(-2.1, -1.1)
        self.mouse(-2.1, -1.1)
        self.committed(before)
        box = min(self.boxes(), key=lambda b: b.left)
        self.assertEqual(box, B(-3200, -2200, -2200, -1200), panel.status.text)
        self.official(None)
        self.official("CO.GC", (box, box.moved(-50, 0)))
        # Stretch the other contact beyond the M1 enclosure.
        self.key(qt.Key_Escape)
        self.mode("partial")
        self.mouse(3.5, 2)
        status = self.hover(3.5, 2.3)
        self.assertFalse(hooks.faults, status)
        self.assertIn("M1.CO 0.8 µm Y", status)
        self.assertEqual(marks(), "CO–M1 0.8")
        before = self.state()
        self.mouse(3.5, 2.3)
        self.committed(before)
        box = max(self.boxes(), key=lambda b: b.left)
        self.assertEqual(box, B(3000, 1000, 4000, 2200))
        self.official(None)
        self.official("M1.CO", (box, B(3000, 1000, 4000, 2250)))

    def test_no_candidate_and_off(self):
        self.start(self.VIA, "V1")
        self.mode("box")
        self.mouse(.5, -.55)
        self.hover(1.0, -.05)  # Neither 1.4 µm nor any line is near.
        self.assertNotIn("snapped", panel.status.text)
        free = spy.box
        panel.snap.checked = False
        self.hover(1.05, -.05)
        self.hover(1.0, -.05)
        self.assertEqual(spy.box, free)
        self.hover(1.8, .75)
        self.assertNotEqual(spy.box.width(), 1400)
        self.key(qt.Key_Escape)

    # Device layers. Every box starts 0.1 µm beyond the boundary.

    WELL = (None, "WN", B(0, 0, 80000, 80000))
    # What a lone AR, AC, GR or PO still misses until the device is complete.
    REST = {"AC.R1", "ERCSIO16", "Warning", "GC.R1", "RR.SZ", "AR.XY", "AR.L1", "AR.GC", "RS.SZ", "GR.L1", "GA.CO", "EXT.RR",
            "[EXT] Invalid RR. Check CO enclosure.",
            "PO.Z2", "PO.Z3", "M1P.PE"}

    @shards.split
    def test_device_box(self):
        resistor = (None, "AR", B(20000, 20000, 60000, 30000))
        plate = (None, "AC", B(20000, 20000, 60000, 60000))
        for name, shapes, layer, start, corner, end, text, rule, rest in shards.part((
                ("AN-AP", [(None, "AP", B(0, 0, 5000, 5000))], "AN", (7.7, .5), (7800, None), (13, 6),
                 "AN.AP 2.8 µm X", "DN.AP", ()),
                ("AP-WN", [self.WELL], "AP", (6.9, 6.9), (7000, 7000), (15, 15), "AP.WN 7 µm", "AP.WN", ()),
                ("AN-WN", [self.WELL], "AN", (4.9, 4.9), (5000, 5000), (15, 15), "AN.WN 5 µm", "AN.WN", ()),
                ("AN outside", [self.WELL], "AN", (89.9, 3), (90000, None), (97, 10), "WN.AN 10 µm X", "WN.AN", ()),
                ("WN-WN", [self.WELL], "WN", (91.9, 3), (92000, None), (110, 20), "WN.S7 12 µm X", "WN.S7", ()),
                ("WN-WR", [self.WELL, resistor], "WN", (89.4, 3), (89500, None), (110, 20),
                 "WN.S2 9.5 µm X", "WN.S2", self.REST),
                ("WN-WC", [self.WELL, plate], "WN", (91.9, 3), (92000, None), (110, 20),
                 "WN.S3 12 µm X", "WN.S3", self.REST),
                ("AC-WN", [self.WELL], "AC", (7.9, 7.9), (8000, 8000), (50, 50), "AC.WC 8 µm", "AC.WC", self.REST),
                ("GR-AN", [(None, "AN", B(0, 0, 5000, 5000))], "GR", (7.7, .5), (7800, None), (35, 5),
                 "GR.AN 2.8 µm X", "GR.AN", self.REST))):
            with self.subTest(name):
                around = pya.DBox(start[0] - 15, start[1] - 10, start[0] + 45, start[1] + 48)
                self.start(shapes, layer, around, rest=rest)
                self.mode("box")
                old = self.boxes()
                self.assertIn(text, self.hover(*start))
                self.mouse(*start)
                before = self.state()
                status = self.hover(*end)
                self.assertFalse([f for f in hooks.faults if not f.later], status)
                self.mouse(*end)
                self.committed(before)
                box, = [b for b in self.boxes() if b not in old]
                for value, want in zip((box.left, box.bottom), corner):
                    if want is not None:
                        self.assertEqual(value, want)
                self.official(None, rest=rest)
                self.official(rule, (box, box.moved(-50, 0)), rest)
            self.doCleanups()

    PMOS = (None, "AP", B(0, 0, 10000, 6000))
    NMOS = (None, "AN", B(30000, 0, 36000, 6000)), (None, "GC", B(32000, -1000, 33000, 7000))
    TAP = (None, "AN", B(20000, 0, 26000, 6000))

    def test_box_scenes(self):
        """Each side rests where all rules hold, also while the other one is still on its way, and shows the distance."""
        away = 7.1, 7.3  # Beside each place and line of these scenes.
        gate_start = (30, 0)
        for name, shapes, layer, start, rows in (
                ("well around an active area", [self.PMOS], "WN", (-6.8, -7.2), (
                    (16.7, 12.8, 17, 13, "WN–AP 7 WN–AP 7"),
                    (17.3, 13.2, 17, 13, "WN–AP 7 WN–AP 7"),
                    (17.3, 4, 17, None, "WN–AP 7"),  # The upper side still crosses it.
                    (10.5, 13.2, None, 13, "WN–AP 7"),
                    (14, 10, None, None, ""))),
                # 7 µm around the first one is not enough for the second one.
                ("well around two", [self.PMOS, (None, "AP", B(14000, 0, 24000, 6000))], "WN", (-7, -7), (
                    (17.1, 12.8, None, 13, "WN–AP 7"),
                    (30.8, 13.2, 31, 13, "WN–AP 7 WN–AP 7"))),
                ("well with a tap", [self.PMOS, self.TAP], "WN", (-7, -7), (
                    (17.1, 10, None, None, ""),  # Too close to the tap, which is outside then.
                    (31.2, 13.1, 31, 13, "WN–AN 5 WN–AP 7"))),
                ("well beside an NMOS", [self.PMOS, *self.NMOS], "WN", (-7, -7), (
                    (16.8, 13.2, 17, 13, "WN–AP 7 WN–AP 7"),
                    (20.2, 13.2, 20, 13, "WN–AN 10 WN–AP 7"),
                    (41.1, 13.2, None, None, ""))),  # It never belongs into the well.
                ("active area in a well", [(None, "WN", B(-20000, -20000, 13000, 13000))], "AP", (-9, -9), (
                    (6.2, 5.8, 6, 6, "WN–AP 7 WN–AP 7"),
                    (-5.5, 0, -5.4, None, "3.6"),  # The least width of a diode. 1.4 is only enough for a tap.
                    (-7.7, 0, None, None, ""),
                    (0, 0, None, None, ""))),
                ("tap in a well", [(None, "WN", B(-20000, -20000, 13000, 13000))], "AN", (-9, -9), (
                    (-7.7, 0, -7.6, None, "1.4"),
                    (-5.5, 0, None, None, ""))),
                ("tap outside", [], "AP", (-9, -9), (
                    (-7.7, 0, -7.6, None, "1.4"),
                    (-5.5, 0, None, None, ""))),
                ("active area over a gate", [(None, "GC", B(32000, -1000, 33000, 7000))], "AN", gate_start, (
                    (33.7, 1.5, None, 1.4, "1.4"),  # An NMOS.
                    (31.5, 3.5, None, 3.6, "3.6"))),  # Not yet.
                # A new active area has no gate, so it is a diode. AN.S1 alone would be 1.4.
                ("active area beside an NMOS", self.NMOS, "AN", (15, -8), (
                    (27.3, 1.7, 27.2, None, "2.8"),
                    (28.5, 1.7, None, None, "")))):
            with self.subTest(name):
                # Both heights over the gate are measured from the first click.
                # Keep a logical pixel below one grid step there at either scale.
                view = pya.DBox(24, -8, 44, 12) if start == gate_start else pya.DBox(-20, -20, 50, 35)
                self.start(shapes, layer, view, rest={"GC.ANT", "GC.EN", "GA.CO"})
                self.mode("box")
                status = self.hover(*start)
                if start == (-6.8, -7.2):
                    self.assertEqual(marks(), "WN–AP 7 WN–AP 7", status)
                    self.assertIn("(-7, -7) µm", status)
                self.mouse(*start)
                first, = hooks.area.points
                if start == gate_start:
                    self.assertEqual(first, P(30000, 0))
                for x, y, right, top, seen in rows:
                    self.hover(start[0] + away[0], start[1] + away[1])
                    self.assertEqual(marks(), "", panel.status.text)
                    status = self.hover(x, y)
                    self.assertEqual((spy.box.left, spy.box.bottom), (first.x, first.y), "the first corner has moved")
                    for got, want, raw in ((spy.box.right, right, x), (spy.box.top, top, y)):
                        self.assertAlmostEqual(got / 1000, raw if want is None else want, delta=.051 if want is None else 1e-9, msg=status)
                    self.assertEqual(marks(), seen, status)
                self.key(qt.Key_Escape)
                self.assertEqual(marks(), "")
            self.doCleanups()

    def test_well_is_official(self):
        """The well of the first scene, and one grid step less."""
        rest = {"DP.W1", "DP.AP", "GA.BG", "GC.ANT", "Warning", "AP.CO", "WN.AN"}
        self.start([self.PMOS], "WN", pya.DBox(-20, -20, 50, 35))
        self.mode("box")
        self.mouse(-6.8, -7.2)
        self.hover(16.7, 12.8)
        self.mouse(16.7, 12.8)
        box, = self.boxes()
        self.assertEqual(box, B(-7000, -7000, 17000, 13000))
        self.official(None, rest=rest)
        for less in (B(-7000, -7000, 16950, 13000), B(-7000, -7000, 17000, 12950), B(-6950, -7000, 17000, 13000)):
            self.official("AP.WN", (box, less), rest)

    def test_polygon_scenes(self):
        """The vertices of a well as a Polygon, with every one some pixels beside its place."""
        for angle in ("ortho", "any"):
            with self.subTest(angle):
                self.start([self.PMOS], "WN", pya.DBox(-20, -20, 40, 30))
                self.view.set_config("edit-connect-angle-mode", angle)
                self.mode("polygon")
                for x, y in ((-6.8, -7.2), (17.3, -6.9), (16.8, 12.7), (-6.7, 13.2)):
                    self.hover(x + 2, y + 2)
                    self.hover(x, y)
                    # The last orthogonal one closes the outline by itself.
                    self.assertEqual("WN–AP 7" in marks(), (angle, x) != ("ortho", -6.7), panel.status.text)
                    self.mouse(x, y)
                self.key(qt.Key_Return)
                gui.settle()
                box, = self.boxes()
                self.assertEqual(box, B(-7000, -7000, 17000, 13000), panel.status.text)
                self.key(qt.Key_Escape)
            self.doCleanups()

    def test_device_first_point(self):
        # A plain box is no legal AR or PO yet. The first point still snaps.
        octagon = lambda x: pya.Polygon([P(x, 11000), P(x, 19000), P(x+1000, 20000), P(49000, 20000),
                                         P(50000, 19000), P(50000, 11000), P(49000, 10000), P(x+1000, 10000)])
        for shapes, layer, start, text, rule, body in (
                ([self.WELL], "AR", (9.9, 9.9), "AR.WR 10 µm", "AR.WR", octagon),
                ([("A", "M1", B(0, 0, 30000, 30000))], "PO", (4.9, 4.9), "M1.PO 5 µm", "M1.PO",
                 lambda x: pya.Polygon(B(x, 5000, 17000, 17000)))):
            with self.subTest(layer):
                self.start(shapes, layer, pya.DBox(-5, -5, 40, 30))
                self.mode("box")
                at = round(start[0] + .1)
                status = self.hover(*start)
                self.assertIn(text, status)
                self.assertIn(f"({at}, {at}) µm", status)
                for x, expected in ((1000 * at, None), (1000 * at - 50, rule)):
                    self.top.shapes(self.index).insert(body(x))
                    self.official(expected, rest=self.REST)
                    self.top.shapes(self.index).clear()
            self.doCleanups()

    def test_device_move_and_stretch(self):
        self.start([self.WELL, (None, "AP", B(20000, 20000, 30000, 30000))], "AP", pya.DBox(50, 0, 90, 40))
        self.view.zoom_box(pya.DBox(15, 0, 95, 50))
        gui.settle()
        self.mode("select")
        path = pya.ObjectInstPath()
        path.cv_index, path.top, path.layer = 0, self.top.cell_index(), self.index
        path.shape = next(self.top.shapes(self.index).each())
        self.view.object_selection = [path]
        self.mode("move")
        self.mouse(25, 25)
        status = self.hover(68.1, 28)
        self.assertIn("AP.WN 7 µm X", status)
        self.assertIn("WN–AP 7", marks())
        before = self.state()
        self.mouse(68.1, 28)
        self.committed(before)
        box, = self.boxes()
        self.assertEqual(box.right, 73000)
        self.official(None)
        self.official("AP.WN", (box, box.moved(50, 0)))
        # Stretch the lower edge down to the enclosure.
        self.key(qt.Key_Escape)
        self.mode("partial")
        self.mouse(68, box.bottom / 1000)
        status = self.hover(68, 6.9)
        self.assertIn("AP.WN 7 µm Y", status)
        self.assertEqual(marks(), "WN–AP 7")
        before = self.state()
        self.mouse(68, 6.9)
        self.committed(before)
        box, = self.boxes()
        self.assertEqual((box.bottom, box.right), (7000, 73000))
        self.official(None)
        self.official("AP.WN", (box, B(box.left, 6950, box.right, box.top)))

    def test_own_old_position_is_no_limit(self):
        # 1.4 µm beside its old place would be AP.S1 of the shape itself.
        self.start([(None, "AP", B(0, 0, 5000, 5000))], "AP")
        self.mode("select")
        path = pya.ObjectInstPath()
        path.cv_index, path.top, path.layer = 0, self.top.cell_index(), self.index
        path.shape = next(self.top.shapes(self.index).each())
        self.view.object_selection = [path]
        self.mode("move")
        self.mouse(2.5, 2.5)
        status = self.hover(9, 4)
        self.assertNotIn("snapped", status)
        self.key(qt.Key_Escape)

    def test_device_without_candidate(self):
        self.start([self.WELL], "AN", pya.DBox(0, 0, 60, 40))
        self.mode("box")
        self.mouse(20, 15)
        self.hover(30.3, 24.6)
        self.assertNotIn("snapped", panel.status.text)
        self.assertLess(abs(spy.box.right - 30300) + abs(spy.box.top - 24600), 101)
        self.key(qt.Key_Escape)

    # Instances

    CHILD = (("M1", B(-1000, -500, 3000, 1700)), ("M1", pya.Text("IN", 0, 0)))
    OTHER = (("B", "M1", B(6000, 2000, 9000, 5000)),)  # Center (7.5, 3.5).

    def place(self, x, y):
        before = self.state()
        status = self.hover(x, y)
        array = spy.array.dup()
        self.mouse(x, y)
        self.key(qt.Key_Escape)
        self.committed(before)
        inst, = self.top.each_inst()
        self.assertEqual(str(inst.cell_inst), str(array))
        return status, inst

    def test_instance_edge(self):
        self.start(self.OTHER, child=self.CHILD)
        self.mode("instance")
        # Bottom edge at y - 0.5 meets B's bottom edge at 2.
        status, inst = self.place(-4, 2.4)
        self.assertEqual(inst.bbox().bottom, 2000, status)
        self.assertIn("Align Y", status)
        self.official(None)

    def test_instance_rotated_and_mirrored(self):
        for turn, mirror in ((1, False), (2, True), (3, True)):
            with self.subTest(turn=turn, mirror=mirror):
                self.start(self.OTHER, child=self.CHILD)
                self.view.set_config("edit-inst-angle", str(90 * turn))
                self.view.set_config("edit-inst-mirror", "true" if mirror else "false")
                self.mode("instance")
                shape = T(turn, mirror, 0, 0) * self.CHILD[0][1]
                # The upper edge almost meets B's upper edge.
                y = (5000 - shape.top) / 1000 + .1
                status, inst = self.place(2, y)
                self.assertEqual(inst.bbox().top, 5000, status)
                self.official(None)
            self.doCleanups()

    def test_instance_terminal(self):
        # The pin is neither an edge nor the center of its metal.
        self.start(self.OTHER, child=self.CHILD)
        self.mode("instance")
        status, inst = self.place(1, 3.6)
        self.assertEqual(inst.trans.disp.y, 3500, status)
        self.assertIn("Align Y", status)

    def test_instance_space(self):
        # The right edge would leave 1.3 µm. M1.S1 needs 1.4 µm.
        self.start(self.OTHER, child=self.CHILD)
        self.mode("instance")
        status, inst = self.place(1.7, 2.75)
        self.assertEqual(inst.bbox().right, 4600, status)
        self.assertIn("M1.S1 1.4 µm X", status)
        self.official(None)

    def test_instance_free_release_and_modes(self):
        self.start(self.OTHER, child=self.CHILD)
        self.mode("instance")
        status = self.hover(-4, -3)
        self.assertNotIn("snapped", status)
        at = spy.array.cplx_trans.disp
        self.assertLess(abs(at.x + 4000) + abs(at.y + 3000), 101)
        self.hover(-4, 2.4)
        self.assertEqual(spy.array.cplx_trans.disp.y, 2500)
        gui.ctrl(self.canvas, True)
        self.assertNotEqual(spy.array.cplx_trans.disp.y, 2500)
        gui.ctrl(self.canvas, False)
        self.assertEqual(spy.array.cplx_trans.disp.y, 2500)
        panel.mode.currentText = "Notify"
        self.hover(-4.05, 2.4)
        self.assertNotIn("snapped", panel.status.text)

    def test_instance_contact_is_kept(self):
        # The edge line of B lies beyond the point where the wire C is touched.
        self.start((*self.OTHER, ("C", "M1", B(-6000, 5050, -1000, 9000))), child=self.CHILD)
        self.mode("instance")
        # The pin line y=3.5 would leave 0.05 µm to C: it neither shorts nor
        # is legal, and the raw position touches C.
        self.hover(-4, 3.6)
        self.assertGreaterEqual(spy.array.cplx_trans.disp.y + 1700, 5050)
        self.assertIn("SHORT", panel.status.text)

    def test_instance_well_stays_apart(self):
        # #304: 0.2 µm apart is illegal. The snap must not make it legal by joining the two wells.
        for x in (2.8, 2.85, 2.9, 2.95):
            with self.subTest(x):
                self.start([(None, "WN", B(0, -10000, 30000, 10000))], view=pya.DBox(-32, -15, 32, 15), child=(
                    ("WN", B(-20000, -10000, -3000, 10000)), ("M1", B(-12000, -1000, -9000, 1000)),
                    ("M1", pya.Text("IN", -10000, 0))))
                self.mode("instance")
                status = self.hover(x, .1)
                self.assertLess(spy.array.cplx_trans.disp.x, 3000, status)
                self.assertIn("WN.S", status)
            self.doCleanups()

    def test_instance_active_stays_apart(self):
        # The same for the diffusion of two transistors.
        self.start([(None, "AN", B(0, 0, 6000, 4000))], child=(
            ("AN", B(-6000, 0, -1000, 4000)), ("M1", B(-4000, 1000, -2000, 3000)), ("M1", pya.Text("IN", -3000, 2000))))
        self.mode("instance")
        status = self.hover(.9, .1)
        self.assertLess(spy.array.cplx_trans.disp.x, 1000, status)

    def test_cut_start_stays_legal(self):
        # #304: in a wide view the edges of the metal are close to every point.
        metal = B(-5000, -3000, 5000, 3000)
        rest = {"GC.ANT", "GA.CO", "RS.SZ", "GR.L1", "NC.XM"}  # Poly without a device.
        for layer, shapes, half in (("V1", (("A", "M1", metal), ("A", "M2", metal)), 1400),
                                    ("CO", (("A", "M1", metal), (None, "GC", metal)), 1000)):
            for width in (80, 160):
                with self.subTest(layer, width=width):
                    self.start(shapes, layer, pya.DBox(-width / 2, -width / 3, width / 2, width / 3), rest=rest)
                    keep = metal.enlarged(-1000 if layer == "V1" else -800)
                    for x in range(-35, 40, 14):
                        for y in (-17, 3, 16):
                            self.mode("box")
                            self.hover(x / 10, y / 10)
                            self.mouse(x / 10, y / 10)
                            raw = P(spy.box.left, spy.box.bottom)
                            self.key(qt.Key_Escape)
                            if keep.contains(P(100 * x, 100 * y)):
                                self.assertTrue(keep.contains(raw), (x, y, str(raw), panel.status.text))
                    self.mode("box")
                    before = self.state()
                    self.mouse(-3.5, .3)
                    at = P(spy.box.left, spy.box.bottom)
                    end = pya.DPoint((at.x + half) / 1000, (at.y - half) / 1000)
                    self.view.zoom_box(pya.DBox(-6, -4, 6, 4))
                    gui.settle()
                    self.mouse(end.x, end.y)
                    self.committed(before)
                    self.assertEqual(len(self.boxes()), 1)
                    self.official(None, rest=rest)
                self.doCleanups()

    def test_contact_stops_inside_active(self):
        # #304: CO.AN, CO.AP and CO.GR like CO.GC.
        for name, rule in (("AN", "CO.AN"), ("AP", "CO.AP"), ("GR", "CO.GR")):
            with self.subTest(name):
                self.start(((None, name, B(-4000, -3000, 4000, 3000)), ("A", "M1", B(-6000, -5000, 6000, 5000))), "CO",
                           rest=("RS.SZ", "GR.L1", "GA.CO"))
                self.mode("box")
                status = self.hover(-3.1, -2.1)
                self.assertIn(rule + " 0.8 µm X", status)
                self.assertIn("(-3.2, -2.2) µm", status)
            self.doCleanups()

    def test_instance_time(self):
        self.start(self.OTHER, child=self.CHILD)
        self.mode("instance")
        times = {}
        for snap in (False, True):
            panel.snap.checked = snap
            row = times[snap] = []
            for i in range(100):
                before = time.perf_counter()
                self.mouse(-6 + .05 * i, 2.4, click=False)
                row.append(1e3 * (time.perf_counter() - before))
            row.sort()
            print(f"instance snap={snap} p50 {row[50]:.1f} ms p95 {row[95]:.1f} ms")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SnapLayers)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Snap on all layers failed")
