# SPDX-License-Identifier: GPL-3.0-or-later
"""A PE marker can be unchanged when the residual gains a second trapezoid."""
import unittest

import pya
from penguin import editor, stock_move, ui

B, R = pya.Box, pya.Region


class PadResidual(unittest.TestCase):
    def exercise(self, layer, mirror):
        window = ui.panel.window
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        view = window.current_view()
        top = cv.layout().create_cell("FLARE")
        cv.cell = top
        t = pya.Trans(0, mirror, 0, 0)
        for k, box in (("PO", B(0, 0, 80000, 80000)), ("V1", B(10000, 10000, 70000, 70000))):
            top.shapes(cv.layout().layer(*editor.LAYERS[k])).insert(t * box)
        pad = R(t * B(-5000, -5000, 85000, 85000))
        editor.put(top, "SIG", {"M1": pad, "M2": pad})
        lead = t * B(85000, 20000, 130000, 40000)
        flare = t * B(85000, 40000, 95000, 45000)
        spare = t * B(155000, 40000, 165000, 45000)
        for box in (lead, spare):
            editor.put(top, "SIG", {layer: R(box)})
        shapes = top.shapes(cv.layout().find_layer(*editor.LAYERS[layer]))
        ed = ui.panel.add_editor(view, top)
        ui.panel.protected.checked = True
        ui.panel.mode.currentText = "Enforce"
        view.clear_transactions()
        code = layer + "P.PE"
        before, = [v for v in ed.base.report(True) if v.rule == code]
        self.assertFalse(ed.base.check("SIG", {layer: R(lead)}))
        preview = ed.base.check("SIG", {layer: R(flare)})
        source = next(s for s in shapes.each() if s.bbox() == spare)
        move = stock_move.MoveSession(ed)
        self.addCleanup(move.close)
        key = layer, source.polygon.dup(), source.prop_id, hash(source)
        faults = move._evaluate({key: pya.Polygon(flare)})
        view.transaction("Enlarge existing lead violation")
        source.transform(pya.Trans(flare.p1 - spare.p1))
        view.commit()
        self.assertCountEqual([s.bbox() for s in shapes.each()], [pad.bbox(), lead, spare])
        self.assertFalse(window.manager().has_undo())
        self.assertEqual(ed.last_fault.rule, code)
        for result in (preview, faults):
            issue, = result
            self.assertEqual(issue.rule, code)
            self.assertEqual(issue.box, before.box)
            self.assertNotEqual(issue, before)
        # The same area on a different part of the lead must also differ.
        other, = ed.base.check("SIG", {layer: R(t * B(85000, 15000, 95000, 20000))})
        self.assertEqual(other.box, before.box)
        self.assertNotEqual(other, issue)
        repair = t * B(85000, 40000, 130000, 60000)
        self.assertFalse(ed.base.check("SIG", {layer: R(repair)}))
        view.transaction("Complete 40 um lead")
        shapes.insert(repair)
        view.commit()
        self.assertEqual(shapes.size(), 4)
        self.assertNotIn(code, [v.rule for v in editor.snapshot(top, None).report(True)])
        window.cm_undo()
        # Enforce rejects undoing a repair to the original narrow lead.
        self.assertEqual(ed.last_fault.rule, code)
        self.assertEqual(shapes.size(), 4)
        self.assertTrue(window.manager().has_undo())
        self.assertFalse(window.manager().has_redo())
        ui.panel.mode.currentText = "Notify"
        window.cm_undo()
        self.assertEqual(shapes.size(), 3)
        self.assertIn(before, editor.snapshot(top, None).report(True))
        ui.panel.mode.currentText = "Enforce"
        window.cm_redo()
        self.assertNotIn(code, [v.rule for v in editor.snapshot(top, None).report(True)])
        self.assertEqual(shapes.size(), 4)

    def test_m1(self):
        self.exercise("M1", False)

    def test_mirrored_m2(self):
        self.exercise("M2", True)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PadResidual)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Pad residual checks failed")
