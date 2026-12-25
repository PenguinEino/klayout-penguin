# SPDX-License-Identifier: GPL-3.0-or-later
"""#409 #445 An orthogonal drawing never moves the corners that were placed.

A Path turns there and brings a corner along. A Polygon goes straight on: one click is one corner.
"""
# penguin: default mode
from pathlib import Path
from random import Random
import sys
import unittest
from unittest.mock import patch

import pya

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_draw_steps as steps
import test_typed_values as typed
from real_keys import press
from test_path_keepout import B, P, gui, hooks, panel, qt, window

ENTER, BACK = int(qt.Key_Return), int(qt.Key_Backspace)
FIELDS = {"polygon": "edt::ConnectionToolboxWidget", "path": "edt::PathConnectionToolboxWidget"}


class Spy(pya.EditorHooks):
    points = ()

    def create_shape(self, shape, view_trans):
        if shape.is_path():
            self.path_polygon(shape.path, view_trans)
        elif window.current_view().mode_name() == "polygon":
            self.points = [(p.x, p.y) for p in shape.polygon.each_point_hull()]

    def path_polygon(self, path, view_trans):
        """The center line. On metal the drawing itself shows the outline."""
        self.points = [(p.x, p.y) for p in path.each_point()]
        return pya.Polygon()


def each(test, tools=(("polygon", "M1"), ("path", "M1"), ("path", "M2"))):
    """With every tool, and with Smart snap on and off."""
    def run(self):
        for tool, layer in tools:
            for snap in (True, False):
                with self.subTest(tool=tool, layer=layer, snap=snap):
                    panel.snap.checked = snap
                    self.addCleanup(setattr, panel.snap, "checked", True)
                    test(self, tool, layer)
                self.doCleanups()
    run.__doc__ = test.__doc__
    return run


def wire(test):
    return each(test, (("path", "M1"), ("path", "M2")))


def outline(test):
    return each(test, (("polygon", "M1"), ("polygon", "M2")))


