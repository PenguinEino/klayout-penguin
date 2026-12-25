# SPDX-License-Identifier: GPL-3.0-or-later
"""Protection and mode belong to a view, also between different PDKs (#144)."""
from pathlib import Path
import sys
import unittest

import pya
from penguin import editor, ui, verify

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_design_technology import STACK

P, B, R = pya.Point, pya.Box, pya.Region
dock = ui.panel
window = dock.window


class ViewTechnology(unittest.TestCase):
    def setUp(self):
        # Switching has to be complete without waiting for the dock timer.
        dock.timer.stop()
        self.addCleanup(dock.timer.start)
        self.views = [self.design(STACK.name, "lo"), self.design("TR-1um", "M1")]

    def design(self, technology, layer):
        cv = window.create_layout(technology, 1)
        self.addCleanup(self.close, cv.view())
        cv.layout().technology_name = technology
        top = cv.layout().create_cell("TWO_NETS")
        cv.cell = top
        for net, x in (("A", 0), ("B", 10000)):
            editor.put(top, net, {layer: R(B(x-2000, -2000, x+2000, 2000))})
        ed = dock.add_editor(cv.view(), top)
        self.assertEqual(ed.tech.name, technology)
        return ed, layer

    def close(self, view):
        if not view._destroyed():
            self.select(view)
            window.close_current_view()

    def select(self, view):
        window.current_view_index = next(
            i for i in range(window.views()) if window.view(i) == view)

    def switch(self, ed, mode, protect):
        self.select(ed.view)
        self.assertIs(dock.require(), ed)
        self.policy(ed, mode, protect)

    def policy(self, ed, mode, protect):
        self.assertEqual((ed.mode, ed.protect), (mode, protect))
        self.assertEqual((dock.mode.currentText, dock.protected.checked), (mode, protect))
        self.assertIs(dock.tech, ed.tech)

    def insert(self, ed, layer, right):
        ed.view.transaction("Stock box")
        ed.top.shapes(ed.top.layout().layer(*ed.tech.layers[layer])).insert(B(0, -1000, right, 1000))
        ed.view.commit()

    def history(self):
        manager = window.manager()
        return (manager.has_undo(), manager.transaction_for_undo(),
                manager.has_redo(), manager.transaction_for_redo())

    def check_shapes(self, ed, layer):
        original = verify.revision(ed.top)
        self.insert(ed, layer, 4000)
        extended = verify.revision(ed.top)
        self.assertNotEqual(extended, original)
        self.assertEqual(editor.snapshot(ed.top, None).probe(layer, P(3500, 0)), {"A"})
        window.cm_undo()
        self.assertEqual(verify.revision(ed.top), original)
        window.cm_redo()
        self.assertEqual(verify.revision(ed.top), extended)

        # The refused short keeps the geometry and the step before it.
        before = self.history()
        self.insert(ed, layer, 10000)
        self.assertTrue(ed.guard.vetoed)
        self.assertEqual(verify.revision(ed.top), extended)
        self.assertEqual(self.history(), before)
        dock.tick()
        self.assertIn("Rejected", dock.status.text)
        window.cm_undo()
        self.assertEqual(verify.revision(ed.top), original)
        dock.tick()

    def test_round_trip(self):
        for (relaxed, _), (strict, layer) in (self.views, self.views[::-1]):
            self.select(relaxed.view)
            dock.mode.currentText = "Notify"
            dock.protected.checked = False
            self.switch(strict, "Enforce", True)
            self.check_shapes(strict, layer)
            self.switch(relaxed, "Notify", False)
            self.switch(strict, "Enforce", True)
            # Every mode refuses a short while protection is on.
            for mode in ("Notify", "Post Edit", "Enforce"):
                dock.mode.currentText = mode
                self.switch(relaxed, "Notify", False)
                self.switch(strict, mode, True)
                self.check_shapes(strict, layer)
            self.select(relaxed.view)
            dock.mode.currentText = "Enforce"
            dock.protected.checked = True

    def test_unprotected_view_keeps_its_choice(self):
        (relaxed, layer), (strict, _) = self.views
        self.select(relaxed.view)
        dock.protected.checked = False
        self.switch(strict, "Enforce", True)
        self.switch(relaxed, "Enforce", False)
        self.insert(relaxed, layer, 10000)
        self.assertEqual(editor.snapshot(relaxed.top, None).probe(layer, P()), {"A", "B"})
        window.cm_undo()
        self.assertEqual(editor.snapshot(relaxed.top, None).probe(layer, P()), {"A"})
        self.switch(strict, "Enforce", True)

    def test_attach_and_close(self):
        (relaxed, _), (strict, layer) = self.views
        self.select(relaxed.view)
        dock.mode.currentText = "Post Edit"
        dock.protected.checked = False
        self.switch(strict, "Enforce", True)
        dock.attach()
        strict = dock.require()
        self.policy(strict, "Enforce", True)
        self.assertEqual((relaxed.mode, relaxed.protect), ("Post Edit", False))
        self.select(relaxed.view)
        dock.attach()
        relaxed = dock.require()
        self.policy(relaxed, "Post Edit", False)
        window.close_current_view()
        self.switch(strict, "Enforce", True)
        self.check_shapes(strict, layer)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ViewTechnology)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("View technology checks failed")
