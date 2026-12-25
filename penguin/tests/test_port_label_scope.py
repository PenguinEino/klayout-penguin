# SPDX-License-Identifier: GPL-3.0-or-later
"""A copied port ID must never silence an otherwise electrical label."""
from collections import Counter
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
import examples

P, R, B, T = pya.Point, pya.Region, pya.Box, pya.Trans
window = pya.MainWindow.instance()
POINT = P(-300000, 300000)


def text(top, layer, name, uid):
    labels = top.shapes(top.layout().layer(*editor.LABELS[layer]))
    shape = labels.insert(pya.Text(name, T(POINT - P())))
    shape.set_property(schematic._ID, uid)


class LabelScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        paths = examples.make(folder.name)
        cls.project = schematic.read(paths["hierarchy"])

    def setUp(self):
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        self.layout = cv.layout()
        self.top = self.layout.create_cell(self.project["cell"])
        cv.cell = self.top
        schematic.apply(self.top, self.project)

    def test_native_m2_copy_cannot_hide_conflict(self):
        top = self.top
        editor.put(top, "A", {"M2": R(B(POINT, POINT).enlarged(2500))})
        ed = editor.Editor(window.current_view(), top, self.project)
        self.addCleanup(ed.close)
        uid = next(uid for uid, label in schematic._ports(top, self.project).items()
                   if label.text_string == "Y")
        for mode in editor.MODES:
            ed.mode = mode
            ed.view.transaction("Copy Y port text to M2 on A")
            text(top, "M2", "Y", uid)
            ed.view.commit()
            self.assertTrue(ed.guard.vetoed, mode)
            self.assertEqual((ed.last_fault.rule, ed.last_fault.nets), ("SHORT", ("A", "Y")))
            self.assertEqual(editor.snapshot(top, self.project).probe("M2", POINT), {"A"})
        ed.view.transaction("Same net on M2 with obsolete metadata")
        text(top, "M2", "A", "pg1:stale:port")
        ed.view.commit()
        self.assertFalse(ed.guard.vetoed, ed.rejected)
        self.assertIn(editor.Anchor("A", "M2", POINT, "label.A"), ed.base.anchors)
        window.cm_undo()
        self.assertNotIn(editor.Anchor("A", "M2", POINT, "label.A"), editor.anchors(top, self.project))
        window.cm_redo()
        self.assertIn(editor.Anchor("A", "M2", POINT, "label.A"), editor.anchors(top, self.project))

    def test_raw_and_unmanaged_labels(self):
        top = self.top
        # The same definition can occur as a linked block and an extra
        # unbound instance. A project-specific cache entry cannot cover both.
        child = self.layout.cell(schematic.children(self.project)[0]["cell"])
        terminals = Counter(editor.Anchor(*a) for a in schematic.anchors(top, self.project))
        self.assertEqual(Counter(editor.anchors(top, self.project)), terminals)
        raw = editor.anchors(child, None)
        self.assertEqual({a.label for a in raw}, {"label." + p["net"] for p in self.project["ports"]})
        trans = T(500000, -800000)
        top.insert(pya.CellInstArray(child.cell_index(), trans))
        extra = Counter(editor.anchors(top, self.project)) - terminals
        self.assertEqual(Counter((a.layer, a.point, a.label) for a in extra.elements()),
                         Counter((a.layer, trans * a.point, a.label) for a in raw))
        self.assertTrue(all(a.net.startswith(child.name + "[") for a in extra))
        text(top, "M1", "Y", "pg1:stale:port")
        self.assertIn(editor.Anchor("Y", "M1", POINT, "label.Y"), editor.anchors(top, None))
        with self.assertRaisesRegex(ValueError, "removed or duplicated port"):
            editor.anchors(top, self.project)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(LabelScope)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Port label ownership controls failed")
