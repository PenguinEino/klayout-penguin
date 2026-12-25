# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""#445 What the Path has snapped to has its marks for as long as it holds, whatever the pointer does in between.

Real mouse events (synthetic Qt events, offscreen), one pixel at a time, zoomed in so far that several pixels
lie between two places of the grid.
"""
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_path_keepout import B, P, PathKeepout, R, WIDTH, editor, gui, hooks, panel
from test_snap_scenes import marks

STEP, HALF = 50, 900
PORT = B(-1500, 0, 1500, 3000)
LINES = {-600, 0, 600}, {900, 1500, 2100}  # The center of the port, and the places flush with its sides.


class KeptMarks(PathKeepout):
    def begin(self, view, start=(-4.8, -2.5), detour=False):
        WIDTH["M1"] = 2 * HALF
        self.start("M1", [], view=view)
        self.view.set_config("edit-grid", str(STEP / 1000))
        self.top.clear()
        editor.put(self.top, "Y", {"M1": R(PORT)})
        self.ed.refresh()
        panel.detour.checked = detour
        self.addCleanup(setattr, panel.detour, "checked", False)
        self.mode("path")
        self.mouse(*start)
        self.px = self.view.viewport_trans().mag  # Pixels in a micron.
        self.assertGreater(STEP / 1000 * self.px, 3)

    def walk(self, a, b):
        """[(place of the pointer, points of the wire, marks, status)] at every pixel from a to b."""
        count, found = round(pya.DPoint(*a).distance(pya.DPoint(*b)) * self.px), []
        for n in range(count + 1):
            x, y = (u + (v - u) * n / count for u, v in zip(a, b))
            self.mouse(x, y, click=False)
            result = (hooks.walk if panel.detour.checked else hooks.steer).result
            if result is None:
                continue
            points = tuple((p.x, p.y) for p in result.path.each_point())
            found.append(((x, y), points, marks(), panel.status.text))
        return found

    def kept(self, seen, place=False):
        """How often the pointer has moved while the wire stayed. Never does a mark come or go then.

        With ``place`` only the motions within one place of the grid count.
        """
        same = 0
        for (last, old, before, said), (at, new, now, says) in zip(seen, seen[1:]):
            if old == new and (not place or self.cell(at) == self.cell(last)):
                same += 1
                self.assertEqual((now, "snapped" in says), (before, "snapped" in said), (last, at))
        return same

    def cell(self, at):
        """The place that KLayout itself gives the pointer."""
        pixel = self.view.viewport_trans() * pya.DPoint(*at)
        p = self.view.viewport_trans().inverted() * pya.DPoint(round(pixel.x), round(pixel.y))
        return round(p.x * 1000 / STEP), round(p.y * 1000 / STEP)

    def test_same_place(self):
        """No mark blinks while the pointer moves within one place of the grid."""
        same = held = 0
        for view in (pya.DBox(-6.4, -3.9, 6.4, 4.1), pya.DBox(-5.5, -3, 2.5, 4)):
            self.begin(view)
            for a, b in (((-1.2, .8), (1.2, .8)), ((-1.2, 1.5), (1.2, 1.5)), ((-.7, .3), (-.7, 2.7)), ((-1.2, .4), (1.2, 2.6))):
                with self.subTest(view=str(view), a=a, b=b):
                    seen = self.walk(a, b)
                    same += self.kept(seen)
                    held += sum(bool(s[2]) for s in seen)
            self.doCleanups()
        self.assertGreater(held, 500)
        print(f"RATE kept marks: {same} motions within a place, no mark lost")

    def test_every_line(self):
        """An end that is not where the pointer is has a mark, also if only one of its axes has snapped."""
        single = 0
        for start in ((-4.8, -2.5), (-4.8, 1.2), (.2, -3)):
            self.begin(pya.DBox(-6.4, -3.9, 6.4, 4.1), start)
            for a, b in (((-1.2, .8), (1.2, .8)), ((-1.2, 1.4), (1.2, 1.4)), ((-1.2, 2.2), (1.2, 2.2)), ((-.7, .3), (-.7, 2.7)),
                         ((.1, .3), (.1, 2.7)), ((.7, .3), (.7, 2.7)), ((1.2, .4), (-1.2, 2.6))):
                for at, points, seen, says in self.walk(a, b):
                    away = [axis for axis in (0, 1) if abs(points[-1][axis] - 1000 * at[axis]) > STEP
                            and points[-1][axis] in LINES[axis] and points[-1][axis] != points[0][axis]]
                    if away:
                        with self.subTest(start=start, at=at, points=points):
                            self.assertTrue(seen, says)
                            self.assertIn("snapped", says)
                            single += len(away) == 1
            self.doCleanups()
        self.assertGreater(single, 100)
        print(f"RATE one axis: {single} ends, each with its mark")

    def test_walk_around(self):
        """The same with Walk around."""
        self.begin(pya.DBox(-6.4, -3.9, 6.4, 4.1), detour=True)
        self.assertGreater(self.kept(self.walk((-1.2, 1.4), (1.2, 1.6)), True), 50)

    def test_gone(self):
        """The marks still go when the wire leaves, with Ctrl and with Esc."""
        self.begin(pya.DBox(-6.4, -3.9, 6.4, 4.1))
        for _ in range(2):
            self.walk((0, 1.5), (.03, 1.5))
            self.assertTrue(marks())
            self.mouse(0, -3, click=False)
            self.assertFalse(marks())
        self.walk((0, 1.5), (.03, 1.5))
        self.mouse(.02, 1.5, click=False, mods=gui.qt.ControlModifier)
        self.assertFalse(marks())
        self.walk((0, 1.5), (.03, 1.5))
        self.assertTrue(marks())
        self.key(gui.qt.Key_Escape)
        self.assertFalse(marks())


if __name__ == "__main__":
    suite = unittest.TestSuite(KeptMarks(n) for n in vars(KeptMarks) if n.startswith("test_"))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Kept marks failed")
