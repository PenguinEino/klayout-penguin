# SPDX-License-Identifier: GPL-3.0-or-later
"""#392 Undo and Redo take one corner at a time, and Path shows its width before the first click.

Mouse events on the canvas, and keys through the input path of Qt.
"""
# penguin: default mode
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_path_keepout as base
from penguin import editor
from real_keys import CONTROL, SHIFT, press
from test_path_keepout import B, P, R, app, gui, hooks, panel, qt, window

UNDO, REDO = ("Z", CONTROL), ("Z", CONTROL | SHIFT)


class Spy(pya.EditorHooks):
    shape = begin = None

    def create_shape(self, shape, view_trans):
        self.begin = next(shape.path.each_point()) if shape.is_path() else None
        self.shape = shape.dup() if shape.is_box() else shape.polygon.dup()


class Steps(unittest.TestCase):
    mouse, mode, start, shapes = gui.StockGui.mouse, gui.StockGui.mode, base.PathKeepout.start, base.PathKeepout.shapes

    @classmethod
    def setUpClass(cls):
        base.PathKeepout.setUpClass.__func__(cls)
        cls.spy = Spy()
        cls.spy.register("penguin.test-draw-steps")

    def open(self, layer="M1", angle="ortho", shapes=(B(-3000, -4000, 5000, 4000),)):
        self.start(layer, list(shapes), angle=angle)
        self.view.set_config("edit-grid", "0.5")
        main = pya.Dispatcher.instance()
        self.addCleanup(main.set_config, "edit-path-width", main.get_config("edit-path-width"))
        gui.no_width_yet()
        main.set_config("edit-path-width", "2" if layer == "M1" else "3")
        window.activateWindow()
        self.canvas.setFocus()
        gui.settle()

    def design(self):
        return [(str(s), s.prop_id) for s in self.top.shapes(self.index).each()]

    def seen(self):
        """What the drawing shows: the outline, the area without room for it and what is red."""
        steer = hooks.vertex
        area = None if steer.area is None else str(steer.lit()[1])
        lists = (hooks.markers, hooks.ghosts, hooks.guides)
        return (str(self.spy.shape), [str(p) for p in hooks.area.points], area,
                sorted(m.color for items in lists for m in items if not m._destroyed()),
                sorted(f.rule for f in hooks.faults))

    def polygon(self, corners, angle):
        """Undo to every state that was seen before, for one resting pointer, and Redo back."""
        self.open(angle=angle)
        before, last = self.design(), (-8, 8)
        states = []
        self.mode("polygon")
        for at in corners:
            self.mouse(*at)
            self.assertFalse(self.ed.guard.vetoed, panel.status.text)
            self.mouse(*last, click=False)
            states.append(self.seen())
        self.assertEqual(len({s[0] for s in states}), len(corners))
        self.assertEqual([len(s[1]) for s in states], list(range(1, len(corners) + 1)))
        for back, again in ((UNDO, REDO), ((int(qt.Key_Backspace),), REDO)):
            for state in states[-2::-1]:
                press(*back)
                self.assertEqual(self.seen(), state)
                self.assertEqual(self.design(), before)
            for state in states[1:]:
                press(*again)
                self.assertEqual(self.seen(), state)
            press(*again)  # Nothing is left to repeat.
            self.assertEqual(self.seen(), states[-1])
        return before, states

    def test_polygon(self):
        for angle, corners in (("ortho", [(-13, -8), (-13, -5), (-10, -5), (-10, 2)]),
                               ("any", [(-13, -8), (-12, -5), (-10, -5), (-9, 2)]),
                               ("diagonal", [(-13, -8), (-13, -5), (-10, -2), (-10, 2)]),
                               ("any", [(-15, 0), (-12, 3), (-10, 3), (-9, 6)])):  # From the pad of net A
            with self.subTest(angle=angle, start=corners[0]):
                before, states = self.polygon(corners, angle)
                if corners[0] == (-15, 0):  # The area appears for the net of the start.
                    self.assertTrue(all(s[2] for s in states), states)
                press(*UNDO)
                self.mouse(-6.5, -5, click=False)
                self.mouse(-6.5, -5)  # Another corner instead
                self.assertFalse(window.menu().action("edit_menu.redo").is_enabled() and self.redoes())
                for _ in range(len(states) - 1):
                    press(*UNDO)
                self.assertIsNotNone(hooks.ed)  # Only the start is left.
                self.assertEqual(self.view.mode_name(), "polygon")
                press(*UNDO)
                self.assertIsNone(hooks.ed)
                self.assertEqual((self.view.mode_name(), self.design()), ("polygon", before))

    def redoes(self):
        shown = str(self.spy.shape)
        press(*REDO)
        return str(self.spy.shape) != shown

    def test_polygon_as_a_whole(self):
        """After the end one Undo takes the polygon, and the edit before stays."""
        self.open()
        self.mode("box")
        self.mouse(-13, 9)
        self.mouse(-9, 13)
        first = self.design()
        self.mode("polygon")
        for at in ((-13, -14), (-13, -8), (-8, -8)):
            self.mouse(*at)
        press(*UNDO)
        press(*REDO)
        self.mouse(-8, -14, click=False)
        press(int(qt.Key_Return))
        done = self.design()
        self.assertEqual(len(done), len(first) + 1, panel.status.text)
        press(*UNDO)
        self.assertEqual(self.design(), first)
        press(*REDO)
        self.assertEqual(self.design(), done)

    def test_refused_corner(self):
        """A click that is refused is no step. Undo takes the corner before it."""
        self.open(angle="any")
        self.mode("polygon")
        self.mouse(-15, 0)  # On the pad of net A
        self.mouse(-12, 2)
        panel.snap.checked = False
        self.addCleanup(setattr, panel.snap, "checked", True)
        self.mouse(0, 0)
        self.assertTrue(self.ed.guard.vetoed)
        press(*UNDO)
        self.assertEqual(hooks.area.points, [P(-15000, 0)])
        press(*REDO)
        self.assertEqual(hooks.area.points, [P(-15000, 0), P(-12000, 2000)])

    def test_box(self):
        """Undo takes back the first corner, not the design. The tool stays."""
        self.open()
        self.mode("box")
        self.mouse(-13, 9)
        self.mouse(-9, 13)
        before = self.design()
        for key in (UNDO, (int(qt.Key_Backspace),)):
            self.mouse(-13, -8)
            self.mouse(-9, -5, click=False)
            press(*key)
            self.assertIsNone(hooks.ed)
            self.assertEqual((self.design(), self.view.mode_name()), (before, "box"))
        press(*UNDO)
        self.assertEqual(len(self.design()), len(before) - 1)

    def test_path(self):
        """The same Redo for the corners and the via of a Path."""
        self.open("M1", shapes=())
        vias = lambda: [str(i.trans) for i in self.top.each_inst()]
        before = self.design()
        self.mode("path")
        self.mouse(-17, 0)
        states = []

        def seen():
            return str(self.spy.shape), hooks.layer, vias(), self.design()

        for at in ((-8, 0), (-8, 6)):
            self.mouse(*at)
        press("V")
        self.mouse(0, 6)
        self.mouse(0, 12)
        self.mouse(6, 13, click=False)
        full = seen()
        self.assertEqual((hooks.layer, len(vias())), ("M2", 1), panel.status.text)
        for _ in range(2):
            states = [seen()]
            for _ in range(4):
                press(*UNDO)
                states.append(seen())
            self.assertEqual((hooks.layer, self.design(), vias()), ("M1", before, []))
            self.assertIsNotNone(hooks.ed)
            for state in states[-2::-1]:
                press(*REDO)
                if state[1:3] == ("M1", []) and state is states[2]:
                    continue  # The via is at the pointer again and not placed. Its outline differs.
                self.assertEqual(seen()[1:], state[1:])
            self.assertEqual(seen(), full)
        press(int(qt.Key_Return))
        press(*UNDO)
        self.assertEqual((self.design(), vias()), (before, []))

    def test_via_beside_the_line(self):
        """Redo puts the via where the click has put it, also when the wire had to bend for it."""
        for angle in ("ortho", "diagonal", "any"):
            for x, y in ((-9, -5), (-7, 6), (-12, 9)):
                with self.subTest(angle=angle, at=(x, y)):
                    self.open("M1", angle=angle, shapes=())
                    vias = lambda: [str(i.trans) for i in self.top.each_inst()]
                    self.mode("path")
                    self.mouse(-17, 0)
                    press("V")
                    self.mouse(x, y)
                    placed = vias()
                    self.assertEqual(len(placed), 1, panel.status.text)
                    if (x, y) != (-9, -5) or angle == "ortho":  # There it stays behind, away from the pad.
                        self.assertEqual(placed, [f"r0 {x * 1000},{y * 1000}"])
                    for away in ((x, y), (2, -9)):
                        self.mouse(*away, click=False)
                        press(*UNDO)
                        self.assertEqual(vias(), [])
                        press(*REDO)
                        self.assertEqual(vias(), placed)
                    press(int(qt.Key_Escape))
                self.doCleanups()

    def test_other_drags(self):
        """Undo during a ruler or Move ends just that."""
        self.open()
        self.mode("box")
        self.mouse(-13, 9)
        self.mouse(-9, 13)
        before = self.design()
        self.mode("ruler")
        self.mouse(-13, -8)
        self.mouse(-5, -8, click=False)
        press(*UNDO)
        self.assertEqual((self.design(), self.view.mode_name()), (before, "ruler"))
        self.mode("select")
        self.mouse(-11, 11)
        self.assertEqual(self.view.selection_size(), 1)
        self.mode("move")
        self.mouse(-11, 11)
        self.mouse(-11, -11, click=False)
        press(*REDO)
        press(*UNDO)
        self.assertEqual(self.design(), before)
        self.mouse(-11, -13, click=False)
        self.assertEqual(self.design(), before)
        press(*UNDO)
        self.assertEqual(len(self.design()), len(before) - 1)


