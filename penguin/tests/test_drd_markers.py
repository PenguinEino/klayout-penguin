# SPDX-License-Identifier: GPL-3.0-or-later
"""Visible point/line DRD markers and boundary-aware native Move previews."""
import os
from pathlib import Path
import sys
import unittest

import pya
from penguin import editor, stock_move, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_scribe import ring

B, P, R = pya.Box, pya.Point, pya.Region
app, dock = pya.QApplication, ui.panel
window = dock.window


def settle():
    for _ in range(5):
        app.processEvents()


class Markers(unittest.TestCase):
    def setUp(self):
        self.assertEqual(os.environ.get("QT_QPA_PLATFORM"), "offscreen")
        window.resize(1440, 1000)
        window.show()
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.view = window.current_view()
        self.top = cv.layout().create_cell("MARKERS")
        cv.cell = self.top
        settle()
        self.canvas = next(w for w in app.allWidgets() if w.isVisible() and w.objectName == "canvas")

    def red(self, box):
        settle()
        image = self.canvas.grab().toImage()
        frame = self.view.viewport_trans() * box.to_dtype(self.top.layout().dbu)
        x, y = round(frame.center().x), self.view.viewport_height() - 1 - round(frame.center().y)
        return {(dx, dy) for dx in range(-14, 15) for dy in range(-14, 15)
                if (image.pixel(x+dx, y+dy) & 0xffffff) == ui.RED}

    def test_locate(self):
        # One off-grid M1 edge and one via flush with its M1 landing.
        editor.put(self.top, "A", {"M1": R(B(-7999, 0, -3000, 5000))})
        editor.put(self.top, "B", {"M1": R(B(5000, -2000, 9000, 3400)),
                                    "V1": R(B(5000, 0, 6400, 1400)),
                                    "M2": R(B(3000, -2000, 9000, 3400))})
        ed = dock.add_editor(self.view, self.top)
        dock.refresh()
        before = verify.revision(self.top)
        for code in ("ERR01", "V1.M1"):
            row, v = next((i, v) for i, v in enumerate(ed.issues) if v.rule == code)
            box = v.box.dup()
            self.assertEqual(box.width(), 0)
            self.assertEqual(box.height() == 0, code == "ERR01")
            dock.issues.currentRow = row
            self.assertEqual(dock.issues.item(row).text.count(code), 1)
            for zoomed in (True, False):
                dock.locate()
                items = dock.focus
                self.assertEqual(dock.status.text.count(code), 1)
                self.assertIn("Snap to" if code == "ERR01" else "Extend landing", dock.status.text)
                if not zoomed:
                    dock.clear(dock.focus)
                    self.view.zoom_box(pya.DBox(-200, -150, 200, 150))
                    settle()
                    dock.mark_fault(dock.focus, v)
                self.assertEqual(len(items), 1)
                marked = self.red(box)
                dock.clear(items)
                visible = marked - self.red(box)
                print("DPR", self.view.viewport_width()/self.canvas.width, code,
                      "near" if zoomed else "far", "marker pixels", len(visible), flush=True)
                # A flush enclosure is a line along its edge. A point gets a box.
                for i in (0, 1) if code == "ERR01" else (1,):
                    self.assertTrue(any(d[i] <= -3 for d in visible))
                    self.assertTrue(any(d[i] >= 3 for d in visible))
                self.assertEqual(box, v.box)
                self.assertEqual(verify.revision(self.top), before)
        poly = pya.Polygon([P(15000, 0), P(15000, 5000), P(20000, 4000), P(20000, 0)])
        bad, = [v for v in ed.base.check("A", {"M1": R(poly)}) if v.rule == "ERR03"]
        text = dock.fault_text(bad)
        for part in ("ERR03", "11.310°", "Align to"):
            self.assertIn(part, text)

    def test_selected_notch(self):
        metal = R(B(0, 0, 9000, 9000)) - R(B(4000, 3000, 5350, 9000))
        editor.put(self.top, "A", {"M1": metal})
        ed = dock.add_editor(self.view, self.top)
        dock.refresh()
        before = verify.revision(self.top)
        dock.issues.currentRow = next(i for i, f in enumerate(ed.issues) if f.kind == "notch")
        dock.locate()
        self.assertEqual(len(dock.focus), 1)
        self.assertEqual([p.text for p in dock.focus[0].parts if isinstance(p, pya.QLabel)], ["1.35", "≥ 1.4"])
        self.assertIn("M1.S1 notch 1.35 < 1.4", dock.status.text)
        self.assertIn("Δ ≥ 0.05 µm", dock.status.text)
        self.assertIn("DRC and LVS", dock.status.text)
        dock.mode.currentText = "Notify"
        self.assertFalse(dock.focus)
        dock.mode.currentText = "Enforce"
        self.assertEqual(verify.revision(self.top), before)

    def test_move_across_technology_boundary(self):
        ly = self.top.layout()
        # Same ring and landing geometry as test_scribe's official deck.
        self.top.shapes(ly.layer(*editor.LAYERS["SCRB"])).insert(ring(B(0, 0, 80000, 80000), 10000))
        sources = []
        for layer, y in (("M1", 20000), ("M2", 40000)):
            original = B(3000, y, 12000, y+8000)
            editor.put(self.top, "A", {layer: R(original)})
            editor.put(self.top, "B", {layer: R(B(-6500, y, -2500, y+8000))})
            shape, = [s for s in self.top.shapes(ly.find_layer(*editor.LAYERS[layer])).each()
                      if s.bbox() == original]
            sources.append((layer, shape.polygon.dup(), shape.prop_id, hash(shape)))
        ed = dock.add_editor(self.view, self.top)
        move = stock_move.MoveSession(ed)
        self.addCleanup(move.close)
        before = verify.revision(self.top)
        for key in sources:
            layer, original, _, _ = key
            for gap in (4950, 5000, 5050):
                for partial in (False, True):
                    box = original.bbox()
                    trial = (B(gap-2500, box.bottom, box.right, box.top) if partial
                             else box.moved(gap-2500-box.left, 0))
                    changes = {key: pya.Polygon(trial)}
                    preview = move._evaluate(changes)
                    self.assertEqual(preview, move._evaluate_full(changes))
                    self.assertEqual([v.rule for v in preview], [layer+".SCR"] if gap < 5000 else [])
        self.assertEqual(verify.revision(self.top), before)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Markers)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("DRD marker or Move preview regression")
