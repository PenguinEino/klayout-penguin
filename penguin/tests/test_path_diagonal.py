# SPDX-License-Identifier: GPL-3.0-or-later
"""Native Add Path. Compare the preview, committed stream and unmodified TR-1um DRC."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import pya
from penguin import editor, stock_click, stock_draw, stock_preview, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_stock_gui as gui
from test_gate_trim import official

# These checks read the aids that are off by default.
ui.panel.details.checked = True

P, B, R = pya.Point, pya.Box, pya.Region
panel, hooks, window = ui.panel, stock_preview.hooks, gui.window


class Witness(pya.EditorHooks):
    def create_shape(self, shape, view_trans):
        self.proposal = shape.is_path(), shape.polygon.dup()


class PathDiagonal(unittest.TestCase):
    mouse, mode, state = gui.StockGui.mouse, gui.StockGui.mode, gui.StockGui.state

    @classmethod
    def setUpClass(cls):
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            raise RuntimeError("Offscreen tests only")
        gui.StockGui.setUpClass()
        # The native corrections also serve GC and rules outside the keepout area of M1 and M2 (#294).
        stock_preview.hooks.steer.on = False
        cls.witness = Witness()
        cls.witness.register("test.path-diagonal")
        base = os.environ.get("PENGUIN_RESULTS")
        if not base:
            tmp = tempfile.TemporaryDirectory()
            cls.addClassCleanup(tmp.cleanup)
            base = tmp.name
        gui.results = Path(tempfile.mkdtemp(prefix="path-diagonal-", dir=base))

    def start(self, layer="M1", width=2000, *, down=False, obstacle=None,
              mode="Enforce", smart=True, protect=True, grid="0.1"):
        self.folder = gui.results / self._testMethodName
        self.folder.mkdir()
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.addCleanup(self.view.cancel)
        ly = cv.layout()
        top = self.top = ly.create_cell("DIAGONAL")
        cv.cell = top
        self.layer = layer
        self.shapes = top.shapes(ly.layer(*editor.LAYERS[layer]))
        pad = B(-11500, -8500, -4500, -1500)
        if down:
            pad = pad.moved(0, 10000)
        editor.put(top, "A", {layer: R(pad)})
        if layer == "GC":
            # Two real contacts and a labelled discharge path.
            editor.put(top, "A", {"M1": R(pad)})
            for x in (-9000, -7000):
                top.shapes(ly.layer(*editor.LAYERS["CO"])).insert(B(x-500, -5500, x+500, -4500))
            top.shapes(ly.layer(*editor.LABELS["M1"])).insert(pya.Text("A", -8000, -5000))
        if obstacle:
            editor.put(top, "B", {layer: R(obstacle)})
        self.ed = panel.add_editor(self.view, top)
        self.assertFalse(self.ed.issues, self.ed.issues)
        self.view.zoom_box(pya.DBox(-20, -13, 20, 13))
        it = self.view.begin_layers()
        while not it.at_end():
            node = it.current()
            if (node.source_layer, node.source_datatype) == editor.LAYERS[layer]:
                break
            it.next()
        self.assertFalse(it.at_end())
        self.view.current_layer = it
        gui.settle()
        for key, value in (("edit-grid", grid), ("edit-snap-to-objects", "false"),
                           ("edit-path-width", str(width / 1000)), ("combine-mode", "add"),
                           ("edit-path-ext-type", "flush"), ("edit-connect-angle-mode", "any")):
            self.view.set_config(key, value)
        panel.mode.currentText = mode
        panel.snap.checked = smart
        panel.protected.checked = protect
        self.mode("path")
        if not protect:
            # KLayout then recalls the last width of the layer, which can be the one of another test.
            gui.settle()
            self.view.set_config("edit-path-width", str(width / 1000))
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")
        self.canvas.setFocus()
        gui.settle()
        self.assertEqual(float(self.view.get_config("edit-path-width")), width / 1000)
        self.assertEqual(float(self.view.get_config("edit-grid")), float(grid))
        self.before = self.state()

    def hover(self, points):
        for xy in points[:-1]:
            self.mouse(*xy)
        self.witness.proposal = None
        self.mouse(*points[-1], click=False)
        self.assertEqual(self.state(), self.before)
        self.assertIsNotNone(self.witness.proposal)
        is_path, poly = self.witness.proposal
        print(self._testMethodName, panel.status.text, "path" if is_path else "polygon", poly, flush=True)
        return is_path, poly

    def save(self, expected):
        for ext in ("gds", "oas"):
            path = self.folder / ("edited." + ext)
            self.top.write(str(path))
            layout = pya.Layout()
            layout.read(str(path))
            top = layout.top_cell()
            li = layout.find_layer(*editor.LAYERS[self.layer])
            drawn, = [s for s in top.shapes(li).each() if not editor.tag(s, editor.NET)]
            self.assertTrue(drawn.is_polygon())
            self.assertTrue((R(drawn.polygon) ^ R(expected)).is_empty())
            grid = self.ed.base.grid
            self.assertTrue(all(not (p.x % grid or p.y % grid) for p in drawn.polygon.each_point_hull()))
            self.assertFalse(editor.snapshot(top, None).report(True))
            if ext == "gds":
                self.assertEqual(official(top, self.folder), {})

    def diagonal(self, layer="M1", width=2000, *, down=False, bend=False):
        self.start(layer, width, down=down)
        points = [(-8, 5 if down else -5)]
        if bend:
            points.append((-2, -5))
        points.append((8 if bend else 2, -5 if down else 5))
        # Same pad, centerline, width and end caps with the raw Path.
        trial = editor._trial_layout(self.top)
        raw = trial.cell(self.top.cell_index())
        path = pya.Path([P(x*1000, y*1000) for x, y in points], width)
        raw.shapes(trial.layer(*editor.LAYERS[layer])).insert(path)
        control = self.folder / "raw"
        control.mkdir()
        found = official(raw, control)
        print("raw Path", layer, width, found, flush=True)
        self.assertIn("ERR01", found)
        is_path, preview = self.hover(points)
        self.assertFalse(is_path)
        self.assertIn("45°", panel.status.text)
        self.assertIn("polygon", panel.status.text.lower())
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertIn("Gold before → green after", panel.status.text)
        self.assertGreaterEqual(len(hooks.ghosts), 2)
        # The two long parallel sides of the diagonal have equations
        # y = ±x + c. Their perpendicular separation is |c1-c2| / sqrt(2).
        slope = -1 if down else 1
        sides = [e.p1.y - slope * e.p1.x for e in preview.each_edge()
                 if e.dy() == slope * e.dx() and abs(e.dx()) > 5000]
        a, b = sorted(sides)
        x, y = points[-1]
        self.assertEqual(a + b, 2000 * (y - slope*x))
        self.assertGreaterEqual((b-a)**2, 2 * width**2)
        # For flush ends on grid, moving each edge one (g, ±g) step
        # inwards would remove 4g from b-a and make this path too thin.
        self.assertLess((b-a - 4*self.ed.base.grid)**2, 2 * width**2)
        self.mouse(*points[-1], double=True)
        self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
        drawn, = [s for s in self.shapes.each() if not editor.tag(s, editor.NET)]
        self.assertTrue(drawn.is_polygon())
        self.assertEqual(drawn.polygon, preview)
        self.save(preview)
        after = self.state()
        window.cm_undo()
        self.assertEqual(self.state(), self.before)
        window.cm_redo()
        self.assertEqual(self.state(), after)

    def test_up(self):
        self.diagonal()

    def test_minimum_m1(self):
        self.diagonal(width=1800)

    def test_down(self):
        self.diagonal(down=True)

    def test_bend(self):
        self.diagonal(bend=True)

    def test_m2(self):
        self.diagonal("M2", 3000)

    def test_gate(self):
        self.diagonal("GC", 1000)

    def test_free_near_diagonal(self):
        self.start(grid="0.001")
        is_path, preview = self.hover([(-8, -5), (2, 5.05)])
        self.assertFalse(is_path, panel.status.text)
        self.assertIn("45° polygon", panel.status.text)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertTrue(all(not (p.x % 50 or p.y % 50) for p in preview.each_point_hull()))
        self.assertTrue(any(e.dx() == e.dy() and abs(e.dx()) > 9000 for e in preview.each_edge()))
        self.mouse(2, 5.05, double=True)
        drawn, = [s for s in self.shapes.each() if not editor.tag(s, editor.NET)]
        self.assertTrue(drawn.is_polygon())
        self.assertEqual(drawn.polygon, preview)

    def test_free_off_angle(self):
        self.start(grid="0.001")
        self.assertTrue(self.hover([(-8, -5), (2, 6.5)])[0])
        self.assertNotIn("45° polygon", panel.status.text)
        self.assertIn("ERR03", {v.rule for v in hooks.faults})
        self.mouse(2, 6.5, double=True)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.before)

    def reject(self, box, code):
        self.start(obstacle=box)
        is_path, preview = self.hover([(-8, -5), (2, 5)])
        self.assertFalse(is_path)
        self.assertIn(code, {v.rule for v in hooks.faults}, panel.status.text)
        self.assertFalse(hooks.markers)
        # Vetoed shapes never reach the DB. Record the exact final native
        # proposal while still running the ordinary preflight predicate.
        seen = []
        assess = stock_draw.assess

        def witness(ed, index, removed, added, **options):
            seen.extend((s.is_polygon(), s.polygon.dup()) for s in added)
            return assess(ed, index, removed, added, **options)

        # The click itself is refused already.
        with patch.object(stock_draw, "assess", witness):
            self.mouse(2, 5, double=True)
        self.assertEqual(seen, [])
        self.assertIn("Rejected", panel.status.text)
        self.assertIn(code.title() if code == "SHORT" else code, panel.status.text)
        self.assertEqual(self.state(), self.before)
        # Finishing has to reject on its own, too.
        with patch.object(stock_draw, "assess", witness), patch.object(stock_click, "assess", return_value=None):
            self.mouse(2, 5, double=True)
        self.assertEqual(seen, [(True, preview)])
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.before)

    def test_short(self):
        self.reject(B(1000, 4000, 5000, 8000), "SHORT")

    def test_cycle_before_retraction(self):
        self.start(obstacle=B(4050, 1000, 8050, 7000))
        for x in (1.9, 1.8):
            ruler = pya.Annotation()
            ruler.p1, ruler.p2 = pya.DPoint(x, x + 3), pya.DPoint(x, 10)
            self.view.insert_annotation(ruler)
        gui.settle()
        _, preview = self.hover([(-8, -5), (2, 5)])
        self.assertIn("Ruler end", panel.status.text)
        self.assertEqual(preview.bbox().right, 2650)
        gui.StockGui.key(self, pya.Qt.Key_N)
        self.assertIn("Ruler end", panel.status.text)
        self.assertEqual(self.witness.proposal[1].bbox().right, 2550)
        self.assertFalse(hooks.faults, panel.status.text)
        self.assertEqual(self.state(), self.before)

    def test_retract_spacing(self):
        self.start(obstacle=B(4050, 1000, 8050, 7000))
        is_path, preview = self.hover([(-8, -5), (2, 5)])
        self.assertFalse(is_path)
        self.assertIn("45° clearance", panel.status.text)
        self.assertNotIn("M1.S1", panel.status.text)  # The corrected path breaks no rule.
        self.assertEqual(panel.notice.text, "")
        self.assertTrue(hooks.ghosts)
        self.assertEqual(preview.bbox().right, 2650)
        self.mouse(2, 5, double=True)
        self.assertFalse(hooks.ghosts)
        self.save(preview)

    def test_spacing(self):
        self.reject(B(3500, 1000, 7500, 7000), "M1.S1")

    def ordinary_path(self, end, **settings):
        self.start(**settings)
        self.assertTrue(self.hover([(-8, -5), end])[0])
        self.mouse(*end, double=True)
        drawn, = [s for s in self.shapes.each() if s.is_path()]
        self.assertEqual(drawn.path.width, 2000)

    def test_axial(self):
        self.ordinary_path((2, -5))

    def test_notify(self):
        self.ordinary_path((2, 5), mode="Notify")

    def test_unprotected(self):
        self.ordinary_path((2, 5), protect=False)

    def test_snap_off(self):
        self.start(smart=False)
        self.assertTrue(self.hover([(-8, -5), (2, 5)])[0])
        self.assertIn("ERR01", {v.rule for v in hooks.faults})
        self.mouse(2, 5, double=True)
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(self.state(), self.before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PathDiagonal)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native diagonal path regression")
