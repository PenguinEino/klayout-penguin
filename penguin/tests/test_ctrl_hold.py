# SPDX-License-Identifier: GPL-3.0-or-later
"""#393 Ctrl switches every snap off while it is down, on all tools, and never longer.

Synthetic Qt events. A Mac reports Command as ControlModifier and the control
key as MetaModifier, and turns a click with control into a right click.
"""
# penguin: default mode
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_keepout as base
from test_path_keepout import B, R, editor, gui, hooks, panel, qt, window

KEYS = ((qt.Key_Control, qt.ControlModifier), (qt.Key_Meta, qt.MetaModifier))
PEER = B(-3000, -8000, 5000, 12000)


class Spy(pya.EditorHooks):
    polygon = None

    def create_shape(self, shape, trans):
        self.polygon = shape.polygon.dup()


spy = Spy()
spy.register("penguin.test-ctrl-hold")


class CtrlHold(base.PathKeepout):
    def begin(self, tool, *clicks, angle="ortho", grid="0.05"):
        self.start("M1", [PEER], angle=angle)
        self.view.set_config("edit-grid", grid)
        self.grid = grid
        self.mode(tool)
        for at in clicks:
            self.mouse(*at)
        self.addCleanup(gui.pressed.__setitem__, 0, qt.NoModifier)

    def near(self, a, b, step=.025):
        # Half a step of the grid and the rounding of the pointer to a pixel.
        self.assertLessEqual(abs(a - b), step + self.ed.dbu + self.pixel / 2, panel.status.text)

    @property
    def pixel(self):
        from penguin import landmarks
        return landmarks.pixel_size(self.ed)

    def press(self, x, y, key):
        """What macOS sends for a click with this key."""
        button = qt.RightButton if key == qt.Key_Meta else qt.LeftButton
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        pos = pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))
        for kind, down in ((pya.QEvent.MouseButtonPress, button), (pya.QEvent.MouseButtonRelease, qt.NoButton)):
            gui.app.sendEvent(self.canvas, pya.QMouseEvent(kind, pos, button, down, gui.pressed[0]))
            gui.settle()

    def finish(self):
        self.key(qt.Key_Escape)
        gui.settle()
        self.doCleanups()

    def test_drawings(self):
        """Path, Box and Polygon stop at the spacing, follow the pointer with Ctrl and stop again without a motion."""
        for tool, clicks in (("path", ((-17, 0),)), ("box", ((-17, -2),)), ("polygon", ((-17, -2), (-17, 2)))):
            for key, modifier in KEYS:
                for grid in ("0.05", "0.5", "0.01"):
                    with self.subTest(tool=tool, key=str(key), grid=grid):
                        self.begin(tool, *clicks, grid=grid)
                        x, y = -3.63, 2 if tool == "polygon" else 1.53 if tool == "box" else 0
                        self.mouse(x, y, click=False)
                        right = lambda: self.outline().bbox().right / 1000
                        stopped = right()
                        self.assertLess(stopped, -4.3)
                        gui.ctrl(self.canvas, True, key, modifier)
                        self.near(right(), x)
                        self.assertEqual(self.outline().bbox().right % 50, 0)
                        self.assertTrue(hooks.faults)
                        self.mouse(x - .1, y, click=False)
                        self.near(right(), x - .1)
                        self.mouse(x, y, click=False)
                        # The refused click is the same as before.
                        self.press(x, y, key)
                        self.assertTrue(self.ed.guard.vetoed, panel.status.text)
                        self.ed.guard.vetoed = False
                        gui.ctrl(self.canvas, False, key, modifier)
                        self.assertEqual(self.view.get_config("edit-grid"), grid)
                        self.near(right(), stopped, .001)
                        self.finish()

    def outline(self):
        """The drawing on display."""
        return spy.polygon

    def test_free_click(self):
        """A legal click with Ctrl is an ordinary click on the grid, also as a right click of macOS."""
        for tool in ("path", "box"):
            for key, modifier in KEYS:
                with self.subTest(tool=tool, key=str(key)):
                    self.begin(tool, (-17, 0 if tool == "path" else -2), grid="0.5")
                    gui.ctrl(self.canvas, True, key, modifier)
                    # Five pixels from the border, where it would be caught.
                    x, y = -4.4 - 5 * self.pixel, 0 if tool == "path" else 5.13
                    self.mouse(x, y, click=False)
                    self.press(x, y, key)
                    gui.ctrl(self.canvas, False, key, modifier)
                    if tool == "path":
                        self.key(qt.Key_Return)
                    drawn = (self.shapes() - self.old).bbox()
                    self.assertFalse(drawn.empty(), panel.status.text)
                    self.near(drawn.right / 1000, x)
                    if tool == "box":
                        self.near(drawn.top / 1000, y)
                    self.finish()

    def test_angle(self):
        """The angle of the settings stays. Ctrl alone meant 45° and a square for KLayout."""
        for angle in ("ortho", "diagonal"):
            self.begin("path", (-12, -10), angle=angle)
            gui.ctrl(self.canvas, True)
            self.mouse(-8, -13, click=False)
            hull = list(self.outline().each_point_hull())
            slanted = any(a.x != b.x and a.y != b.y for a, b in zip(hull, hull[1:] + hull[:1]))
            self.assertEqual(slanted, angle == "diagonal", str(hull))
            gui.ctrl(self.canvas, False)
            self.finish()
        self.begin("box", (-12, -10))
        self.addCleanup(gui.ctrl, self.canvas, False)
        gui.ctrl(self.canvas, True)
        self.mouse(-8, -15, click=False)
        box = self.outline().bbox()
        self.near(box.width() / 1000, 4)
        self.near(box.height() / 1000, 5)
        gui.ctrl(self.canvas, False)
        self.finish()

    def move(self, tool, frm, to, key, modifier):
        self.mode("select")
        if tool == "move":
            self.mouse(-17, 0)
            self.assertEqual(self.view.selection_size(), 1)
        self.mode(tool)
        self.mouse(*frm)
        self.assertIsNotNone(hooks.move, panel.status.text)
        self.mouse(*to, click=False)
        gui.ctrl(self.canvas, True, key, modifier)
        self.mouse(*to, click=False)
        self.press(*to, key)
        self.assertIsNone(hooks.move, "The click has to end the move")
        gui.ctrl(self.canvas, False, key, modifier)

    def test_moves(self):
        """Move and Partial. They pass a violation as always, at the place of the pointer."""
        for tool, frm in (("move", (-17, 0)), ("partial", (-14, 0))):
            for key, modifier in KEYS:
                with self.subTest(tool=tool, key=str(key)):
                    self.begin(tool, grid="0.5")
                    right = -4.2  # 1.2 from the metal, the spacing is 1.4.
                    self.move(tool, frm, (frm[0] + right + 14, .4), key, modifier)
                    pad = next(s.bbox() for s in self.top.shapes(self.index).each() if s.bbox().left < -5000)
                    self.near(pad.right / 1000, right)
                    self.assertEqual(self.view.get_config("edit-grid"), "0.5")
                    self.finish()

    def test_shortcuts(self):
        """Undo, Redo and Copy with Command, a change of the window and a lost release leave the snap on."""
        self.begin("path", (-17, 0))
        for lost in (False, True):
            for code, mods in ((qt.Key_Z, qt.ControlModifier), (qt.Key_Z, qt.ControlModifier | qt.ShiftModifier),
                               (qt.Key_C, qt.ControlModifier)):
                self.mouse(-3.6, 0, click=False)
                gui.ctrl(self.canvas, True)
                self.assertTrue(panel.tracking.released)
                self.key(code, mods)
                if lost:
                    gui.pressed[0] = qt.NoModifier
                else:
                    gui.ctrl(self.canvas, False)
                self.mouse(-3.61, 0, click=False)
                self.assertFalse(panel.tracking.released)
                self.assertFalse(hooks.faults, panel.status.text)
        gui.ctrl(self.canvas, True)
        gui.app.sendEvent(self.canvas, pya.QFocusEvent(pya.QEvent.FocusOut))
        self.assertFalse(panel.tracking.released)
        self.assertEqual(self.view.get_config("edit-grid"), "0.05")

    def test_nothing_to_snap(self):
        """Without a drawing or a move the canvas gets Ctrl and right clicks as they are."""
        self.begin("select")
        self.mouse(-17, 0)
        self.assertEqual(self.view.selection_size(), 1)
        gui.ctrl(self.canvas, True)
        self.assertFalse(panel.tracking.released)
        self.mouse(-17, 0)  # Takes it away.
        self.assertEqual(self.view.selection_size(), 0)
        gui.ctrl(self.canvas, False)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(
        [n for n in dir(CtrlHold) if n in ("test_drawings", "test_free_click", "test_angle", "test_moves",
                                           "test_shortcuts", "test_nothing_to_snap")], CtrlHold)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Ctrl hold failed")
