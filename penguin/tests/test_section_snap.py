# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""A straight section of a wire that Partial shifts stops at the minimum spacing, and its neighbours follow.

Real mouse events (synthetic Qt events, offscreen). The wire is drawn as three Paths, as one bent
Path and as Boxes, with and without a net property. A wire as one draws it has none.
"""
from pathlib import Path
import sys
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "xschem")]
import test_snap_scenes as scenes
from test_snap_scenes import B, P, R, editor, gui, hooks, marks, panel
from penguin import landmarks

WALL = B(-14000, -11000, 14000, -9000)  # Another wire below.
BENDS = [P(-14000, 7000), P(-8000, 7000), P(-8000, 0), P(8000, 0), P(8000, 7000), P(14000, 7000)]
STOP = -9 + 1.4 + 1  # The displacement at the minimum spacing.
SHIFT = gui.qt.ShiftModifier


def every(test):
    """Each form of the wire, with and without a net."""
    def run(self):
        for form in FORMS:
            for tagged in (True, False):
                with self.subTest(form=form, tagged=tagged):
                    test(self, form, tagged)
    return run


def path(*points):
    return pya.Path(list(points), 2000, 1000, 1000)


SEPARATE = [path(*BENDS[:3]), path(*BENDS[2:4]), path(*BENDS[3:])]
FORMS = {"three Paths": SEPARATE, "one Path": [path(*BENDS)],
         "Boxes": [B(-9000, -1000, -7000, 8000), B(-9000, -1000, 9000, 1000), B(7000, -1000, 9000, 8000)]}


class Sections(scenes.Scenes):
    def begin(self, form, tagged, extra=()):
        self.start("M1", [], angle="ortho")
        self.view.set_config("edit-grid", "0.05")
        shapes = self.top.shapes(self.index)
        shapes.clear()
        for net, shape in [*(("A", s) for s in FORMS[form]), ("B", WALL), *extra]:
            shape = shapes.insert(shape)
            if tagged:
                shape.set_property(editor.NET, editor.PREFIX + net)
        self.form = form
        self.attach()
        self.px = landmarks.pixel_size(self.ed)

    def attach(self):
        self.ed.refresh()
        gui.settle()
        self.assertEqual(self.ed.issues, [])

    def grab(self, cost=None):
        self.cost = cost
        self.view.cancel()
        self.mode("partial")
        self.at = 0, 0
        if self.form == "Boxes":
            self.at = 0, 1
            for y in (1, -1):  # Both long sides
                self.mouse(0, y, mods=SHIFT)
        self.mouse(*self.at)

    def go(self, y, dy=0, x=0):
        """Where the lower side of the section is for this displacement and so many pixels."""
        if self.cost is not None and hooks.move:
            hooks.move.cost = self.cost
        self.mouse(self.at[0] + x, self.at[1] + y + dy * self.px, click=False)
        (now,) = hooks.move.final[2].values()
        return round(now.bbox().bottom / 1000 + 1, 3)

    def metal(self):
        return R(self.top.shapes(self.index)).merged()

    @every
    def test_border(self, form, tagged):
        """Up to 8 pixels before and behind the border. It holds up to 12, and the mark is there as long."""
        self.begin(form, tagged)
        for cost in (0, 1):  # Whether the check of the whole layout waits for a pause.
            self.grab(cost)
            self.assertEqual((self.go(-3), marks()), (-3, ""))
            for dy in (7, 3, 0, -3, -7, -11):
                self.assertEqual((self.go(STOP, dy), marks()), (STOP, "1.4"), (form, tagged, cost, dy, panel.status.text))
            self.assertLess(self.go(STOP, -15), STOP)
            self.assertEqual(marks(), "")
            self.go(-3)
            self.assertGreater(self.go(STOP, 11), STOP)

    @every
    def test_place(self, form, tagged):
        """The click puts it there. The neighbours follow, with or without a net, and one Undo takes all back."""
        self.begin(form, tagged)
        before = self.metal()
        self.grab()
        self.go(-3)
        self.go(STOP, 5)
        self.mouse(self.at[0], self.at[1] + STOP + 5 * self.px)
        gui.settle()
        after = self.metal()
        self.assertEqual(after.count(), 2, "The wire is still one piece")
        wall, wire = sorted(after.each(), key=lambda p: p.bbox().bottom)
        self.assertEqual(wire.bbox().bottom - wall.bbox().top, 1400)
        self.assertEqual(self.ed.issues, [])
        gui.window.cm_undo()
        gui.settle()
        self.assertTrue((self.metal() ^ before).is_empty())

    @every
    def test_line(self, form, tagged):
        """It also meets the side of a shape beside it, and shows the line."""
        self.begin(form, tagged, [("C", B(12000, -4000, 14000, -2000))])
        self.grab()
        self.go(-1)
        self.assertEqual((self.go(-3, 4), marks()), (-3, "- o o"), panel.status.text)

    @every
    def test_own_wire(self, form, tagged):
        """The places where the attached wires ended before are no reason to stop."""
        self.begin(form, tagged)
        self.grab()
        for y in (.5, 1.2, 1.5, -1.6, -2.6):
            self.assertEqual((self.go(y), marks()), (y, ""), panel.status.text)


if __name__ == "__main__":
    suite = unittest.TestSuite(Sections(name) for name in vars(Sections) if name.startswith("test"))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Snapping sections failed")