class Width(unittest.TestCase):
    mouse, mode, start, shapes = gui.StockGui.mouse, gui.StockGui.mode, base.PathKeepout.start, base.PathKeepout.shapes
    setUpClass = classmethod(Steps.setUpClass.__func__)
    open, design = Steps.open, Steps.design

    def square(self):
        """The one square at the pointer: (box in DBU, color)."""
        live = [m for m in hooks.start.marks if not m._destroyed()]
        self.assertLessEqual(len(live), 1)
        return (self.shown[-1], live[0].color & 0xffffff) if live else None

    def setUp(self):
        self.shown, mark = [], panel.mark

        def spy(items, shape, *args):
            if items is hooks.start.marks:
                self.shown.append(shape)
            return mark(items, shape, *args)
        patcher = patch.object(panel, "mark", spy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def rest(self):
        """One turn of the dock while the pointer rests."""
        hooks._tick()
        gui.settle()

    def color(self):
        return self.view.current_layer.current().eff_frame_color(True) & 0xffffff

    def choose(self, name):
        node = self.view.begin_layers()
        while (node.current().source_layer, node.current().source_datatype) != editor.LAYERS[name]:
            node.next()
        self.view.current_layer = node
        gui.settle()

    def test_before_the_first_click(self):
        self.open()
        before, started = self.design(), 0
        self.mode("path")
        for grid, x, y in [(g, x, y) for g in ("0.5", "0.05") for x, y in
                           ((-17, 0), (-9, 9), (-13.6, 2.7), (-6.2, -1), (7, 5.1), (0, 0))]:
            self.view.set_config("edit-grid", grid)
            self.mouse(x, y, click=False)
            box, color = self.square()
            self.assertEqual((box.width(), box.height(), color), (2000, 2000, self.color()))
            self.mouse(x, y)
            if hooks.ed:  # The wire starts where it was shown.
                started += 1
                self.assertIsNone(self.square())
                self.assertEqual(str(self.spy.begin), str(box.center()), (grid, x, y))
                press(int(qt.Key_Backspace))
            self.assertEqual(self.design(), before)
        self.assertGreater(started, 8)

    def test_changes_while_the_pointer_rests(self):
        self.open()
        self.mouse(-9, 9, click=False)
        self.mode("path")
        self.rest()
        self.assertEqual(self.square()[0].width(), 2000)
        pya.Dispatcher.instance().set_config("edit-path-width", "5")
        self.view.set_config("edit-path-width", "5")
        self.rest()
        self.assertEqual(self.square()[0], B(-11500, 6500, -6500, 11500))
        self.view.set_config("edit-path-width", "0.5")  # Thinner than the layer allows, and shown as it is
        self.rest()
        self.assertEqual(self.square()[0].width(), 500)
        self.choose("M2")
        self.rest()
        self.assertEqual((self.square()[0].width(), self.square()[1]), (3000, self.color()))
        self.mode("box")
        self.rest()
        self.assertIsNone(self.square())
        self.mode("path")
        self.rest()
        self.assertIsNotNone(self.square())
        # Out of the window and back
        app.sendEvent(self.canvas, pya.QEvent(pya.QEvent.Leave))
        gui.settle()
        self.assertIsNone(self.square())
        self.rest()
        self.assertIsNone(self.square())
        self.mouse(-9, 9, click=False)
        self.assertIsNotNone(self.square())
        press(int(qt.Key_Escape))
        self.rest()
        self.assertIsNone(self.square())

    def test_via_and_the_end(self):
        """V starts on the other layer. After the end the square is back for the next wire."""
        self.open(shapes=())
        self.mode("path")
        self.mouse(-17, 0, click=False)
        self.assertIsNotNone(self.square())
        press("V")
        self.assertEqual(hooks.layer, "M2", panel.status.text)
        self.assertIsNone(self.square())
        self.mouse(-6, 0)
        press(int(qt.Key_Return))
        end = time.monotonic() + 5  # The dock first reads the new wire.
        while self.square() is None and time.monotonic() < end:
            self.rest()
        self.assertIsNotNone(self.square())
        self.assertEqual((self.square()[0].width(), self.square()[1]), (3000, self.color()))


if __name__ == "__main__":
    load = unittest.defaultTestLoader.loadTestsFromTestCase
    if not unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(
            unittest.TestSuite(map(load, (Steps, Width)))).wasSuccessful():
        raise RuntimeError("Steps of the drawing failed")