class PlacedCorners(unittest.TestCase):
    mouse, mode, start, shapes = (getattr(steps.Steps, n) for n in ("mouse", "mode", "start", "shapes"))
    type, drawn, open, design = typed.Typed.type, typed.Typed.drawn, steps.Steps.open, steps.Steps.design

    @classmethod
    def setUpClass(cls):
        steps.base.PathKeepout.setUpClass.__func__(cls)
        cls.spy = Spy()
        cls.spy.register("penguin.test-placed-corners")

    def begin(self, tool, *places, layer="M1", shapes=(), angle="ortho"):
        self.open(layer, angle, shapes)
        self.mode(tool)
        for at in places:
            self.mouse(*at)
            self.assertFalse(self.ed.guard.vetoed, panel.status.text)

    def hover(self, x, y):
        self.mouse(x, y, click=False)
        return self.spy.points

    def way(self, *places):
        """These places follow each other in the drawing."""
        places, seen = [(x * 1000, y * 1000) for x, y in places], list(self.spy.points)
        if self.view.mode_name() == "path":
            self.assertEqual(seen, places)
            return
        n = len(places)
        turns = [seen[i:] + seen[:i] for i in range(len(seen))]
        self.assertTrue(any(way[:n] == places for t in turns for way in (t, t[::-1])), (seen, places))

    @wire
    def test_the_corner_stays(self, tool, layer):
        """Wherever the pointer goes, the way leaves the last click across the edge before it."""
        self.begin(tool, (-14, -8), (-4, -8), layer=layer)
        for x, y in ((0, 4), (-9, 4), (-9, -13), (3, -13)):
            self.hover(x, y)
            self.way((-14, -8), (-4, -8), (-4, y), (x, y))
        self.hover(-4, 4)
        self.way((-14, -8), (-4, -8), (-4, 4))
        self.mouse(0, 4)
        self.hover(6, 9)
        # The last edge is horizontal, so the next one is vertical.
        self.way((-14, -8), (-4, -8), (-4, 4), (0, 4), (0, 9), (6, 9))

    @outline
    def test_one_corner(self, tool, layer):
        """The edge is the closer one of the horizontal and the vertical, and one click places its end."""
        self.begin(tool, (-14, -8), (-4, -8), layer=layer)
        clicks = [(-14, -8), (-4, -8)]
        for at, end in (((0, 4), (-4, 4)), ((9, 1), (9, 4)), ((6, 12), (9, 12)), ((-2, 9), (-2, 12))):
            self.hover(*at)
            self.way(*clicks, end)
            self.mouse(*at)
            self.assertFalse(self.ed.guard.vetoed, panel.status.text)
            clicks.append(end)
            self.assertEqual(hooks.area.points, [P(x * 1000, y * 1000) for x, y in clicks])

    @outline
    def test_no_flicker(self, tool, layer):
        """Around 45° the direction stays until the other one is clearly closer."""
        self.begin(tool, (-14, -8), (-4, -8), layer=layer)
        px = 1 / self.view.viewport_trans().mag
        self.hover(2, 4)  # 6 across, 12 up
        self.way((-14, -8), (-4, -8), (-4, 4))
        ends = []
        for off in (-1, 1, -1, 2, -2, 1):
            self.hover(-4 + 12 + off * px, 4)
            ends.append(P(-4000, 4000) in [P(*p) for p in self.spy.points] and max(x for x, _ in self.spy.points) == -4000)
        self.assertEqual(ends, [True] * 6)
        self.hover(-4 + 12 + 8 * px, 4)
        self.assertGreater(max(x for x, _ in self.spy.points), 7000)
        self.hover(-4 + 12 - 2 * px, 4)
        self.assertGreater(max(x for x, _ in self.spy.points), 7000)
        self.hover(-4 + 12 - 8 * px, 4)
        self.assertEqual(max(x for x, _ in self.spy.points), -4000)

    @outline
    def test_no_way_back(self, tool, layer):
        """Back over the edge before there is no edge. The other direction is left."""
        self.begin(tool, (-14, -8), (-4, -8), layer=layer)
        self.hover(-12, -5)
        self.way((-14, -8), (-4, -8), (-4, -5))
        self.hover(-12, -8)
        self.assertEqual({x for x, _ in self.spy.points}, {-14000, -4000})
        self.assertEqual({y for _, y in self.spy.points}, {-8000})

    @outline
    def test_polygon_steps(self, tool, layer):
        """One Undo is one corner."""
        self.begin(tool, (-14, -8), (-4, -8), layer=layer)
        before, last, states = self.design(), (9, 12), []
        for at in ((-4, 0), (5, 0), (5, 6), None):
            states.append(list(self.hover(*last)))
            if at:
                self.mouse(*at)
        for back in (steps.UNDO, (BACK,)):
            for state in states[-2::-1]:
                press(*back)
                self.assertEqual(self.spy.points, state)
            for state in states[1:]:
                press(*steps.REDO)
                self.assertEqual(self.spy.points, state)
        self.assertEqual(self.design(), before)

    @outline
    def test_start_column(self, tool, layer):
        """The end of the edge still meets the column of the first corner, where the outline closes straight."""
        self.begin(tool, (-14, -8), (-4, -8), (-4, 9), layer=layer)
        px = 1 / self.view.viewport_trans().mag
        self.hover(-14 + 4 * px, 9)
        if panel.snap.checked:
            self.assertEqual(sorted(set(self.spy.points)), [(-14000, -8000), (-14000, 9000), (-4000, -8000), (-4000, 9000)])
            self.assertEqual(len(self.spy.points), 4)

    def test_close(self):
        """What Enter and a double click draw. Every placed corner stays on the outline, and all angles are right."""
        start = [(0, -8), (10, -8), (10, 4)]
        for at, hull in (((5, 4), [(0, -8), (10, -8), (10, 4), (0, 4)]),       # The last edge goes on to the first corner,
                         ((10, 9), [(0, -8), (10, -8), (10, 9), (0, 9)]),
                         ((-5, 4), [(-5, -8), (10, -8), (10, 4), (-5, 4)])):   # past it, the first edge does.
            for double in (True, False):
                with self.subTest(at=at, double=double):
                    self.begin("polygon", *start, shapes=())
                    self.hover(*at)
                    if double:
                        self.mouse(*at, double=True)
                    else:
                        press(ENTER)
                    shape, = self.drawn()
                    self.assertEqual({(p.x, p.y) for p in shape.polygon.each_point_hull()},
                                     {(x * 1000, y * 1000) for x, y in hull})
                self.doCleanups()

    def test_open_outline(self):
        """The edge finds its neighbor, whether a corner can close the outline or not."""
        for start, x in ((((-14, -8), (-4, -8), (-4, 4)), 8), (((8, -8), (-4, -8), (-4, 4)), 4)):
            with self.subTest(x=x):
                self.begin("polygon", *start, shapes=[B(4000, 9000, 8000, 13000)])
                px = 1 / self.view.viewport_trans().mag
                self.hover(x + 4 * px, 4)
                self.way(*start, (x, 4))

    def test_no_close(self):
        """Two clicks, then up and to the right (#445). No corner closes this, so it waits for one more click."""
        for double in (True, False):
            with self.subTest(double=double):
                self.begin("polygon", (-14, -8), (-4, -8), (-4, 4), shapes=())
                before = self.design()
                self.hover(8, 4)
                self.way((-14, -8), (-4, -8), (-4, 4), (8, 4))
                self.assertFalse(hooks.faults, panel.status.text)
                if double:
                    self.mouse(8, 4, double=True)
                else:
                    press(ENTER)
                self.assertEqual(self.design(), before)
                self.assertIn("斜め", panel.status.text)
                self.ed.guard.vetoed = False
                self.hover(8, 5)
                if hooks.area.points[-1] != P(8000, 4000):
                    self.mouse(8, 4)
                for at in ((8, 9), (-14, 9)):
                    self.mouse(*at)
                    self.assertFalse(self.ed.guard.vetoed, panel.status.text)
                press(ENTER)
                shape, = self.drawn()
                self.assertEqual({(p.x, p.y) for p in shape.polygon.each_point_hull()},
                                 {(-14000, -8000), (-4000, -8000), (-4000, 4000), (8000, 4000), (8000, 9000), (-14000, 9000)})
            self.doCleanups()

    def test_polygon_in_front_of_metal(self):
        """The edge stops in front of another net, on its own line."""
        self.begin("polygon", (-14, 0), shapes=[B(-3000, -4000, 5000, 4000)])
        self.hover(3, 1)
        self.way((-14, 0), (-4.5, 0))
        self.mouse(3, 1)
        self.assertEqual(hooks.area.points, [P(-14000, 0), P(-4500, 0)])
        for at in ((3, 9), (-4.4, 9), (-4, 12)):
            self.hover(*at)
            self.assertFalse([p for p in self.spy.points if p[0] > -4500], at)

    @patch.dict(steps.base.WIDTH, WN=1000, AN=1000)
    def test_never_beside_the_edge(self):
        """Whatever pulls the pointer, the drawing has its clicks, one end and at most one corner that closes it."""
        random = Random(445)
        for layer in ("M1", "M2", "WN", "AN"):
            for shapes in ((), [B(-3000, -4000, 5000, 4000), B(8000, 2000, 12000, 14000)]):
                self.begin("polygon", (-14, -10), layer=layer, shapes=shapes)
                for _ in range(8):
                    for _ in range(4):
                        x, y = random.uniform(-16, 16), random.uniform(-14, 14)
                        self.hover(x, y)
                        clicks = [(p.x, p.y) for p in hooks.area.points]
                        extra = [p for p in self.spy.points if p not in clicks]
                        self.assertLessEqual(len(extra), 2, (clicks, self.spy.points))
                        end = [p for p in extra if (p[0] == clicks[-1][0]) != (p[1] == clicks[-1][1])]
                        self.assertTrue(end or not extra, (clicks, self.spy.points))
                    count = len(clicks)
                    self.mouse(x, y)
                    now = [(p.x, p.y) for p in hooks.area.points]
                    self.assertEqual(now[:count], clicks)
                    self.assertLessEqual(len(now), count + 1)
                    self.assertTrue(all(a[0] == b[0] or a[1] == b[1] for a, b in zip(now, now[1:])), now)
                self.doCleanups()

    @each
    def test_straight_on(self, tool, layer):
        """The same direction needs no corner, also with an unsteady hand."""
        self.begin(tool, (-14, -8), (-4, -8), layer=layer)
        off = .1 if panel.snap.checked else 0
        self.hover(6, -8 + off)
        self.way((-14, -8), (-4, -8), (6, -8))
        self.mouse(6, -8 + off)
        self.hover(6, 4)
        self.way((-4, -8), (6, -8), (6, 4)) if tool == "polygon" else self.way((-14, -8), (-4, -8), (6, -8), (6, 4))
        self.mouse(6, 4)
        press(ENTER)
        shape, = self.drawn()
        if tool == "polygon":
            self.assertEqual(shape.polygon.num_points_hull(), 4, str(shape))

    @wire
    def test_steps(self, tool, layer):
        """One click is one step, with the corner that it brought along."""
        self.begin(tool, (-14, -8), (-4, -8), layer=layer)
        before, last, states = self.design(), (9, 12), []
        for at in ((0, 0), (5, 6), None):
            states.append(list(self.hover(*last)))
            if at:
                self.mouse(*at)
        self.assertEqual(len({len(s) for s in states}), 3, states)
        for back in (steps.UNDO, (BACK,)):
            for state in states[-2::-1]:
                press(*back)
                self.assertEqual(self.spy.points, state)
            for state in states[1:]:
                press(*steps.REDO)
                self.assertEqual(self.spy.points, state)
        self.assertEqual(self.design(), before)

    @each
    def test_typed(self, tool, layer):
        """A length stays, and what follows starts from it."""
        self.begin(tool, (-14, -8), layer=layer)
        self.hover(-3, -8)
        self.type(FIELDS[tool], 5.05, 0)
        self.canvas.setFocus()
        polygon = tool == "polygon"
        self.hover(-4, 3)
        self.way((-14, -8), (-8.95, -8), (-8.95, 3), *[(-4, 3)] * (not polygon))
        self.type(FIELDS[tool], 0, 6)
        self.canvas.setFocus()
        self.hover(-3, 3)
        self.way((-14, -8), (-8.95, -8), (-8.95, -2), (-3, -2), *[(-3, 3)] * (not polygon))
        # Both numbers from the placed point, with the corner between them.
        self.type(FIELDS[tool], 4, 3)
        self.canvas.setFocus()
        self.hover(1, 9)
        self.way((-14, -8), (-8.95, -8), (-8.95, -2), (-4.95, -2), (-4.95, 1), *([(-4.95, 9)] if polygon else [(1, 1), (1, 9)]))
        press(BACK)
        self.way((-14, -8), (-8.95, -8), (-8.95, -2), *([(-8.95, 9)] if polygon else [(1, -2), (1, 9)]))

    @wire
    def test_typed_in_a_row(self, tool, layer):
        """The pointer rests while the numbers come. Two of them still bring their corner."""
        self.begin(tool, (-14, -8), layer=layer)
        self.hover(-3, -8)
        for value in ((5, 0), (4, 6), (3, 5)):
            self.type(FIELDS[tool], *value)
        self.canvas.setFocus()
        self.hover(3, 9)
        self.way((-14, -8), (-9, -8), (-9, -2), (-5, -2), (-5, 3), (-2, 3), (-2, 9), (3, 9))

    @each
    def test_finish(self, tool, layer):
        """Enter and a double click draw what was shown, here far from any metal."""
        snap = panel.snap.checked
        for double in (True, False):
            panel.snap.checked = snap
            self.begin(tool, (-14, -8), (-4, -8), *[(-4, 9)] * (tool == "polygon"), layer=layer)
            self.hover(-14, 9)
            self.way((-14, -8), (-4, -8), (-4, 9), (-14, 9))
            if double:
                self.mouse(-14, 9, double=True)
            else:
                press(ENTER)
            self.assertEqual(len(self.drawn()), 1, panel.status.text)
            shape, = self.drawn()
            if tool == "path":
                self.assertEqual([(p.x, p.y) for p in shape.path.each_point()],
                                 [(-14000, -8000), (-4000, -8000), (-4000, 9000), (-14000, 9000)])
            else:
                self.assertTrue({(-14000, -8000), (-4000, -8000), (-4000, 9000), (-14000, 9000)}
                                <= {(p.x, p.y) for p in shape.polygon.each_point_hull()}, str(shape))
            self.doCleanups()

    def test_closing(self):
        """The third click closes a box over the pointer. The clicks stay."""
        self.begin("polygon", (-14, -8), (-4, -8))
        self.hover(-4, 4)
        self.way((-14, -8), (-4, -8), (-4, 4), (-14, 4))
        self.mouse(-4, 4)
        press(ENTER)
        self.assertEqual([s.bbox() for s in self.drawn()], [B(-14000, -8000, -4000, 4000)])

    @wire
    def test_in_front_of_metal(self, tool, layer):
        """The corner stops in front of another net. The click before it stays."""
        if not panel.snap.checked:
            return
        self.begin(tool, (-14, -10), (2, -10), layer=layer, shapes=[B(-3000, -4000, 5000, 4000)])
        for at in ((10, 0), (0, 0), (-8, 0)):
            points = self.hover(*at)
            self.assertIn((-14000, -10000), points)
            self.assertIn((2000, -10000), points, at)
            self.assertFalse(hooks.faults and tool == "path", panel.status.text)
        self.mouse(10, 0)
        self.assertFalse(self.ed.guard.vetoed, panel.status.text)
        self.assertEqual(hooks.area.points[:2], [P(-14000, -10000), P(2000, -10000)])

    def test_via(self):
        """V at the end of a way with a new corner. Backspace takes the via first."""
        self.begin("path", (-14, -8), (-4, -8))
        self.hover(2, 4)
        press("V")
        self.mouse(2, 4)
        self.assertEqual((hooks.layer, len(list(self.top.each_inst()))), ("M2", 1), panel.status.text)
        self.hover(8, 9)
        shown = list(self.spy.points)
        press(BACK)
        self.way((-14, -8), (-4, -8), (-4, 4), (2, 4))
        self.assertEqual(len(list(self.top.each_inst())), 0)
        press(*steps.REDO)
        self.assertEqual(len(list(self.top.each_inst())), 1)
        self.assertEqual(self.hover(8, 9), shown)

    def test_other_angles(self):
        """At 45° and free angles the edge still goes right from the click."""
        for tool in ("polygon", "path"):
            for angle in ("diagonal", "any"):
                with self.subTest(tool=tool, angle=angle):
                    self.begin(tool, (-14, -8), (-4, -8), angle=angle)
                    self.mouse(2, -2)
                    self.assertEqual(hooks.area.points, [P(-14000, -8000), P(-4000, -8000), P(2000, -2000)])
                self.doCleanups()

    def test_native(self):
        """Without Penguin the last corner follows the pointer as in KLayout."""
        for tool in ("polygon", "path"):
            with self.subTest(tool=tool):
                self.open("M1", "ortho", ())
                self.addCleanup(setattr, panel.protected, "checked", True)
                panel.protected.checked = False
                self.mode(tool)
                self.mouse(-14, -8)
                self.mouse(-4, -8)
                self.hover(0, 4)
                self.way((-14, -8), (0, -8), (0, 4))
                self.view.cancel()
            self.doCleanups()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PlacedCorners)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise RuntimeError("A placed corner moved")
