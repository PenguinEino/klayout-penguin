# SPDX-License-Identifier: GPL-3.0-or-later
"""A damaged background tab must not stop edits in another design.

All tabs share one Undo manager. An edit that touches the background design is
still checked, and a rejection names the tab and the reason. Synthetic, offscreen.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pya
from penguin import editor, schematic, ui, verify, wording

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "xschem"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import channels
import examples

dock = ui.panel
win = dock.window
win.show()
root = Path(tempfile.mkdtemp(prefix="background-", dir=os.environ.get("PENGUIN_RESULTS"))).resolve()
paths = examples.make(root)
B = pya.Box


def named(top, name):
    return next(i for i in top.each_inst() if schematic.instance_name(i) == name)


def shapes(ed, layer="M1"):
    return ed.top.shapes(ed.top.layout().layer(*editor.LAYERS[layer]))


class Background(unittest.TestCase):
    def setUp(self):
        wording.language = "en"
        self.addCleanup(setattr, wording, "language", None)
        dock.timer.stop()
        self.addCleanup(dock.timer.start, 160)
        dock.generate(paths["inv"])
        self.addCleanup(self.close)
        channels.place_and_route(dock)
        self.back, self.back_tab = dock.require(), win.current_view_index
        self.back.view.title = "damaged.gds"
        dock.generate(paths["hierarchy"])
        self.front, self.front_tab = dock.require(), win.current_view_index
        self.assertIsNot(self.front.view, self.back.view)
        self.tick()

    def close(self):
        while win.current_view():
            win.close_current_view()
        self.tick()

    def tick(self):
        dock.call(dock.tick)

    def show(self, tab):
        win.current_view_index = tab
        self.tick()

    def damage(self, unseen=False):
        """Delete a device as the user can: with protection switched off."""
        self.show(self.back_tab)
        dock.protected.checked = False
        with_device = verify.revision(self.back.top)
        self.back.view.transaction("delete")
        named(self.back.top, "M7").delete()
        self.back.view.commit()
        self.assertNotEqual(verify.revision(self.back.top), with_device)
        dock.protected.checked = True
        if unseen:  # Leave before the dock extracts it.
            win.current_view_index = self.front_tab
        self.show(self.front_tab)
        self.assertTrue(self.back.protect and self.front.protect)
        self.damaged = verify.revision(self.back.top)
        self.back.rejected = ""

    def edit(self, change, view=None):
        view = view or self.front.view
        view.transaction("edit")
        change()
        view.commit()

    def note(self):
        """A legal change of the front design, so that only the other tab can object."""
        layout = self.front.top.layout()
        self.front.top.shapes(layout.layer(999, 0)).insert(B(-90000, -90000, -80000, -80000))

    def test_place_and_route(self):
        self.damage()
        before = verify.revision(self.front.top)
        dock.call(channels.place_and_route, dock)
        self.assertFalse(self.front.base.flightlines(), dock.status.text)
        after = verify.revision(self.front.top)
        self.assertNotEqual(after, before)
        for command, state in (("cm_undo", before), ("cm_redo", after)):
            win.call_menu(command)
            self.tick()
            self.assertEqual(verify.revision(self.front.top), state, dock.status.text)
        self.assertEqual(verify.revision(self.back.top), self.damaged)
        self.assertFalse(self.back.rejected)

    def test_native_edit(self):
        self.damage(unseen=True)
        before = verify.revision(self.front.top)
        self.edit(self.note)
        after = verify.revision(self.front.top)
        self.assertNotEqual(after, before, (self.back.rejected, self.front.rejected))
        # The edited design itself is still checked.
        self.edit(lambda: named(self.front.top, "x1").delete())
        self.assertEqual(verify.revision(self.front.top), after)
        self.assertTrue(self.front.rejected)

    def touch(self, change):
        """The front tab's edit also reaches the damaged design."""
        before = verify.revision(self.front.top)
        self.edit(lambda: (self.note(), change()))
        self.assertEqual((verify.revision(self.front.top), verify.revision(self.back.top)), (before, self.damaged))
        self.assertTrue(self.back.rejected)
        self.assertFalse(self.front.rejected)
        self.tick()
        for part in ("Rejected · Background tab damaged.gds · ", self.back.top.name, "M7"):
            self.assertIn(part, dock.status.text)
        self.assertFalse(self.back.rejected)

    def test_touched(self):
        self.damage()
        top, layout = self.back.top, self.back.top.layout()
        self.touch(lambda: shapes(self.back).insert(B(90000, 90000, 99000, 99000)))
        self.touch(lambda: layout.create_cell("NEW"))
        self.touch(lambda: named(top, "M2").transform(pya.Trans(0, 100)))
        self.touch(lambda: setattr(named(top, "M2").cell, "name", "RENAMED"))
        self.touch(lambda: top.set_property("other", 1))
        # Even a shape outside the attached design's process layers counts.
        self.touch(lambda: top.shapes(layout.layer(999, 0)).insert(B(0, 0, 10, 10)))

    def test_reason_of_a_command(self):
        """A dock command reports the other tab instead of a bare refusal."""
        self.damage()
        with self.assertRaisesRegex(ValueError, "Background tab damaged.gds · .*M7"):
            with self.front.change("both"):
                shapes(self.back).insert(B(90000, 90000, 99000, 99000))
        self.assertEqual(verify.revision(self.back.top), self.damaged)
        wording.language = "ja_JP"
        with self.assertRaisesRegex(ValueError, "裏のタブ damaged.gds · .*M7"):
            with self.front.change("both"):
                shapes(self.back).insert(B(90000, 90000, 99000, 99000))

    def test_history_of_the_background(self):
        """A step that changes the damaged design itself is still checked."""
        self.damage()
        win.call_menu("cm_undo")
        self.assertEqual(verify.revision(self.back.top), self.damaged)
        self.assertTrue(win.manager().has_undo())
        self.tick()
        self.assertIn("Rejected · Background tab damaged.gds · " + self.back.top.name + " · Undo · M7",
                      dock.status.text)

    def test_disconnected(self):
        """Without its validator the tab cannot prove that nothing changed."""
        self.damage(unseen=True)
        self.back.guard.detach()
        before = verify.revision(self.front.top)
        self.edit(self.note)
        self.assertEqual(verify.revision(self.front.top), before)
        self.tick()
        self.assertIn("Background tab damaged.gds", dock.status.text)
        self.assertIn("Edit check disconnected", dock.status.text)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Background)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Background tab failed")
