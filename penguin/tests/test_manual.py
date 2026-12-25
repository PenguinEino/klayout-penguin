# SPDX-License-Identifier: GPL-3.0-or-later
"""Marked labels of older versions keep naming hand-drawn metal through edits and reloads."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, manual, ui

sys.path.insert(0, str(Path(__file__).resolve().parent))
import draw
import test_stock_gui as gui

if os.environ.get("PENGUIN_RESULTS"):
    gui.results = Path(tempfile.mkdtemp(prefix="manual-", dir=os.environ["PENGUIN_RESULTS"]))

dock, window = ui.panel, gui.window
B, P, T = pya.Box, pya.Point, pya.Trans


def state(top):
    ly = top.layout()
    return sorted((str(ly.get_info(li)), str(s), sorted(s.properties().items()))
                  for li in ly.layer_indices() for s in top.shapes(li).each())


class Manual(unittest.TestCase):
    mouse = gui.StockGui.mouse

    @classmethod
    def setUpClass(cls):
        gui.StockGui.setUpClass()

    def setUp(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.addCleanup(dock.cancel)
        self.ly = cv.layout()
        self.top = self.ly.create_cell("WIRING")
        cv.cell = self.top
        self.shapes("M1").insert(B(-12000, -2000, 2000, 2000))
        self.shapes("M1").insert(B(6000, -2000, 12000, 2000))
        self.shapes("M2").insert(pya.Path([P(-2000, 0), P(12000, 0)], 4000))
        self.shapes("V1").insert(B(-700, -700, 700, 700))
        self.ed = dock.add_editor(window.current_view(), self.top)
        self.view = self.ed.view
        self.view.zoom_box(pya.DBox(-16, -10, 16, 10))
        gui.settle()
        self.canvas = next(w for w in gui.app.allWidgets() if w.isVisible() and w.objectName == "canvas")

    def shapes(self, layer, labels=False):
        spec = editor.LABELS if labels else editor.LAYERS
        return self.top.shapes(self.ly.layer(*spec[layer]))

    def assign(self, net):
        draw.bind(self.ed, "M1", P(-9000, 1000), net)

    def roundtrip(self, before):
        after = state(self.top)
        self.assertNotEqual(before, after)
        window.cm_undo()
        self.assertEqual(state(self.top), before)
        window.cm_redo()
        self.assertEqual(state(self.top), after)
        dock.tick()

    def assign_second(self, net):
        draw.bind(self.ed, "M1", P(9000, 0), net)

    def test_off_center_label_survives_reload(self):
        self.assign("A")
        self.assign_second("B")
        for ext in ("gds", "oas"):
            with self.subTest(ext=ext), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / ("manual." + ext)
                dock.save(path)
                original = path.read_bytes()
                top = window.load_layout(str(path), 1).cell
                try:
                    dock.buttons["Attach"].click()
                    ed = dock.require()
                    self.assertEqual(ed.base.probe("M2", P(9000, 0)), {"A"})
                    self.assertEqual(ed.base.probe("M1", P(9000, 0)), {"B"})
                    a = next(a for a in ed.base.anchors if a.net == "A")
                    self.assertEqual((a.layer, a.point), ("M1", P(-9000, 1000)))
                    labels = top.shapes(top.layout().layer(*editor.LABELS["M1"]))
                    self.assertTrue(all(manual.is_manual(s) for s in labels.each()))
                    self.assertEqual(original, path.read_bytes())
                finally:
                    window.close_current_view()
                    dock.tick()

    def test_native_rename_and_stripped_property(self):
        self.assign("A")
        labels = self.shapes("M1", True)
        before = state(self.top)
        for mode in editor.MODES:
            self.ed.mode = mode
            self.ed.rejected = ""
            self.view.transaction("Rename only the text")
            next(labels.each()).text_string = "OTHER"
            self.view.commit()
            self.assertTrue(self.ed.guard.vetoed, mode)
            self.assertEqual(state(self.top), before)
            self.assertEqual(editor.snapshot(self.top, None).probe("M2", P()), {"A"})
        # A property-only edit changes no connectivity. A plain text must
        # remain an anchor.
        self.view.transaction("Drop manual label provenance")
        next(labels.each()).delete_property(manual.MANUAL)
        self.view.commit()
        self.assertFalse(self.ed.guard.vetoed)
        self.assertFalse(manual.is_manual(next(labels.each())))
        self.assertEqual(editor.snapshot(self.top, None).probe("M2", P()), {"A"})
        window.cm_undo()
        self.assertEqual(state(self.top), before)
        self.view.transaction("Delete the only label")
        labels.clear()
        self.view.commit()
        self.assertTrue(self.ed.guard.vetoed)
        self.assertEqual(state(self.top), before)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Manual))
    if not result.wasSuccessful():
        raise RuntimeError("Manual binding regression")
