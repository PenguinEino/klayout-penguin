# SPDX-License-Identifier: GPL-3.0-or-later
"""#393 Ctrl switches every snap off while it is down, on all tools, and never longer.

Synthetic Qt events. A Mac reports Command as ControlModifier and the control
key as MetaModifier, and turns a click with control into a right click.
"""
# penguin: default mode
from itertools import product
from pathlib import Path
import sys
import unittest

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_keepout as base
from test_path_keepout import B, R, editor, gui, hooks, panel, qt, window
from penguin import verify

KEYS = ((qt.Key_Control, qt.ControlModifier), (qt.Key_Meta, qt.MetaModifier))
PEER = B(-3000, -8000, 5000, 12000)


class Spy(pya.EditorHooks):
    polygon = None

    def create_shape(self, shape, trans):
        self.polygon = shape.polygon.dup()


spy = Spy()
spy.register("penguin.test-ctrl-hold")


class CtrlHold(base.PathKeepout):
    def begin(self, tool, *clicks, angle="ortho", grid="0.05", ends="flush"):
        self.start("M1", [PEER], angle=angle)
        self.view.set_config("edit-grid", grid)
        self.grid = grid
        self.mode(tool)
        if tool == "path":
            # The native tool can recall the previous Path's end style on entering the mode.
            self.view.set_config("edit-path-ext-type", ends)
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

    def position(self, x, y):
        pixel = self.view.viewport_trans() * pya.DPoint(x, y)
        scale = self.view.viewport_width() / self.canvas.width
        return pya.QPointF(round(pixel.x / scale), self.canvas.height - 1 - round(pixel.y / scale))

    def press(self, x, y, key):
        """What macOS sends for a click with this key."""
        self.click_at(x, y, qt.RightButton if key == qt.Key_Meta else qt.LeftButton)

    def click_at(self, x, y, button, double=False):
        pos = self.position(x, y)
        ev = pya.QEvent
        presses = (ev.MouseButtonPress, ev.MouseButtonDblClick) if double else (ev.MouseButtonPress,)
        for press in presses:
            for kind, down in ((press, button), (ev.MouseButtonRelease, qt.NoButton)):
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
        for tool, again in (("box", None), ("path", None), ("path", KEYS[0]), ("path", KEYS[1])):
            for key, modifier in KEYS:
                with self.subTest(tool=tool, key=str(key), again=str(again)):
                    self.begin(tool, (-17, 0 if tool == "path" else -2), grid="0.5")
                    gui.ctrl(self.canvas, True, key, modifier)
                    # Five pixels from the border, where it would be caught.
                    x, y = -4.4 - 5 * self.pixel, 0 if tool == "path" else 5.13
                    self.mouse(x, y, click=False)
                    self.press(x, y, key)
                    fixed = tuple(hooks.placed)
                    gui.ctrl(self.canvas, False, key, modifier)
                    if again:
                        # Neither the same key nor the other one starts a new segment.
                        gui.ctrl(self.canvas, True, *again)
                        gui.ctrl(self.canvas, False, *again)
                    if tool == "path":
                        # Releasing the key here must not extend the line back to the border.
                        self.assertGreaterEqual(len(fixed), 2)
                        self.assertEqual(tuple(hooks.placed), fixed)
                        self.key(qt.Key_Return)
                    drawn = (self.shapes() - self.old).bbox()
                    self.assertFalse(drawn.empty(), panel.status.text)
                    self.near(drawn.right / 1000, x)
                    if tool == "box":
                        self.near(drawn.top / 1000, y)
                    else:
                        self.assertEqual(drawn.right, fixed[-1].x)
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

    def fix_point(self, key, modifier):
        gui.ctrl(self.canvas, True, key, modifier)
        x = -4.4 - 5 * self.pixel
        self.mouse(x, 0, click=False)
        self.press(x, 0, key)
        fixed = tuple(hooks.placed)
        self.assertGreaterEqual(len(fixed), 2)
        return x, fixed

    def test_resume_fixed_point(self):
        """A new key press after losing focus or a key release still belongs to this Path."""
        for (key, modifier), again, leave in product(KEYS, KEYS, ("focus", "released", "lost")):
            with self.subTest(key=str(key), again=str(again), leave=leave):
                self.begin("path", (-17, 0), grid="0.5")
                x, fixed = self.fix_point(key, modifier)
                if leave == "lost":
                    gui.pressed[0] = qt.NoModifier
                    self.mouse(x, 0, click=False)
                else:
                    if leave == "released":
                        gui.ctrl(self.canvas, False, key, modifier)
                    gui.app.sendEvent(self.canvas, pya.QFocusEvent(pya.QEvent.FocusOut))
                    gui.pressed[0] = qt.NoModifier
                    gui.app.sendEvent(self.canvas, pya.QFocusEvent(pya.QEvent.FocusIn))
                self.assertFalse(panel.tracking.released)
                self.assertEqual(self.view.get_config("edit-grid"), self.grid)
                gui.ctrl(self.canvas, True, *again)
                gui.ctrl(self.canvas, False, *again)
                self.assertEqual(tuple(hooks.placed), fixed)
                self.key(qt.Key_Return)
                drawn = self.shapes()
                self.assertEqual((drawn - self.old).bbox().right, fixed[-1].x)
                self.undo()
                window.cm_redo()
                gui.settle()
                self.assertTrue((self.shapes() ^ drawn).is_empty())
                self.finish()

    def test_repeated_pixel(self):
        """Returning to a mouse pixel without a canvas motion does not add a leg after a Ctrl-click."""
        for (key, modifier), action in product(KEYS, ("release", "lost", "focus", "step", "return")):
            with self.subTest(key=str(key), action=action):
                self.begin("path", (-17, 0), grid="0.5")
                before = verify.revision(self.top)
                x, fixed = self.fix_point(key, modifier)
                self.assertEqual(fixed[-1], pya.Point(-4650, 0))
                if action == "lost":
                    gui.pressed[0] = qt.NoModifier
                elif action == "focus":
                    gui.app.sendEvent(self.canvas, pya.QFocusEvent(pya.QEvent.FocusOut))
                    gui.pressed[0] = qt.NoModifier
                    gui.app.sendEvent(self.canvas, pya.QFocusEvent(pya.QEvent.FocusIn))
                else:
                    gui.ctrl(self.canvas, False, key, modifier)
                moved = action in ("step", "return")
                if moved:
                    self.mouse(x + self.pixel, 0, click=False)
                if action != "step":
                    self.mouse(x, 0, click=False)
                self.assertEqual(tuple(hooks.placed), fixed)
                expected = pya.Point(-4400, 0) if moved else fixed[-1]
                self.check_end(before, expected)

    def check_end(self, before, expected):
        self.assertFalse(panel.tracking.released)
        self.assertEqual(self.view.get_config("edit-grid"), self.grid)
        self.assertEqual(hooks.steer.end().to_itype(self.ed.dbu), expected)
        self.key(qt.Key_Return)
        self.check_committed(before, expected)

    def check_committed(self, before, expected):
        path, = [s.path for s in self.top.shapes(self.index).each() if s.is_path()]
        self.assertEqual(list(path.each_point())[-1], expected)
        self.assertEqual((self.shapes() - self.old).bbox().right, expected.x)
        self.check_history(before)

    def check_history(self, before):
        after = verify.revision(self.top)
        self.assertNotEqual(after, before)
        self.undo()
        self.assertEqual(verify.revision(self.top), before)
        window.cm_redo()
        gui.settle()
        self.assertEqual(verify.revision(self.top), after)
        self.finish()

    def test_right_button(self):
        """Only Meta-right places a vertex. A right press can arrive ahead of its mouse move."""
        for key, motion, double in product((None, *KEYS), ("jump", "hover", "return"), (False, True)):
            with self.subTest(key=str(key), motion=motion, double=double):
                self.begin("path", (-17, 0), (-13, 0), grid="0.5")
                before = verify.revision(self.top)
                x = -4.4 - 5 * self.pixel
                self.mouse(-10, 0, click=False)
                if key:
                    gui.ctrl(self.canvas, True, *key)
                if motion == "hover":
                    self.mouse(x, 0, click=False)
                placed = tuple(hooks.placed)
                self.click_at(x, 0, qt.RightButton, double)
                converted = key == KEYS[1]
                if converted:
                    self.assertEqual(hooks.placed[-1], pya.Point(-4650, 0))
                else:
                    self.assertEqual(tuple(hooks.placed), placed)
                    self.assertIsNone(panel.tracking.at_click)
                    self.assertIsNone(panel.tracking.hold.clicked)
                if key:
                    gui.ctrl(self.canvas, False, *key)
                if motion == "hover" and not converted:
                    self.assertEqual(hooks.steer.end().to_itype(self.ed.dbu), pya.Point(-4400, 0))
                if motion == "return":
                    self.mouse(x + self.pixel, 0, click=False)
                self.mouse(x, 0, click=False)
                if converted and double:
                    self.assertIsNone(hooks.ed)
                    self.check_committed(before, pya.Point(-4650, 0))
                else:
                    self.check_end(before, pya.Point(-4650 if converted and motion != "return" else -4400, 0))

    def test_right_after_click(self):
        """Another button must not overwrite the last accepted pixel of the current drawing."""
        for release_first in (False, True):
            with self.subTest(release_first=release_first):
                self.begin("path", (-17, 0), grid="0.5")
                before = verify.revision(self.top)
                x, fixed = self.fix_point(*KEYS[0])
                tracking = panel.tracking
                clicked = tracking.at_click, tracking.hold.clicked
                if release_first:
                    gui.ctrl(self.canvas, False)
                self.click_at(-10, 0, qt.RightButton)
                self.assertEqual((tracking.at_click, tracking.hold.clicked), clicked)
                if not release_first:
                    gui.ctrl(self.canvas, False)
                self.mouse(x, 0, click=False)
                self.assertEqual(tuple(hooks.placed), fixed)
                self.check_end(before, fixed[-1])

    def test_modified_pixel(self):
        """Update angle and grid keys at a fixed point. Only actual motion starts the next leg."""
        shift, alt = qt.ShiftModifier, qt.AltModifier
        chords = ((qt.Key_Shift, shift), (qt.Key_Alt, alt), (qt.Key_Shift, shift | alt),
                  (qt.Key_Control, shift | qt.ControlModifier), (qt.Key_Meta, shift | qt.MetaModifier))
        for (key, mods), moved in product(chords, (False, True)):
            with self.subTest(key=str(key), mods=str(mods), moved=moved):
                self.begin("path", (-17, 0), grid="0.5")
                before = verify.revision(self.top)
                x, fixed = self.fix_point(*KEYS[0])
                gui.ctrl(self.canvas, False)
                gui.ctrl(self.canvas, True, key, mods)
                self.assertEqual(self.ed.square, key == qt.Key_Shift)
                self.mouse(x, 0, click=False)
                self.assertEqual(self.ed.square, key == qt.Key_Shift)
                self.assertIsNotNone(hooks.steer.end())
                self.assertEqual(hooks.steer.end().to_itype(self.ed.dbu), fixed[-1])
                if moved:
                    self.mouse(x + self.pixel, 0, click=False)
                    self.mouse(x, 0, click=False)
                gui.ctrl(self.canvas, False, key, mods)
                self.assertFalse(self.ed.square)
                self.assertEqual(tuple(hooks.placed), fixed)
                self.check_end(before, pya.Point(-4400, 0) if moved else fixed[-1])

    def test_shift_next_leg(self):
        """A repeated pixel does not consume Shift for the first real motion."""
        for shift in (False, True):
            with self.subTest(shift=shift):
                self.begin("path", (-17, -10), (-12, -10), angle="diagonal")
                before = verify.revision(self.top)
                if shift:
                    gui.ctrl(self.canvas, True, qt.Key_Shift, qt.ShiftModifier)
                self.mouse(-12, -10, click=False)
                self.mouse(-8, -13, click=False)
                outline = self.outline().dup()
                hull = list(outline.each_point_hull())
                self.assertEqual(any(a.x != b.x and a.y != b.y for a, b in zip(hull, hull[1:] + hull[:1])), not shift)
                self.mouse(-8, -13, motion=False)
                if shift:
                    gui.ctrl(self.canvas, False, qt.Key_Shift, qt.ShiftModifier)
                self.key(qt.Key_Return)
                self.assertTrue(((self.shapes() - self.old) ^ R(outline)).is_empty())
                self.check_history(before)

    def test_repeated_after_refusal(self):
        """A refused point still follows the pointer. Retry at the same pixel with snapping restored."""
        for key, modifier in KEYS:
            with self.subTest(key=str(key)):
                self.begin("path", (-17, 0), (-13, 0), grid="0.5")
                before = verify.revision(self.top)
                x = -3.63
                gui.ctrl(self.canvas, True, key, modifier)
                self.mouse(x, 0, click=False)
                self.press(x, 0, key)
                self.assertTrue(self.ed.guard.vetoed)
                self.assertEqual(verify.revision(self.top), before)
                self.assertIsNone(panel.tracking.at_click)
                self.assertIsNone(panel.tracking.hold.clicked)
                gui.ctrl(self.canvas, False, key, modifier)
                gui.ctrl(self.canvas, True, qt.Key_Shift, qt.ShiftModifier)
                self.mouse(x, 0, click=False)
                self.assertEqual(hooks.steer.end().to_itype(self.ed.dbu), pya.Point(-4400, 0))
                self.mouse(x, 0, motion=False)
                gui.ctrl(self.canvas, False, qt.Key_Shift, qt.ShiftModifier)
                self.assertEqual([p.x for p in hooks.placed], [-17000, -13000, -4400])
                self.check_end(before, pya.Point(-4400, 0))

    def test_changed_pixel(self):
        """The same screen pixel after a zoom, pan or Backspace belongs to a live end again."""
        for change in ("zoom", "pan", "backspace"):
            with self.subTest(change=change):
                self.begin("path", (-17, 0), grid="0.5")
                x, fixed = self.fix_point(*KEYS[0])
                pos = self.position(x, 0)
                gui.ctrl(self.canvas, False)
                if change == "zoom":
                    self.view.zoom_box(pya.DBox(-20, -15, 17, 15))
                elif change == "pan":
                    self.view.zoom_box(self.view.box().moved(1, 0))
                else:
                    self.key(qt.Key_Backspace)
                gui.app.sendEvent(self.canvas, pya.QMouseEvent(
                    pya.QEvent.MouseMove, pos, qt.NoButton, qt.NoButton, qt.NoModifier))
                gui.settle()
                self.assertEqual(hooks.steer.end().to_itype(self.ed.dbu), pya.Point(-4400, 0))
                self.key(qt.Key_Return)
                path, = [s.path for s in self.top.shapes(self.index).each() if s.is_path()]
                points = list(path.each_point())
                self.assertEqual(points[-1], pya.Point(-4400, 0))
                self.assertEqual(fixed[-1] in points, change != "backspace")
                self.undo()
                self.finish()

    def test_repeated_border(self):
        """A square end stopped on a border stays a Path. A reverse spur would turn it into a polygon."""
        self.begin("path", (-17, 0), grid="0.1", ends="square")
        x = -5.4 - 5 * self.pixel
        self.mouse(x, 0)
        last = pya.Point(-5400, 0)
        self.assertEqual(hooks.placed[-1], last)
        for _ in range(2):
            self.mouse(x, 0, click=False)
            self.assertEqual(hooks.steer.end().to_itype(self.ed.dbu), last)
        for key, mods in KEYS:
            gui.ctrl(self.canvas, True, key, mods)
            gui.ctrl(self.canvas, False, key, mods)
            self.assertEqual(hooks.steer.end().to_itype(self.ed.dbu), last)
        self.key(qt.Key_Return)
        path, = [s.path for s in self.top.shapes(self.index).each() if s.is_path()]
        self.assertEqual(list(path.each_point())[-1], last)
        self.assertEqual(path.end_ext, 1000)
        self.undo()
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
        [n for n in dir(CtrlHold) if n in ("test_drawings", "test_free_click", "test_resume_fixed_point",
                                           "test_repeated_pixel", "test_repeated_border", "test_changed_pixel",
                                           "test_right_button", "test_right_after_click", "test_modified_pixel",
                                           "test_shift_next_leg", "test_repeated_after_refusal",
                                           "test_angle", "test_moves", "test_shortcuts", "test_nothing_to_snap")], CtrlHold)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("Ctrl hold failed")
