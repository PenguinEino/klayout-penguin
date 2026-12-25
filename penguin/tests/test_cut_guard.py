# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic offscreen native cut proposals and independent transaction validation."""
import unittest

import pya
from penguin import editor, stock_candidate, stock_delete, stock_move, stock_preview, ui

B, R = pya.Box, pya.Region


class CutGuard(unittest.TestCase):
    def fixture(self, cut):
        panel = ui.panel
        window = panel.window
        cv = window.create_layout("TR-1um", 1)
        self.addCleanup(window.close_current_view)
        view = window.current_view()
        top = cv.layout().create_cell("CUT")
        cv.cell = top
        if cut == "CO":
            editor.put(top, "A", {"M1": R(B(-2000, -2000, 5000, 3000))})
            # Establish ownership through an existing contact on this tap.
            top.shapes(cv.layout().layer(*editor.LAYERS["CO"])).insert(B(3000, 0, 4000, 1000))
            mask, box = "AP", B(-800, -5000, 5000, 5000)
        else:
            metal = R(B(-16000, -16000, 76000, 76000))
            editor.put(top, "A", {"M1": metal, "M2": metal})
            mask, box = "PO", B(0, 0, 60000, 60000)
        top.shapes(cv.layout().layer(*editor.LAYERS[mask])).insert(box)
        cuts = top.shapes(cv.layout().layer(*editor.LAYERS[cut]))
        ed = panel.add_editor(view, top)
        panel.protected.checked = True
        panel.mode.currentText = "Enforce"
        view.clear_transactions()
        return ed, cuts

    def exercise(self, cut, rule, legal, bad):
        ed, shapes = self.fixture(cut)
        view = ed.view
        original = [s.box for s in shapes.each()]
        initial = len(original)

        def edited():
            return next(s for s in shapes.each() if s.box not in original)

        for box in (bad, legal):
            issues, _ = stock_preview._check(ed, ed.base, cut, R(box))
            self.assertEqual([v.rule for v in issues], [rule] if box == bad else [])
            self.assertEqual(shapes.size(), initial)
            view.transaction("Insert cut")
            shapes.insert(box)
            view.commit()
            if box == bad:
                self.assertEqual(ed.last_fault.rule, rule)
                self.assertEqual(shapes.size(), initial)
                self.assertFalse(ui.panel.window.manager().has_undo())
        self.assertEqual(shapes.size(), initial + 1)
        shape = edited()
        retry = legal.moved(50, 0)
        key = (cut, shape.polygon, shape.prop_id, hash(shape))
        edits = {key: (stock_candidate.shape_value(shape), None, ("box", bad))}
        faults, _ = stock_candidate.assess(ed, [], {key: pya.Polygon(bad)}, edits, stock_move._ownership)
        self.assertEqual([v.rule for v in faults], [rule])
        self.assertEqual(shape.box, legal)
        view.transaction("Replace cut")
        shape.box = bad
        view.commit()
        self.assertEqual(ed.last_fault.rule, rule)
        self.assertEqual(edited().box, legal)
        shape = edited()
        key = (cut, shape.polygon, shape.prop_id, hash(shape))
        edits = {key: (stock_candidate.shape_value(shape), None, ("box", retry))}
        faults, _ = stock_candidate.assess(ed, [], {key: pya.Polygon(retry)}, edits, stock_move._ownership)
        self.assertEqual(faults, [])
        view.transaction("Retry replacement")
        shape.box = retry
        view.commit()
        self.assertEqual(edited().box, retry)
        ui.panel.window.call_menu("cm_undo")
        self.assertEqual(edited().box, legal)
        ui.panel.window.call_menu("cm_undo")
        # Also for V1. PO without its via is only unfinished again.
        self.assertEqual(shapes.size(), initial)
        ui.panel.window.call_menu("cm_redo")
        self.assertEqual(edited().box, legal)

    def test_pad_deletion_and_lead(self):
        ed, cuts = self.fixture("V1")
        view = ed.view
        view.transaction("Complete pad")
        cuts.insert(B(0, 0, 60000, 60000))
        view.commit()
        self.assertEqual(cuts.size(), 1)
        view.clear_transactions()
        obj = pya.ObjectInstPath()
        obj.cv_index, obj.top = view.active_cellview_index, ed.top.cell_index()
        obj.layer = ed.top.layout().find_layer(*editor.LAYERS["V1"])
        obj.shape = next(cuts.each())
        view.object_selection = [obj]
        fault, parent = stock_delete.assess(ed, [obj])
        self.assertFalse(parent)
        self.assertEqual(fault.rule, "PO.Z3")
        view.clear_object_selection()
        view.transaction("Remove last pad cut")
        next(cuts.each()).delete()
        view.commit()
        self.assertEqual(ed.last_fault.rule, "PO.Z3")
        self.assertEqual(cuts.size(), 1)
        self.assertFalse(ui.panel.window.manager().has_undo())

        metal = ed.top.shapes(ed.top.layout().find_layer(*editor.LAYERS["M1"]))
        # PO ends at x=60, pad projection at 65 and checked lead at 79.
        legal = B(70000, 10000, 110000, 50000)
        narrow = B(70000, 10000, 110000, 49950)
        for box in (narrow, legal):
            faults, _ = stock_preview._check(ed, ed.base, "M1", R(box))
            self.assertEqual([v.rule for v in faults], ["M1P.PE"] if box == narrow else [])
            view.transaction("Extend pad metal")
            metal.insert(box)
            view.commit()
            self.assertEqual(metal.size(), 1 if box == narrow else 2)
        lead = next(s for s in metal.each() if s.bbox() == legal)
        view.transaction("Narrow pad lead")
        lead.box = narrow
        view.commit()
        self.assertEqual(ed.last_fault.rule, "M1P.PE")
        view.transaction("Remove optional pad lead")
        next(s for s in metal.each() if s.bbox() == legal).delete()
        view.commit()
        self.assertEqual(metal.size(), 1)
        ui.panel.window.call_menu("cm_undo")
        self.assertEqual(metal.size(), 2)
        ui.panel.window.call_menu("cm_redo")
        self.assertEqual(metal.size(), 1)

    def test_masks_follow_their_rules(self):
        ed, _ = self.fixture("CO")
        for i, layer in enumerate(("AP", "AN", "PO")):
            shapes = ed.top.shapes(ed.top.layout().layer(*editor.LAYERS[layer]))
            for width, rule in ((1350, layer + ".W1"), (10000, None)):
                box = B(20000 + i*40000, 20000, 20000 + i*40000 + width, 30000)
                faults, _ = stock_preview._check(ed, ed.base, layer, R(box))
                self.assertEqual([v.rule for v in faults if not v.later], [rule] if rule else [])
                count = shapes.size()
                ed.view.transaction("Draw mask")
                shapes.insert(box)
                ed.view.commit()
                self.assertEqual(shapes.size(), count + (rule is None))
                if rule:
                    self.assertEqual(ed.last_fault.rule, rule)

    def test_contact(self):
        self.exercise("CO", "CO.AP", B(0, 0, 1000, 1000), B(-50, 0, 950, 1000))

    def test_pad(self):
        self.exercise("V1", "V1.WP", B(0, 0, 60000, 60000), B(0, 0, 59950, 60000))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CutGuard)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Native cut guard failed")
