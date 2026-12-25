# SPDX-License-Identifier: GPL-3.0-or-later
# penguin: default mode
"""The scenes of docs/spec.md for the ghost of a Paste or Duplicate, as in test_snap_scenes.

Synthetic Qt events, offscreen.
"""
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_snap_scenes as scenes
from test_snap_scenes import OWN, STOP, WALL, marks
from test_path_keepout import B, editor, gui, hooks, panel, qt

ghosts = []


class Spy(pya.EditorHooks):
    """The ghost as KLayout shows it."""
    def can_defer_paste(self, cv):
        return True

    def preview_paste(self, cv, layers, shapes):
        ghosts[:] = [s.bbox().dup() for s in shapes]

    def veto_paste(self, cv, layers, shapes):
        return False


spy = Spy()
spy.register("penguin.test.paste-scenes")


class PasteScenes(scenes.Scenes):
    command = gui.StockGui.command
    away = -1, -5  # The first shape is a neighbor as well.

    def carry(self, duplicate=False, at=(-18.5, -2.5)):
        """Copy the first shape and hold the copy. Its center follows the pointer."""
        self.mode("select")
        self.mouse(*at)
        if duplicate:
            self.command("cm_duplicate_interactive")
        else:
            self.command("cm_copy")
            self.mouse(*at, click=False)
            self.command("cm_paste_interactive")
        self.at = at

    def go(self, x, y=0., dx=0, dy=0, click=False):
        """As in Scenes: the displacement of the copy from the first shape."""
        self.mouse(self.at[0] + x + dx * self.px, self.at[1] + y + dy * self.px, click=click)
        self.assertNotIn("unavailable", panel.status.text)
        d = ghosts[0].p1 - OWN.p1
        return round(d.x / 1000, 3), round(d.y / 1000, 3)

    def shapes(self):
        return sorted(str(s.bbox()) for s in self.top.shapes(self.index).each())

    def test_border(self):
        """Beside another net: the minimum spacing, from both sides, and always a way through."""
        for duplicate in (False, True):
            self.begin([WALL])
            self.carry(duplicate)
            self.table((
                ("in front", STOP, 9, -6, 0, (STOP, None), "1.4"),
                ("inside", STOP, 9, 6, 0, (STOP, None), "1.4"),
                ("exactly", STOP, 9, 0, 0, (STOP, None), "1.4"),
                ("too far away", STOP, 9, -10, 0, (None, None), ""),
                ("pushed through", STOP, 9, 10, 0, (None, None), ""),
            ))
            self.key(qt.Key_Escape)
            self.doCleanups()

    def test_same_net(self):
        """Beside the shape that was copied: its net is the same, and the minimum spacing as well."""
        for duplicate in (False, True):
            self.begin([])
            self.carry(duplicate)
            for name, gap, dx, place, seen in (
                    ("in front", 1.4, 6, 1.4, "1.4"), ("inside", 1.4, -6, 1.4, "1.4"), ("exactly", 1.4, 0, 1.4, "1.4"),
                    ("too far away", 1.4, 10, None, ""), ("between", .7, 0, None, ""),
                    ("nearly there", 0, 6, 0, "|"), ("a little deeper", 0, -6, 0, "|"), ("joined", 0, -12, None, "")):
                for side in (1, -1):
                    with self.subTest(name, duplicate=duplicate, side=side):
                        self.go(side * 8, -1.6)
                        x = self.go(side * (3 + gap), -.6, side * dx)[0]
                        if place is None:
                            self.assertNotIn(abs(x), (3, 4.4))
                        else:
                            self.assertEqual(x, side * (3 + place), panel.status.text)
                        self.assertEqual(marks(), seen, panel.status.text)
            # The click leaves it there, and nothing is wrong.
            self.go(4.4, -.6, 5, click=True)
            self.assertEqual(self.shapes(), sorted([str(OWN), str(OWN.moved(4400, -600))]))
            self.assertFalse([f for f in editor.snapshot(self.top, None).report(True) if f.rule == "M1.S1"])
            self.doCleanups()

    def test_lines(self):
        """In line with a neighbor and with the shape that was copied."""
        self.begin([B(-14000, 5000, -8000, 9000)])
        self.carry()
        middle, top, bottom = 7 + 2.5, 9 + 1, 5 + 4
        self.table((
            ("center", 15, middle, 0, 5, (None, middle), "- o o"),
            ("upper sides", 15, top, 0, 5, (None, top), "-"),
            ("lower sides", 15, bottom, 0, -5, (None, bottom), "-"),
            ("nothing", 15, top, 0, 11, (None, None), ""),
        ))
        self.go(*self.away)
        self.assertEqual(self.go(8, 0, 0, 5)[1], 0)  # The row of the first one.
        self.assertEqual(marks(), "- o o")

    def test_hold(self):
        self.begin([WALL])
        self.carry()
        for sign in (-1, 1):
            self.assertEqual(self.go(STOP, 9, 2 * sign)[0], STOP)
            self.assertEqual(self.go(STOP, 9, 10 * sign)[0], STOP)
            self.assertNotEqual(self.go(STOP, 9, 14 * sign)[0], STOP)
            self.assertNotEqual(self.go(STOP, 9, 10 * sign)[0], STOP)

    def test_placed(self):
        """The click puts the copy where the ghost was. The first shape stays."""
        self.begin([WALL])
        before = self.shapes()
        self.carry()
        self.go(STOP, 9, -6)
        x, y = self.go(STOP, 9, -6, click=True)
        self.assertEqual(x, STOP)
        new = OWN.moved(round(1000 * x), round(1000 * y))
        self.assertEqual(self.shapes(), sorted([*before, str(new)]))
        self.assertFalse(marks())

    def test_never_refused(self):
        """A copy can go anywhere, also into other metal."""
        self.begin([WALL])
        self.carry()
        x, y = self.go(STOP + 4, 9, click=True)
        self.assertEqual((x, y), (round(STOP + 4, 3), 9))
        self.assertIn(str(OWN.moved(round(1000 * x), round(1000 * y))), self.shapes())

    def test_switched_off(self):
        """Without Smart snap nothing pulls."""
        self.begin([WALL])
        self.carry()
        panel.snap.checked = False
        try:
            self.assertNotEqual(self.go(STOP, 9, -6)[0], STOP)
            self.assertEqual(marks(), "")
        finally:
            panel.snap.checked = True
        self.assertEqual(self.go(STOP, 9, -5)[0], STOP)

    def test_batch(self):
        """A via with its metal: the shapes keep their places to each other, and the metal keeps its spacing."""
        self.begin([WALL])
        layout = self.top.layout()
        cut, upper = (layout.layer(*editor.LAYERS[k]) for k in ("V1", "M2"))
        self.top.shapes(cut).insert(B(-19200, -3200, -17800, -1800))
        self.top.shapes(upper).insert(B(-20100, -4100, -16900, -900))
        self.ed.refresh()
        gui.settle()
        self.mode("select")
        found = []
        for index in (self.index, cut, upper):
            for shape in self.top.shapes(index).each():
                if shape.bbox().right < 0:
                    path = pya.ObjectInstPath()
                    path.cv_index, path.top, path.layer, path.shape = 0, self.top.cell_index(), index, shape
                    found.append(path)
        self.view.object_selection = found
        self.command("cm_duplicate_interactive")
        self.at = -18.5, -2.5
        self.go(*self.away)
        # KLayout takes the pointer to a corner of the box if it was elsewhere.
        seen = pya.Box()
        for box in ghosts:
            seen += box
        self.at = (self.at[0] * 2 + self.away[0] - (seen.center().x / 1000), self.at[1])
        before = [g.p1 - ghosts[0].p1 for g in ghosts]
        self.assertEqual(len(before), 3)
        self.go(STOP, 9, -6)
        self.assertEqual([g.p1 - ghosts[0].p1 for g in ghosts], before)
        metal, = [g for g in ghosts if g.width() == OWN.width()]
        self.assertEqual(metal.right, WALL.left - 1400, panel.status.text)
        self.assertEqual(marks(), "1.4")

    def test_cut(self):
        """A copied via beside the first one: the spacing of cuts."""
        self.begin([])
        cut = self.top.layout().layer(*editor.LAYERS["V1"])
        self.top.shapes(self.index).clear()
        self.top.shapes(cut).insert(B(-20000, -4000, -18600, -2600))
        self.ed.refresh()
        gui.settle()
        space = self.ed.base.rules["V1"].space
        self.carry(at=(-19.3, -3.3))
        self.go(8, 8)
        self.mouse(self.at[0] + (1400 + space) / 1000 - 5 * self.px, self.at[1] + 5 * self.px, click=False)
        self.assertEqual((ghosts[0].left, ghosts[0].bottom), (-18600 + space, -4000), panel.status.text)

    def test_turned(self):
        """After a right click the turned copy snaps with its own sides."""
        self.begin([WALL], own=B(-20000, -4000, -17000, 0))
        self.carry(at=(-18.5, -2))
        self.go(*self.away)
        scale = self.view.viewport_width() / self.canvas.width
        point = self.view.viewport_trans() * pya.DPoint(self.at[0] + self.away[0], self.at[1] + self.away[1])
        pos = pya.QPointF(round(point.x / scale), self.canvas.height - 1 - round(point.y / scale))
        for kind, held in ((pya.QEvent.MouseButtonPress, qt.RightButton), (pya.QEvent.MouseButtonRelease, qt.NoButton)):
            gui.app.sendEvent(self.canvas, pya.QMouseEvent(kind, pos, qt.RightButton, held, qt.NoModifier))
            gui.settle()
        self.assertEqual((ghosts[0].width(), ghosts[0].height()), (4000, 3000))
        right = ghosts[0].right / 1000 - (self.at[0] + self.away[0])
        self.go(WALL.left / 1000 - 1.4 - right - self.at[0], 9, -5)
        self.assertEqual(ghosts[0].right, WALL.left - 1400, panel.status.text)

    def test_enforce(self):
        """Where a click can be refused, the places that it finds are legal."""
        self.begin([WALL])
        panel.mode.currentText = "Enforce"
        try:
            self.carry()
            for dx in (-6, 0, 6):
                self.go(*self.away)
                self.assertEqual(self.go(STOP, 9, dx)[0], STOP, panel.status.text)
                self.assertFalse(hooks.faults, panel.status.text)
            self.go(*self.away)
            self.go(STOP, 9, 10)
            self.assertTrue(hooks.faults, panel.status.text)
            self.key(qt.Key_Escape)
        finally:
            panel.mode.currentText = editor.WHILE_DRAWING

    def test_ctrl(self):
        """With Ctrl nothing snaps and nothing is marked."""
        self.begin([WALL])
        self.carry()
        self.assertEqual(self.go(STOP, 9, -5)[0], STOP)
        gui.ctrl(self.canvas, True)
        self.assertEqual(marks(), "")
        self.assertNotEqual(self.go(STOP, 9, -5)[0], STOP)
        gui.ctrl(self.canvas, False)
        self.assertEqual(self.go(STOP, 9, -5)[0], STOP)


if __name__ == "__main__":
    names = [n for n in vars(PasteScenes) if n.startswith("test_")]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names, PasteScenes)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Paste scenes failed")
