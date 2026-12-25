# SPDX-License-Identifier: GPL-3.0-or-later
"""#392 The area that is closed to a Box or Polygon stays visible from the first click to the end."""
# penguin: default mode
from pathlib import Path
import sys
import unittest

import pya

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import test_path_keepout as base
from test_path_keepout import B, gui, hooks, panel, qt

METAL = [B(-4000, -2000, -2000, 2000), B(3000, -2000, 6000, 2000)]
STARTS = {"free": (-9, -6), "net": (-3, 0)}


class ClosedArea(base.PathKeepout):
    def begin(self, tool, *clicks):
        self.start("M1", METAL)
        self.mode(tool)
        for at in clicks:
            self.mouse(*at)

    def visible(self):
        area = hooks.area
        return area.shown is not None and area.source is not None

    def test_always_visible(self):
        """Also while the shape is flat or too narrow, right after the click and while the pointer rests."""
        for tool in ("box", "polygon"):
            for name, start in STARTS.items():
                for snap in (True, False):
                    with self.subTest(tool=tool, start=name, snap=snap):
                        self.begin(tool, start)
                        panel.snap.checked = snap
                        try:
                            x, y = start
                            moves = [(x + d, y) for d in (.05, .3, 1, 3)] + [(x, y - d) for d in (.05, .3, 1, 3)]
                            moves += [(x + d, y + d / 2) for d in (.1, .5, 1.5, 4, 8)] + [(x, y)]
                            hidden = []
                            for at in moves:
                                self.mouse(*at, click=False)
                                gui.settle()
                                panel.tick()
                                if not self.visible():
                                    hidden.append(at)
                            self.assertFalse(hidden, panel.status.text)
                        finally:
                            panel.snap.checked = True
                            self.key(qt.Key_Escape)

    def test_every_later_edge(self):
        for name, (x, y) in STARTS.items():
            with self.subTest(start=name):
                self.begin("polygon", (x, y), (x, y - 4), (x + 5, y - 4))
                for i in range(12):
                    self.mouse(x + 5 + i * .5, y - 4 + i * .4, click=False)
                    self.assertTrue(self.visible(), i)
                self.key(qt.Key_Escape)

    def test_free_start_shows_every_net(self):
        for tool in ("box", "polygon"):
            with self.subTest(tool=tool):
                self.begin(tool, STARTS["free"])
                self.mouse(-8, -5, click=False)
                shown = hooks.area.shown.shown
                for box in METAL:
                    beside = pya.Region(pya.Box(box.left - 1300, box.bottom, box.left - 100, box.top))
                    self.assertTrue((beside - shown).is_empty())
                    self.assertTrue((pya.Region(box.enlarged(-100)) & shown).is_empty())  # It can still join any.
                self.key(qt.Key_Escape)

    def test_free_polygon_stops_or_joins(self):
        """The vertex stays at the border until the pointer is on the metal (#403)."""
        for y, end in ((-3.1, -3.4), (-2.3, -3.4), (-1.9, -2.0), (-3.6, -3.4), (-4.5, -4.5)):
            with self.subTest(y=y):
                self.begin("polygon", STARTS["free"])
                self.mouse(-3, y, click=False)
                self.mouse(-3, y)
                self.assertFalse(self.ed.guard.vetoed, self.ed.rejected)
                self.assertAlmostEqual(hooks.area.points[-1].y / 1000, end, delta=.051)
                self.key(qt.Key_Escape)

    def test_key_hides_and_shows(self):
        self.begin("polygon", STARTS["free"])
        self.mouse(-8, -5, click=False)
        self.assertTrue(self.visible())
        self.key(qt.Key_A)
        self.mouse(-7, -5, click=False)
        self.assertFalse(self.visible())
        self.key(qt.Key_A)
        self.mouse(-6, -5, click=False)
        self.assertTrue(self.visible())
        self.key(qt.Key_Escape)
        gui.settle()
        panel.tick()
        self.assertFalse(self.visible())


if __name__ == "__main__":
    suite = unittest.TestSuite(ClosedArea(n) for n in vars(ClosedArea) if n.startswith("test_"))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Closed area failed")
